from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from app.api.deps import get_current_user_optional
from app.api.v1.endpoints._auth_dependencies import require_cro
from app.api.v1.endpoints.directory import _validate_directory_oid
from app.core import scheduler_runtime, security
from app.core.client_ip import resolve_request_client_ip
from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.identity_policy import can_authenticate_user
from app.core.outbound_guard import OutboundRequestError, guard_resolved_outbound_url
from app.core.scheduler_locks import SchedulerLockProvider
from app.core.scheduler_registry import SCHEDULER_RUNTIME_JOB_NAME
from app.core.tokens import clear_refresh_cookie, clear_sso_challenge_cookie
from app.middleware.auth_body_limit import AuthBodyLimitMiddleware
from app.middleware.rate_limit.policy import (
    DEFAULT_RATE_LIMIT_RULES,
    get_limit_for_path,
)
from app.models import RefreshToken, Role, SchedulerJobRun, User
from app.models.role import RoleType
from app.models.user import AccessScope
from app.services._admin_telemetry.lifecycle import build_scheduler_status_snapshot
from app.services._auth_session.refresh import _find_active_rotated_descendant
from app.services._directory_identity.lifecycle import resolve_safe_default_role
from app.services._graph_directory.service import GraphDirectoryService
from app.services._identity_access_lifecycle.policy import (
    ensure_role_change_keeps_privileged_access,
)
from app.services.account_lockout_service import InMemoryAccountLockoutBackend
from app.services.ad_deprovision_service import ADDeprovisionService
from app.services.directory_provider_service import DirectoryUserNotFoundError


def _test_settings(**overrides) -> Settings:
    base = {
        "debug": False,
        "secret_key": "test-secret-key-32-chars-minimum-value",
        "auth_mode": "microsoft_sso",
        "entra_tenant_id": "00000000-0000-0000-0000-000000000000",
        "entra_client_id": "11111111-1111-1111-1111-111111111111",
        "cors_origins": ["https://riskhub.example"],
    }
    base.update(overrides)
    return Settings(**base)


def test_require_cro_requires_global_scope_and_active_role() -> None:
    dept_cro = SimpleNamespace(
        role=SimpleNamespace(name=RoleType.CRO, is_active=True),
        access_scope=AccessScope.DEPARTMENT,
    )
    with pytest.raises(HTTPException) as exc:
        require_cro(current_user=dept_cro)
    assert exc.value.status_code == 403

    inactive_cro = SimpleNamespace(
        role=SimpleNamespace(name=RoleType.CRO, is_active=False),
        access_scope=AccessScope.GLOBAL,
    )
    with pytest.raises(HTTPException) as exc_inactive:
        require_cro(current_user=inactive_cro)
    assert exc_inactive.value.status_code == 403

    active_global_cro = SimpleNamespace(
        role=SimpleNamespace(name=RoleType.CRO, is_active=True),
        access_scope=AccessScope.GLOBAL,
    )
    assert require_cro(current_user=active_global_cro) is active_global_cro


def test_can_authenticate_user_rejects_inactive_role() -> None:
    settings = _test_settings()
    user = SimpleNamespace(
        is_active=True,
        local_suspended=False,
        restore_quarantined=False,
        local_recovery_pending=False,
        deprovisioned_at=None,
        has_active_break_glass=lambda: False,
        role=SimpleNamespace(name=RoleType.EMPLOYEE, is_active=False),
    )
    assert can_authenticate_user(user, settings=settings) is False


@pytest.mark.asyncio
async def test_resolve_safe_default_role_skips_inactive_roles(db_session: AsyncSession) -> None:
    inactive_employee = Role(name=RoleType.EMPLOYEE.value, display_name="Employee", is_active=False)
    active_viewer = Role(name=RoleType.VIEWER.value, display_name="Viewer", is_active=True)
    db_session.add_all([inactive_employee, active_viewer])
    await db_session.commit()

    resolved = await resolve_safe_default_role(db_session)
    assert resolved.name == RoleType.VIEWER.value
    assert resolved.is_active is True


@pytest.mark.asyncio
async def test_last_active_cro_cannot_be_demoted_even_when_active_admin_exists(
    db_session: AsyncSession,
    test_user_cro: User,
    test_user_platform_admin: User,
    test_role_employee: Role,
) -> None:
    from app.core.exceptions import ValidationError

    test_user_cro.access_scope = AccessScope.GLOBAL
    test_user_platform_admin.access_scope = AccessScope.GLOBAL
    db_session.add_all([test_user_cro, test_user_platform_admin])
    await db_session.commit()

    with pytest.raises(ValidationError, match="CRO"):
        await ensure_role_change_keeps_privileged_access(
            db_session,
            current_user=test_user_platform_admin,
            user=test_user_cro,
            new_role=test_role_employee,
        )


@pytest.mark.parametrize(
    "bad_oid",
    ["../admin", "a/b", "a\\b", "oid?x=1", "oid#frag", "oid%2f1", "oid with space", ""],
)
def test_directory_oid_validation_rejects_traversal_and_injection(bad_oid: str) -> None:
    with pytest.raises(HTTPException) as exc:
        _validate_directory_oid(bad_oid)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_find_active_rotated_descendant_cte_handles_chain_dead_chain_and_cycle(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    now = utc_now()
    # 3-hop active chain: j1 -> j2 -> j3 (active)
    t1 = RefreshToken(
        user_id=test_user.id,
        jti="chain-1",
        token_version=test_user.token_version,
        expires_at=now + timedelta(hours=1),
        revoked_at=now,
        revoked_reason="rotated",
        replaced_by_jti="chain-2",
    )
    t2 = RefreshToken(
        user_id=test_user.id,
        jti="chain-2",
        token_version=test_user.token_version,
        expires_at=now + timedelta(hours=1),
        revoked_at=now,
        revoked_reason="rotated",
        replaced_by_jti="chain-3",
    )
    t3 = RefreshToken(
        user_id=test_user.id,
        jti="chain-3",
        token_version=test_user.token_version,
        expires_at=now + timedelta(hours=1),
        revoked_at=None,
    )
    # 2-node cycle: cyc-a -> cyc-b -> cyc-a
    c1 = RefreshToken(
        user_id=test_user.id,
        jti="cyc-a",
        token_version=test_user.token_version,
        expires_at=now + timedelta(hours=1),
        revoked_at=now,
        revoked_reason="rotated",
        replaced_by_jti="cyc-b",
    )
    c2 = RefreshToken(
        user_id=test_user.id,
        jti="cyc-b",
        token_version=test_user.token_version,
        expires_at=now + timedelta(hours=1),
        revoked_at=now,
        revoked_reason="rotated",
        replaced_by_jti="cyc-a",
    )
    db_session.add_all([t1, t2, t3, c1, c2])
    await db_session.commit()

    found = await _find_active_rotated_descendant(db=db_session, user_id=test_user.id, replaced_by_jti="chain-2")
    assert found is not None
    assert found.jti == "chain-3"

    # Cycle terminates cleanly without finding an active token.
    cycle_found = await _find_active_rotated_descendant(db=db_session, user_id=test_user.id, replaced_by_jti="cyc-b")
    assert cycle_found is None

    # Dead chain short-circuits once active token is revoked.
    t3.revoked_at = now
    db_session.add(t3)
    await db_session.commit()
    dead_found = await _find_active_rotated_descendant(db=db_session, user_id=test_user.id, replaced_by_jti="chain-2")
    assert dead_found is None


def test_resolve_request_client_ip_joins_duplicate_xff_headers() -> None:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/auth/login",
        "headers": [
            (b"x-forwarded-for", b"198.51.100.1"),
            (b"x-forwarded-for", b"203.0.113.99"),
        ],
        "client": ("127.0.0.1", 12345),
    }
    request = Request(scope)
    resolved = resolve_request_client_ip(request, trusted_proxies=("127.0.0.1/32",))
    assert resolved == "203.0.113.99"


def test_local_auth_rate_limit_rule_is_tighter_than_default() -> None:
    assert "/api/v1/auth/local" in DEFAULT_RATE_LIMIT_RULES
    local_limit, local_window = get_limit_for_path(DEFAULT_RATE_LIMIT_RULES, "/api/v1/auth/local/mfa/verify")
    default_limit, _ = DEFAULT_RATE_LIMIT_RULES["default"]
    assert local_limit < default_limit
    assert local_window == 60


@pytest.mark.asyncio
async def test_graph_search_users_never_sends_dollar_skip_param(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_params: list[dict[str, str]] = []

    async def fake_transport_get(path: str, *, params=None, not_found_is_error: bool = False):
        captured_params.append(dict(params or {}))
        return {
            "value": [
                {"id": f"oid-{i}", "displayName": f"User {i}", "mail": f"u{i}@example.com", "accountEnabled": True}
                for i in range(5)
            ]
        }

    settings = _test_settings(
        directory_provider="graph",
        entra_client_secret="client-secret",
    )
    service = GraphDirectoryService(settings)
    monkeypatch.setattr(service._transport, "get", fake_transport_get)

    users = await service.search_users(query="user", skip=2, limit=2)
    assert len(users) == 2
    assert [u.external_id for u in users] == ["oid-2", "oid-3"]
    assert all("$skip" not in params for params in captured_params)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_url",
    [
        "https://user:pass@graph.microsoft.com/v1.0/users",
        "https://0177.0.0.1/v1.0/users",
        "https://2130706433/v1.0/users",
        "https://[::ffff:127.0.0.1]/v1.0/users",
        "https://graph.microsoft.com/v1.0/users\r\nX-Injected: 1",
    ],
)
async def test_outbound_guard_blocks_hardened_ssrf_vectors(bad_url: str) -> None:
    settings = _test_settings()
    with pytest.raises(OutboundRequestError):
        await guard_resolved_outbound_url(url=bad_url, settings=settings, allow_private=False)


@pytest.mark.asyncio
async def test_ad_deprovision_preserves_active_break_glass_for_missing_user(
    db_session: AsyncSession,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = utc_now()
    test_user_employee.external_id = "oid-missing-bg"
    test_user_employee.is_active = True
    test_user_employee.break_glass_expires_at = now + timedelta(hours=2)
    test_user_employee.break_glass_reason = "INC-42"
    db_session.add(test_user_employee)
    await db_session.commit()

    async def raise_missing(self, external_id: str):
        raise DirectoryUserNotFoundError(external_id)

    monkeypatch.setattr("app.services.directory_provider_service.DirectoryProviderService.get_user", raise_missing)
    settings = _test_settings(debug=True, directory_provider="ad_emulator", ad_emulator_base_url="http://127.0.0.1:9999")
    result = await ADDeprovisionService.check_user_by_id(
        db_session,
        user_id=test_user_employee.id,
        settings=settings,
        trigger="pytest",
    )
    assert result["status"] == "active"
    assert result["reason"] == "break_glass_override"
    await db_session.refresh(test_user_employee)
    assert test_user_employee.is_active is True
    assert test_user_employee.break_glass_expires_at is not None


def test_clear_cookies_emit_secure_samesite_and_httponly_attributes() -> None:
    settings = _test_settings(debug=False)
    response = Response()
    clear_refresh_cookie(response, settings)
    clear_sso_challenge_cookie(response, settings)

    set_cookies = [value.decode("latin-1") for key, value in response.raw_headers if key.lower() == b"set-cookie"]
    assert len(set_cookies) >= 4
    for header in set_cookies:
        assert "Secure" in header
        assert "SameSite=lax" in header
    refresh_headers = [h for h in set_cookies if "riskhub_refresh_token=" in h or "riskhub_sso_challenge=" in h]
    assert len(refresh_headers) == 2
    for header in refresh_headers:
        assert "HttpOnly" in header


def test_verify_password_runs_dummy_work_for_overlong_legacy_bcrypt(monkeypatch: pytest.MonkeyPatch) -> None:
    dummy_calls: list[tuple[str, str]] = []
    original_verify = security.password_hasher.verify

    def spy_verify(password: str, encoded: str) -> bool:
        dummy_calls.append((password, encoded))
        return original_verify(password, encoded)

    monkeypatch.setattr(security.password_hasher, "verify", spy_verify)
    legacy_bcrypt = "$2b$12$" + ("." * 53)
    long_password = "A" * 80
    assert security.verify_password(long_password, legacy_bcrypt) is False
    assert len(dummy_calls) == 1
    assert dummy_calls[0][1] == security.DUMMY_PASSWORD_HASH


@pytest.mark.asyncio
async def test_auth_body_limit_guards_recovery_endpoint() -> None:
    async def ok_app(scope, receive, send):
        await Response("ok")(scope, receive, send)

    middleware = AuthBodyLimitMiddleware(ok_app)
    transport = httpx.ASGITransport(app=middleware)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/users/1/recovery", content=b"x" * 17_000)
        assert res.status_code == 413


@pytest.mark.asyncio
async def test_in_memory_lockout_does_not_extend_active_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1_000.0]
    monkeypatch.setattr("app.services.account_lockout_service.time.time", lambda: now[0])
    backend = InMemoryAccountLockoutBackend(
        max_failed_attempts=2,
        lockout_duration_seconds=900,
        attempt_window_seconds=600,
    )

    assert await backend.record_failed_attempt("u@example.com") == (False, 1)
    assert await backend.record_failed_attempt("u@example.com") == (True, 900)

    now[0] += 300.0
    locked, remaining = await backend.record_failed_attempt("u@example.com")
    assert locked is True
    assert remaining == 600


@pytest.mark.asyncio
async def test_get_current_user_optional_accepts_lowercase_bearer(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    settings = _test_settings(debug=True)
    token = security.create_access_token(
        {"sub": str(test_user.id), "user_id": test_user.id, "token_version": test_user.token_version},
        settings=settings,
    )
    resolved = await get_current_user_optional(
        authorization=f"bearer {token}",
        db=db_session,
        settings=settings,
        request=None,
    )
    assert resolved is not None
    assert resolved.id == test_user.id


@pytest.mark.asyncio
async def test_scheduler_stop_drains_in_flight_tracked_job_before_releasing_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    job_started = asyncio.Event()
    release_job = asyncio.Event()

    class RecordingLockProvider(SchedulerLockProvider):
        def __init__(self) -> None:
            super().__init__()
            self.lock_acquired = True

        async def release(self) -> None:
            events.append("lock_released")
            self.lock_acquired = False

    async def fake_execute_tracked_job(job_name, job_func, **_kwargs):
        await job_func()
        return {"ok": True}

    async def fake_job():
        job_started.set()
        await release_job.wait()
        events.append("job_finished")

    monkeypatch.setattr(scheduler_runtime, "_execute_tracked_job", fake_execute_tracked_job)
    monkeypatch.setattr(scheduler_runtime, "mark_runtime_stopped", AsyncMock())
    previous_lock = scheduler_runtime.runtime_state.lock_provider
    scheduler_runtime.runtime_state.lock_provider = RecordingLockProvider()
    try:
        job_task = asyncio.create_task(scheduler_runtime.execute_tracked_job("drain_test_job", fake_job))
        await job_started.wait()
        stop_task = asyncio.create_task(scheduler_runtime.stop_scheduler_async())
        await asyncio.sleep(0.05)
        assert "lock_released" not in events
        release_job.set()
        await asyncio.gather(job_task, stop_task)
        assert events == ["job_finished", "lock_released"]
    finally:
        scheduler_runtime.runtime_state.lock_provider = previous_lock


@pytest.mark.asyncio
async def test_admin_telemetry_finds_active_scheduler_owner_beyond_200_job_runs(
    db_session: AsyncSession,
) -> None:
    base_time = utc_now() - timedelta(hours=3)
    db_session.add(
        SchedulerJobRun(
            job_name=SCHEDULER_RUNTIME_JOB_NAME,
            run_id="runtime-owner-run",
            instance_id="leader-instance-999",
            trigger_type="system",
            status="running",
            started_at=base_time,
        )
    )
    for idx in range(210):
        db_session.add(
            SchedulerJobRun(
                job_name="outbox_dispatch",
                run_id=f"outbox-run-{idx}",
                instance_id="leader-instance-999",
                trigger_type="scheduled",
                status="completed",
                started_at=base_time + timedelta(seconds=idx + 1),
                finished_at=base_time + timedelta(seconds=idx + 2),
            )
        )
    await db_session.commit()

    snapshot = await build_scheduler_status_snapshot(db_session)
    assert snapshot.response.current_owner_instance_id == "leader-instance-999"


@pytest.mark.asyncio
async def test_release_clean_read_transaction_skips_savepoint_and_commits_real_session(
    async_engine,
    db_session: AsyncSession,
    test_user_employee: User,
) -> None:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.services._auth_session_workflow.transactions import release_clean_read_transaction

    # Savepoint-joined session (if active) is skipped without expiring ORM fixtures.
    assert test_user_employee.email
    await release_clean_read_transaction(db_session, boundary="test_read")
    assert test_user_employee.email

    # Real independent AsyncSession ends its read-only transaction and keeps loaded ORM state usable.
    maker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as real_session:
        await real_session.execute(select(1))
        assert real_session.in_transaction() is True
        await release_clean_read_transaction(real_session, boundary="test_real_read")
        assert real_session.in_transaction() is False


@pytest.mark.asyncio
async def test_directory_import_role_override_resets_global_scope_and_blocks_business_roles(
    db_session: AsyncSession,
    test_user_platform_admin: User,
    test_role_employee: Role,
) -> None:
    from app.core.exceptions import AuthorizationError
    from app.schemas.directory import DirectoryImportRequest, DirectoryUserRead
    from app.services._identity_access_lifecycle.directory_import import import_directory_identity

    ciso_role = Role(name=RoleType.CISO.value, display_name="CISO", is_active=True)
    control_owner_role = Role(name=RoleType.CONTROL_OWNER.value, display_name="Control Owner", is_active=True)
    db_session.add_all([ciso_role, control_owner_role])
    await db_session.flush()

    global_ciso = User(
        name="Global Business User",
        email="global.ciso@example.com",
        external_id="oid-global-ciso",
        role_id=ciso_role.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add(global_ciso)
    await db_session.commit()

    directory_user = DirectoryUserRead(
        external_id="oid-global-ciso",
        display_name="Global Business User",
        email="global.ciso@example.com",
        user_principal_name="global.ciso@example.com",
        account_enabled=True,
        source="ad_emulator",
    )
    settings = _test_settings(debug=True, directory_provider="ad_emulator", ad_emulator_base_url="http://ad-emulator.local")

    # Control Owner and other business roles cannot be assigned via directory import.
    with pytest.raises(AuthorizationError, match="business roles"):
        await import_directory_identity(
            db=db_session,
            settings=settings,
            current_user=test_user_platform_admin,
            directory_user=directory_user,
            payload=DirectoryImportRequest(role_id=control_owner_role.id),
            provider_name="ad_emulator",
        )

    # Downgrading a GLOBAL business user to employee must ALWAYS reset access_scope to DEPARTMENT.
    outcome = await import_directory_identity(
        db=db_session,
        settings=settings,
        current_user=test_user_platform_admin,
        directory_user=directory_user,
        payload=DirectoryImportRequest(role_id=test_role_employee.id),
        provider_name="ad_emulator",
    )
    assert outcome.status == "updated"
    assert outcome.user.role.name == RoleType.EMPLOYEE
    assert outcome.user.access_scope == AccessScope.DEPARTMENT


@pytest.mark.asyncio
async def test_guarded_network_backend_handles_connect_timeout_failover_and_fail_closed_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ipaddress

    import httpcore

    from app.core.outbound_guard import _GuardedAsyncNetworkBackend, build_outbound_client

    async def fake_resolve(_host: str):
        return {ipaddress.IPv4Address("93.184.216.34"), ipaddress.IPv4Address("93.184.216.35")}

    monkeypatch.setattr("app.core.outbound_guard.resolve_outbound_ips", fake_resolve)

    attempts: list[tuple[str, float | None]] = []
    sentinel_stream = object()

    class FakeInnerBackend(httpcore.AsyncNetworkBackend):
        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            attempts.append((host, timeout))
            if len(attempts) == 1:
                raise httpcore.ConnectTimeout("first IP blackholed")
            return sentinel_stream  # type: ignore[return-value]

        async def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise NotImplementedError

        async def sleep(self, seconds):
            return None

    guarded = _GuardedAsyncNetworkBackend(FakeInnerBackend())
    stream = await guarded.connect_tcp("example.com", 443, timeout=4.0)
    assert stream is sentinel_stream
    assert len(attempts) == 2
    assert attempts[0][0] == "93.184.216.34"
    assert attempts[1][0] == "93.184.216.35"
    # First attempt receives half the total budget so a blackholed IP cannot exhaust failover.
    assert attempts[0][1] is not None and attempts[0][1] <= 2.1
    assert attempts[1][1] is not None and attempts[1][1] <= 4.0

    # Fail closed if transport._pool / _network_backend cannot be wrapped when allow_private is False.
    class UnwrappableTransport:
        def __init__(self, **_kwargs):
            self._pool = SimpleNamespace(_network_backend=None)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", UnwrappableTransport)
    with pytest.raises(OutboundRequestError, match="network backend"):
        build_outbound_client(settings=_test_settings(), timeout_seconds=5.0, allow_private=False)


@pytest.mark.asyncio
async def test_scheduler_drain_bounds_wait_for_uncancellable_tasks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    logged_errors: list[tuple[str, dict[str, object]]] = []

    async def stubborn_task() -> None:
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()

    task = asyncio.create_task(stubborn_task())
    await started.wait()
    scheduler_runtime.runtime_state.active_job_tasks.add(task)
    monkeypatch.setattr(
        scheduler_runtime.logger,
        "error",
        lambda event, **kwargs: logged_errors.append((event, kwargs)),
    )
    try:
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        await scheduler_runtime._drain_active_scheduler_jobs(
            timeout_seconds=0.02,
            cancel_grace_timeout_seconds=0.03,
        )
        elapsed = loop.time() - t0
        assert elapsed < 0.5
        assert any(event == "scheduler_job_cancel_timeout" for event, _ in logged_errors)
    finally:
        scheduler_runtime.runtime_state.active_job_tasks.discard(task)
        release.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_ensure_remaining_global_privileged_user_ignores_expired_break_glass_or_unenrolled_cro(
    db_session: AsyncSession,
    test_user_cro: User,
    test_user_platform_admin: User,
    test_role_cro: Role,
    test_role_employee: Role,
) -> None:
    from app.core.exceptions import ValidationError

    expired_bg_cro = User(
        name="Expired Break-Glass CRO",
        email="expired.cro@example.com",
        external_id="oid-expired-cro",
        role_id=test_role_cro.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
        directory_sync_status="directory_disabled",
        deprovision_reason="directory_disabled",
        break_glass_expires_at=utc_now() - timedelta(minutes=5),
    )
    unenrolled_cro = User(
        name="Invited CRO",
        email="invited.cro@example.com",
        role_id=test_role_cro.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
        local_enrollment_state="invited",
    )
    db_session.add_all([expired_bg_cro, unenrolled_cro])
    await db_session.commit()

    with pytest.raises(ValidationError, match="CRO"):
        await ensure_role_change_keeps_privileged_access(
            db_session,
            current_user=test_user_platform_admin,
            user=test_user_cro,
            new_role=test_role_employee,
            settings=_test_settings(),
        )


@pytest.mark.asyncio
async def test_graph_next_link_validation_and_cycle_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert GraphDirectoryService._extract_next_link_path("https://graph.microsoft.com:99999/v1.0/users?$top=1") is None
    assert GraphDirectoryService._extract_next_link_path("https://graph.microsoft.com:notaport/v1.0/users") is None
    assert GraphDirectoryService._extract_next_link_path("https://graph.microsoft.com/v1.0/applications") is None
    assert GraphDirectoryService._extract_next_link_path("https://graph.microsoft.com/v1.0/users/../groups") is None
    assert GraphDirectoryService._extract_next_link_path("https://graph.microsoft.com/v1.0/users\r\nX: 1") is None
    assert (
        GraphDirectoryService._extract_next_link_path("https://graph.microsoft.com/v1.0/users?$skiptoken=abc")
        == "/users?$skiptoken=abc"
    )

    calls: list[str] = []

    async def cyclic_transport_get(path: str, *, params=None, not_found_is_error: bool = False):
        del params, not_found_is_error
        calls.append(path)
        return {
            "value": [
                {
                    "id": f"oid-{len(calls)}",
                    "displayName": "User",
                    "mail": "u@example.com",
                    "accountEnabled": True,
                }
            ],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/users?$skiptoken=loop",
        }

    settings = _test_settings(directory_provider="graph", entra_client_secret="client-secret")
    service = GraphDirectoryService(settings)
    monkeypatch.setattr(service._transport, "get", cyclic_transport_get)

    users = await service.search_users(query="user", limit=10, skip=0)
    # Initial /users + one unique nextLink page; repeated nextLink breaks immediately instead of looping 20 times.
    assert calls == ["/users", "/users?$skiptoken=loop"]
    assert len(users) == 2


@pytest.mark.asyncio
async def test_directory_search_rejects_skip_above_1000_and_department_scoped_admin(
    client_factory,
    db_session: AsyncSession,
    test_role_platform_admin: Role,
    test_user_platform_admin: User,
) -> None:
    settings = _test_settings(
        debug=True,
        mock_auth_enabled=True,
        directory_provider="ad_emulator",
        ad_emulator_base_url="http://ad-emulator.local",
    )
    async with client_factory(user=test_user_platform_admin, settings=settings) as client:
        too_far = await client.get("/api/v1/directory/users/search?q=john&skip=1001")
        assert too_far.status_code == 422

    scoped_admin = User(
        name="Department Scoped Admin",
        email="dept.dir.admin@example.com",
        role_id=test_role_platform_admin.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(scoped_admin)
    await db_session.commit()
    async with client_factory(user=scoped_admin, settings=settings) as client:
        denied = await client.get("/api/v1/directory/users/search?q=john")
        assert denied.status_code == 403


@pytest.mark.asyncio
async def test_ad_deprovision_identity_changed_result_includes_email(
    db_session: AsyncSession,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas.directory import DirectoryUserRead

    test_user_employee.external_id = "oid-expected"
    db_session.add(test_user_employee)
    await db_session.commit()

    async def mismatched_get_user(self, external_id: str):
        assert external_id == "oid-expected"
        return DirectoryUserRead(
            external_id="oid-different",
            display_name=test_user_employee.name,
            email=test_user_employee.email,
            user_principal_name=test_user_employee.email,
            account_enabled=True,
            source="ad_emulator",
        )

    monkeypatch.setattr(
        "app.services.directory_provider_service.DirectoryProviderService.get_user",
        mismatched_get_user,
    )
    settings = _test_settings(debug=True, directory_provider="ad_emulator", ad_emulator_base_url="http://127.0.0.1:9999")
    result = await ADDeprovisionService.check_user_by_id(
        db_session,
        user_id=test_user_employee.id,
        settings=settings,
        trigger="pytest",
    )
    assert result["status"] == "error"
    assert result["reason"] == "identity_changed"
    assert result["email"] == test_user_employee.email


def test_validate_request_origin_never_falls_back_to_referer_when_origin_header_present() -> None:
    from app.api.v1.endpoints.auth._request_protection import validate_request_origin

    settings = _test_settings(cors_origins=["https://riskhub.example"])

    def _req(headers: dict[str, str]):
        return SimpleNamespace(headers=headers)

    # Explicitly present null or malformed Origin must be rejected even with an allowed Referer.
    null_origin = validate_request_origin(
        _req({"origin": "null", "referer": "https://riskhub.example/login"}),
        settings,
    )
    assert null_origin is not None and null_origin.status_code == 403

    malformed_origin = validate_request_origin(
        _req({"origin": "not-a-valid-origin", "referer": "https://riskhub.example/login"}),
        settings,
    )
    assert malformed_origin is not None and malformed_origin.status_code == 403

    # Absent Origin still permits fallback to allowed Referer.
    referer_only = validate_request_origin(
        _req({"referer": "https://riskhub.example/login"}),
        settings,
    )
    assert referer_only is None


@pytest.mark.asyncio
async def test_can_authenticate_user_fails_closed_when_persisted_user_role_is_unloaded(
    db_session: AsyncSession,
    test_user_employee: User,
) -> None:
    from sqlalchemy import select

    db_session.expunge_all()
    unloaded_user = (
        await db_session.execute(select(User).where(User.id == test_user_employee.id))
    ).scalar_one()
    assert can_authenticate_user(unloaded_user, settings=_test_settings(debug=True)) is False


@pytest.mark.asyncio
async def test_r2a_2_access_scope_passes_settings_to_last_privileged_guards(
    db_session: AsyncSession,
    test_user_cro: User,
    test_user_platform_admin: User,
    test_role_cro: Role,
    test_role_employee: Role,
) -> None:
    """R2A #2: update_access_profile passes settings so unenrolled native accounts do not satisfy last-CRO checks."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.core.exceptions import ValidationError
    from app.services._identity_access_lifecycle.access_scope import update_access_profile

    settings = _test_settings(debug=False, auth_mode="password")
    test_user_cro.access_scope = AccessScope.GLOBAL
    test_user_cro.local_enrollment_state = "enrolled"
    test_user_platform_admin.access_scope = AccessScope.GLOBAL
    test_user_platform_admin.local_enrollment_state = "enrolled"

    # Unenrolled legacy account (local_enrollment_state=None): cannot authenticate in native prod (settings != None).
    unenrolled_cro = User(
        name="R2A2 Unenrolled CRO",
        email="r2a2-unenrolled-cro@example.com",
        role_id=test_role_cro.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
        local_enrollment_state=None,
    )
    # Enrolled department-scoped CRO can authorize business role/scope edits but does NOT satisfy GLOBAL survival.
    dept_cro = User(
        name="R2A2 Dept CRO",
        email="r2a2-dept-cro@example.com",
        role_id=test_role_cro.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
        local_enrollment_state="enrolled",
    )
    db_session.add_all([test_user_cro, test_user_platform_admin, unenrolled_cro, dept_cro])
    await db_session.commit()
    loaded_dept_cro = (
        await db_session.execute(select(User).options(selectinload(User.role)).where(User.id == dept_cro.id))
    ).scalar_one()

    # 1. Deactivating the only effectively enrolled global CRO must fail.
    with pytest.raises(ValidationError, match="last admin/CRO"):
        await update_access_profile(
            db=db_session,
            settings=settings,
            current_user=test_user_platform_admin,
            user_id=test_user_cro.id,
            user_data={"is_active": False},
        )

    # 2. Demoting the only effectively enrolled global CRO must fail.
    with pytest.raises(ValidationError, match="last admin/CRO"):
        await update_access_profile(
            db=db_session,
            settings=settings,
            current_user=loaded_dept_cro,
            user_id=test_user_cro.id,
            user_data={"role_id": test_role_employee.id},
        )

    # 3. Narrowing access_scope of the only effectively enrolled global CRO must fail.
    with pytest.raises(ValidationError, match="last admin/CRO"):
        await update_access_profile(
            db=db_session,
            settings=settings,
            current_user=loaded_dept_cro,
            user_id=test_user_cro.id,
            user_data={"access_scope": AccessScope.DEPARTMENT},
        )


@pytest.mark.asyncio
async def test_r2a_4_start_enrollment_skips_clean_read_commit_on_savepoint_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R2A #4: start_enrollment does not commit clean read transaction on savepoint-joined sessions."""
    from app.services._local_auth import enrollment

    commit_calls: list[str] = []

    class FakeSession:
        def __init__(self, join_mode: str | None) -> None:
            self.sync_session = SimpleNamespace(join_transaction_mode=join_mode)
            self.new = set()
            self.dirty = set()
            self.deleted = set()

        def in_transaction(self) -> bool:
            return True

        def in_nested_transaction(self) -> bool:
            return False

        async def rollback(self) -> None:
            return None

    class StopAfterHash(RuntimeError):
        pass

    async def fake_read_grant(_db, _ctx, _raw, _purpose, *, locked: bool = False):
        if locked:
            raise StopAfterHash()
        return SimpleNamespace(), SimpleNamespace(local_enrollment_state="invited")

    async def fake_commit_local(_db, label: str) -> None:
        commit_calls.append(label)

    async def fake_run_password_work(_fn):
        return "encoded-hash"

    monkeypatch.setattr(enrollment, "read_grant", fake_read_grant)
    monkeypatch.setattr(enrollment, "commit_local", fake_commit_local)
    monkeypatch.setattr(enrollment, "validate_local_password", lambda *_a, **_kw: None)
    monkeypatch.setattr(enrollment, "run_password_work", fake_run_password_work)

    ctx = SimpleNamespace(
        limiter=SimpleNamespace(require=AsyncMock()),
        source="127.0.0.1",
        settings=SimpleNamespace(local_password_blocklist_file=None),
    )

    with pytest.raises(StopAfterHash):
        await enrollment.start_enrollment(
            FakeSession("create_savepoint"),  # type: ignore[arg-type]
            ctx,  # type: ignore[arg-type]
            raw="tok",
            password="StrongPassword!123",
            browser="ua",
        )
    assert commit_calls == []

    with pytest.raises(StopAfterHash):
        await enrollment.start_enrollment(
            FakeSession(None),  # type: ignore[arg-type]
            ctx,  # type: ignore[arg-type]
            raw="tok",
            password="StrongPassword!123",
            browser="ua",
        )
    assert commit_calls == ["start_enrollment_read"]


