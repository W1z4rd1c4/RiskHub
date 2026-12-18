"""Regression tests for Wave 5B caching, invalidation, visibility, logging, security, and nginx fixes."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
import threading
from pathlib import Path

import fakeredis.aioredis
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.dashboard.overview import DASHBOARD_OVERVIEW_CACHE
from app.api.v1.endpoints.orphaned_items import ORPHAN_OVERVIEW_CACHE
from app.api.v1.endpoints.users.summary import SHELL_SUMMARY_CACHE
from app.core import logging as core_logging
from app.core import logging_handlers, logging_runtime
from app.core.ttl_cache import TTLCache
from app.models import (
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
    Department,
    GlobalConfig,
    Notification,
    NotificationType,
    OrphanedItem,
    Risk,
    User,
)
from app.models.approval_request import ApprovalActionType
from app.models.global_config import clear_config_cache
from app.models.risk import RiskStatus
from app.services import approval_queue_visibility
from app.services._config import lookup as config_lookup

REPO_ROOT = Path(__file__).resolve().parents[3]


def _headers_for(user: User) -> dict[str, str]:
    return {"X-Mock-User-Id": str(user.id)}


@pytest.fixture(autouse=True)
def _reset_wave5b_caches():
    SHELL_SUMMARY_CACHE.clear()
    DASHBOARD_OVERVIEW_CACHE.clear()
    ORPHAN_OVERVIEW_CACHE.clear()
    clear_config_cache()
    yield
    SHELL_SUMMARY_CACHE.clear()
    DASHBOARD_OVERVIEW_CACHE.clear()
    ORPHAN_OVERVIEW_CACHE.clear()
    clear_config_cache()


# ---------------------------------------------------------------------------
# 1. Per-Request ContextVar Deduplication of _sync_redis_epoch() (Area 7 H6)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dashboard_overview_syncs_redis_epoch_at_most_once_per_http_request(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    """Dashboard overview issues at most 1 Redis GET per HTTP request and still sees cross-worker bumps."""
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    get_calls: list[str] = []
    real_get = fake_redis.get

    async def counting_get(key: str):
        get_calls.append(key)
        return await real_get(key)

    fake_redis.get = counting_get  # type: ignore[method-assign]

    for key, val in (
        ("medium_risk_min_net_score", "5"),
        ("high_risk_min_net_score", "10"),
        ("critical_risk_min_net_score", "16"),
    ):
        db_session.add(
            GlobalConfig(
                key=key,
                value=val,
                value_type="int",
                category="risk_thresholds",
                display_name=key,
            )
        )
    await db_session.commit()

    config_lookup.configure_config_cache_redis(fake_redis)
    try:
        resp1 = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user))
        assert resp1.status_code == 200
        assert len(get_calls) == 1
        assert resp1.json()["summary"]["risk_thresholds"]["high"] == 10

        # Simulate another worker changing DB config + bumping Redis epoch.
        from sqlalchemy import update

        await db_session.execute(
            update(GlobalConfig)
            .where(GlobalConfig.key == "high_risk_min_net_score")
            .values(value="12")
        )
        await db_session.commit()
        await fake_redis.incr(config_lookup._REDIS_EPOCH_KEY)
        DASHBOARD_OVERVIEW_CACHE.clear()

        resp2 = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user))
        assert resp2.status_code == 200
        # Exactly 1 Redis GET in the second HTTP request as well, and zero staleness.
        assert len(get_calls) == 2
        assert resp2.json()["summary"]["risk_thresholds"]["high"] == 12
    finally:
        config_lookup.configure_config_cache_redis(None)
        await fake_redis.aclose()


@pytest.mark.asyncio
async def test_sync_redis_epoch_outside_http_request_always_syncs_fresh(
    db_session: AsyncSession,
) -> None:
    """Outside HTTP request middleware, config lookups still sync Redis epoch on each call."""
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    get_count = 0
    real_get = fake_redis.get

    async def counting_get(key: str):
        nonlocal get_count
        get_count += 1
        return await real_get(key)

    fake_redis.get = counting_get  # type: ignore[method-assign]

    cfg = GlobalConfig(
        key="non_http_epoch_key",
        value="100",
        value_type="int",
        category="test",
        display_name="Non HTTP Epoch Key",
    )
    db_session.add(cfg)
    await db_session.commit()

    config_lookup.configure_config_cache_redis(fake_redis)
    try:
        assert await config_lookup.get_config_value(db_session, "non_http_epoch_key", 0) == 100
        assert get_count == 1

        cfg.value = "200"
        await db_session.commit()
        await fake_redis.incr(config_lookup._REDIS_EPOCH_KEY)

        assert await config_lookup.get_config_value(db_session, "non_http_epoch_key", 0) == 200
        assert get_count == 2
    finally:
        config_lookup.configure_config_cache_redis(None)
        await fake_redis.aclose()


# ---------------------------------------------------------------------------
# 2. approval_queue_visibility.py + TTLCache + Cache Invalidation (Area 7 H2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_queue_visibility_empty_queue_fast_path_skips_proposal_scans(
    db_session: AsyncSession,
    test_user_employee: User,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zero pending approvals skips all 4 proposal scans and resource visibility subqueries."""
    called: list[str] = []

    async def _fail_if_called(name: str):
        called.append(name)
        raise AssertionError(f"{name} should not run when pending queue is empty")

    monkeypatch.setattr(
        approval_queue_visibility,
        "valid_extended_process_approval_ids",
        lambda *a, **kw: _fail_if_called("valid_extended_process_approval_ids"),
    )
    monkeypatch.setattr(
        approval_queue_visibility,
        "valid_asset_approvals",
        lambda *a, **kw: _fail_if_called("valid_asset_approvals"),
    )
    monkeypatch.setattr(
        approval_queue_visibility,
        "valid_vendor_approvals",
        lambda *a, **kw: _fail_if_called("valid_vendor_approvals"),
    )
    monkeypatch.setattr(
        approval_queue_visibility,
        "valid_threat_approvals",
        lambda *a, **kw: _fail_if_called("valid_threat_approvals"),
    )
    monkeypatch.setattr(
        approval_queue_visibility,
        "_approval_resource_visibility_clause",
        lambda *a, **kw: _fail_if_called("_approval_resource_visibility_clause"),
    )

    assert (
        await approval_queue_visibility.count_visible_pending_approvals_for_user(
            db_session,
            current_user=test_user_employee,
        )
        == 0
    )
    assert (
        await approval_queue_visibility.count_visible_pending_approvals_for_user(
            db_session,
            current_user=test_user_cro,
        )
        == 0
    )
    empty_query = await approval_queue_visibility.build_visible_pending_approvals_query(
        db_session,
        current_user=test_user_cro,
    )
    assert (await db_session.execute(empty_query)).scalars().all() == []
    assert called == []


@pytest.mark.asyncio
async def test_approval_queue_visibility_privileged_user_skips_resource_visibility_subquery(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Privileged users never execute wasted _approval_resource_visibility_clause subqueries."""
    risk = Risk(
        risk_id_code="R-W5B-PRIV-001",
        name="Privileged Visibility Fast Path Risk",
        process="Ops",
        description="",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.flush()
    db_session.add(
        ApprovalRequest(
            resource_type=ApprovalResourceType.RISK,
            resource_id=risk.id,
            resource_name=risk.name,
            action_type=ApprovalActionType.EDIT,
            pending_changes={"name": {"old": risk.name, "new": "Renamed"}},
            requested_by_id=test_user_employee.id,
            reason="Need review",
            status=ApprovalStatus.PENDING,
        )
    )
    await db_session.commit()

    visibility_calls = 0
    real_visibility = approval_queue_visibility._approval_resource_visibility_clause

    async def spy_visibility(db, current_user):
        nonlocal visibility_calls
        visibility_calls += 1
        return await real_visibility(db, current_user)

    monkeypatch.setattr(approval_queue_visibility, "_approval_resource_visibility_clause", spy_visibility)

    cro_count = await approval_queue_visibility.count_visible_pending_approvals_for_user(
        db_session,
        current_user=test_user_cro,
    )
    assert cro_count == 1
    assert visibility_calls == 0

    # Non-privileged user still computes resource visibility accurately.
    employee_count = await approval_queue_visibility.count_visible_pending_approvals_for_user(
        db_session,
        current_user=test_user_employee,
    )
    assert employee_count == 1
    assert visibility_calls == 1


def test_ttl_cache_copy_on_access_false_and_targeted_user_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from copy import deepcopy as real_deepcopy

    from app.core import ttl_cache as ttl_cache_module

    copy_calls = 0

    def _counting_deepcopy(value, memo=None):
        nonlocal copy_calls
        copy_calls += 1
        return real_deepcopy(value, memo)

    monkeypatch.setattr(ttl_cache_module, "deepcopy", _counting_deepcopy)
    cache = TTLCache[dict[str, int]](ttl_seconds=60, max_entries=10, copy_on_access=False)

    val_a = {"count": 1}
    val_b = {"count": 2}
    cache.set((101, "all", None), val_a)
    cache.set((101, "dept", 5), val_a)
    cache.set((202, "all", None), val_b)

    assert cache.get((101, "all", None)) is val_a
    assert copy_calls == 0

    removed = cache.invalidate_user(101)
    assert removed == 2
    assert cache.get((101, "all", None)) is None
    assert cache.get((101, "dept", 5)) is None
    assert cache.get((202, "all", None)) is val_b


@pytest.mark.asyncio
async def test_notifications_read_state_mutations_immediately_invalidate_shell_summary_cache(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user_employee: User,
) -> None:
    """Marking notifications read/unread/read-all immediately updates shell summary badge counts."""
    n1 = Notification(
        user_id=test_user_employee.id,
        type=NotificationType.KRI_DUE_SOON,
        title="Notice 1",
        message="First unread",
    )
    n2 = Notification(
        user_id=test_user_employee.id,
        type=NotificationType.KRI_DUE_SOON,
        title="Notice 2",
        message="Second unread",
    )
    db_session.add_all([n1, n2])
    await db_session.commit()
    await db_session.refresh(n1)
    await db_session.refresh(n2)

    headers = _headers_for(test_user_employee)
    initial = await client.get("/api/v1/users/me/shell-summary", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["unread_notifications_count"] == 2

    read_resp = await client.post(f"/api/v1/notifications/{n1.id}/read", headers=headers)
    assert read_resp.status_code == 200
    after_read = await client.get("/api/v1/users/me/shell-summary", headers=headers)
    assert after_read.status_code == 200
    assert after_read.json()["unread_notifications_count"] == 1

    unread_resp = await client.post(f"/api/v1/notifications/{n1.id}/unread", headers=headers)
    assert unread_resp.status_code == 200
    after_unread = await client.get("/api/v1/users/me/shell-summary", headers=headers)
    assert after_unread.status_code == 200
    assert after_unread.json()["unread_notifications_count"] == 2

    read_all_resp = await client.post("/api/v1/notifications/read-all", headers=headers)
    assert read_all_resp.status_code == 204
    after_read_all = await client.get("/api/v1/users/me/shell-summary", headers=headers)
    assert after_read_all.status_code == 200
    assert after_read_all.json()["unread_notifications_count"] == 0


@pytest.mark.asyncio
async def test_orphan_resolve_immediately_invalidates_shell_summary_cache(
    client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    test_user_cro: User,
) -> None:
    """Resolving an orphan immediately clears cached shell summary orphan_total_count."""
    risk = Risk(
        risk_id_code="R-W5B-ORPH-001",
        name="Wave 5B Orphan Risk",
        process="Ops",
        description="",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.flush()
    orphan = OrphanedItem(
        item_type="risk",
        item_id=risk.id,
        previous_owner_id=test_user.id,
        status="pending",
    )
    db_session.add(orphan)
    await db_session.commit()
    await db_session.refresh(orphan)

    headers = _headers_for(test_user_cro)
    before = await client.get("/api/v1/users/me/shell-summary", headers=headers)
    assert before.status_code == 200
    assert before.json()["orphan_total_count"] == 1

    resolve_resp = await client.post(
        f"/api/v1/orphaned-items/{orphan.id}/resolve",
        json={"new_owner_id": test_user_cro.id, "department_id": test_department.id},
        headers=headers,
    )
    assert resolve_resp.status_code == 200, resolve_resp.text

    after = await client.get("/api/v1/users/me/shell-summary", headers=headers)
    assert after.status_code == 200
    assert after.json()["orphan_total_count"] == 0


# ---------------------------------------------------------------------------
# 3. Off-Event-Loop flock Logging + Multi-Worker Rotation Sync (H3 + H5)
# ---------------------------------------------------------------------------


def test_async_queue_logging_runs_off_caller_thread_and_preserves_context(tmp_path: Path) -> None:
    """QueueHandler + FlushableQueueListener writes logs on a background thread preserving context vars."""
    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)
    emit_threads: list[int] = []
    main_thread_id = threading.get_ident()

    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )

        root_logger = logging.getLogger()
        assert len(root_logger.handlers) == 1
        assert isinstance(root_logger.handlers[0], logging_handlers.StructlogQueueHandler)

        listener = logging_runtime.get_active_queue_listener()
        assert listener is not None
        assert listener._thread is not None and listener._thread.is_alive()

        # Spy on LockedRotatingFileHandler emit thread inside listener.
        for handler in listener.handlers:
            if isinstance(handler, logging_handlers.LockedRotatingFileHandler):
                real_emit = handler.emit

                def _recording_emit(record, _real=real_emit):
                    emit_threads.append(threading.get_ident())
                    return _real(record)

                handler.emit = _recording_emit  # type: ignore[method-assign]

        req_tok = core_logging.request_id_ctx.set("req-async-5b")
        user_tok = core_logging.user_id_ctx.set(42)
        ip_tok = core_logging.client_ip_ctx.set("10.0.0.9")
        try:
            core_logging.get_audit_logger().info("async_audit_event", feature="audit")
            logging.getLogger("uvicorn.access").info("foreign stdlib access %s", "GET /health")
        finally:
            core_logging.request_id_ctx.reset(req_tok)
            core_logging.user_id_ctx.reset(user_tok)
            core_logging.client_ip_ctx.reset(ip_tok)

        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True
        assert emit_threads, "Expected file handlers to emit records"
        assert all(tid != main_thread_id for tid in emit_threads)

        audit_lines = (tmp_path / "audit.json.log").read_text(encoding="utf-8").strip().splitlines()
        assert audit_lines
        audit_entry = json.loads(audit_lines[-1])
        assert audit_entry["event"] == "async_audit_event"
        assert audit_entry["request_id"] == "req-async-5b"
        assert audit_entry["user_id"] == 42
        assert audit_entry["client_ip"] == "10.0.0.9"

        app_lines = (tmp_path / "app.json.log").read_text(encoding="utf-8").strip().splitlines()
        assert app_lines
        app_entry = json.loads(app_lines[-1])
        assert app_entry["event"] == "foreign stdlib access GET /health"
        assert app_entry["request_id"] == "req-async-5b"
        assert app_entry["user_id"] == 42
        assert app_entry["client_ip"] == "10.0.0.9"

        logging_runtime.shutdown_logging_runtime()
        assert logging_runtime.get_active_queue_listener() is None
    finally:
        core_logging.configure_logging_from_snapshot(original_config)


def test_multi_worker_log_rotation_sync_reloads_max_bytes_and_backup_count_live(tmp_path: Path) -> None:
    """Sibling worker handlers pick up newly published maxBytes/backupCount without restart."""
    app_handler = logging_handlers.build_file_handler(
        log_file=str(tmp_path / "app.json.log"),
        size_bytes=10 * 1024 * 1024,
        backup_count=10,
        formatter=logging.Formatter("%(message)s"),
        audit=False,
        config_check_interval_seconds=0.0,
    )
    audit_handler = logging_handlers.build_file_handler(
        log_file=str(tmp_path / "audit.json.log"),
        size_bytes=50 * 1024 * 1024,
        backup_count=30,
        formatter=logging.Formatter("%(message)s"),
        audit=True,
        config_check_interval_seconds=0.0,
    )
    try:
        logging_handlers.publish_log_rotation_config(
            log_directory=tmp_path,
            app_rotation_size_mb=22,
            app_retention_count=7,
            audit_rotation_size_mb=33,
            audit_retention_count=12,
        )
        app_handler.handle(logging.LogRecord("app.worker2", logging.INFO, __file__, 0, "sync-app", (), None))
        audit_handler.handle(logging.LogRecord("audit", logging.INFO, __file__, 0, "sync-audit", (), None))

        assert app_handler.maxBytes == 22 * 1024 * 1024
        assert app_handler.backupCount == 7
        assert audit_handler.maxBytes == 33 * 1024 * 1024
        assert audit_handler.backupCount == 12
    finally:
        app_handler.close()
        audit_handler.close()


@pytest.mark.asyncio
async def test_admin_log_config_post_publishes_rotation_config_file(
    auth_client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/v1/admin/logs/config atomically publishes shared rotation settings after commit."""
    monkeypatch.setenv("RISKHUB_LOG_DIR", str(tmp_path))
    monkeypatch.setattr("app.api.v1.endpoints.admin.log_config.reconfigure_log_rotation", lambda **_: None)

    payload = {
        "app_log_rotation_size_mb": 18,
        "app_log_retention_count": 11,
        "audit_log_rotation_size_mb": 40,
        "audit_log_retention_count": 25,
    }
    resp = await auth_client.post("/api/v1/admin/logs/config", json=payload)
    assert resp.status_code == 200, resp.text

    published_path = tmp_path / logging_handlers.ROTATION_CONFIG_FILENAME
    assert published_path.exists()
    data = json.loads(published_path.read_text(encoding="utf-8"))
    assert data["app_rotation_size_mb"] == 18
    assert data["app_retention_count"] == 11
    assert data["audit_rotation_size_mb"] == 40
    assert data["audit_retention_count"] == 25


# ---------------------------------------------------------------------------
# 4. Lazy DUMMY_PASSWORD_HASH Initialization (Area 7 L2)
# ---------------------------------------------------------------------------


def test_security_module_import_does_not_eagerly_compute_dummy_password_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Importing app.core.security must not run Argon2id hashing at module import time."""
    from pwdlib import PasswordHash

    hash_calls: list[str] = []
    real_hash = PasswordHash.hash

    def _spy_hash(self, password, *args, **kwargs):
        hash_calls.append(str(password))
        return real_hash(self, password, *args, **kwargs)

    monkeypatch.setattr(PasswordHash, "hash", _spy_hash)
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.delitem(sys.modules, "pytest", raising=False)

    security_path = REPO_ROOT / "backend" / "app" / "core" / "security.py"
    spec = importlib.util.spec_from_file_location("_test_lazy_dummy_security", security_path)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)

    assert hash_calls == []
    assert loaded.DUMMY_PASSWORD_HASH.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert loaded.get_dummy_password_hash() == loaded.DUMMY_PASSWORD_HASH
    assert loaded._bounded_password_hash(loaded.DUMMY_PASSWORD_HASH) is True
    assert loaded.verify_password("not-the-dummy-secret", loaded.DUMMY_PASSWORD_HASH) is False


# ---------------------------------------------------------------------------
# 5. Cache-Control / ETag / 304 / no-store on public-config & public-risk-types
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_public_config_and_public_risk_types_etag_304_and_no_store_for_cro_only_keys(
    client_employee: AsyncClient,
    client_cro: AsyncClient,
    db_session: AsyncSession,
) -> None:
    cfg = GlobalConfig(
        key="kri_reminder_days_before",
        value="5",
        value_type="int",
        category="kri",
        display_name="KRI Reminder Days Before",
        is_editable=True,
    )
    cro_only = GlobalConfig(
        key="cro_private_threshold_secret",
        value="top-secret-42",
        value_type="string",
        category="system",
        display_name="CRO Private Setting",
        is_editable=False,
    )
    db_session.add_all([cfg, cro_only])
    await db_session.commit()

    def _vary_tokens(resp) -> set[str]:
        return {token.strip() for token in (resp.headers.get("vary") or "").split(",") if token.strip()}

    # Allowlisted DB-backed key: private, no-cache + Vary + deterministic ETag + 304 on If-None-Match.
    ok_config = await client_employee.get("/api/v1/riskhub/public-config/kri_reminder_days_before")
    assert ok_config.status_code == 200
    assert ok_config.headers.get("cache-control") == "private, no-cache"
    assert {"Authorization", "Cookie"} <= _vary_tokens(ok_config)
    etag = ok_config.headers.get("etag")
    assert etag and etag.startswith('"') and etag.endswith('"')

    not_modified = await client_employee.get(
        "/api/v1/riskhub/public-config/kri_reminder_days_before",
        headers={"If-None-Match": etag},
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert not_modified.headers.get("cache-control") == "private, no-cache"
    assert {"Authorization", "Cookie"} <= _vary_tokens(not_modified)
    assert not_modified.headers.get("etag") == etag

    # Weak ETag comparison (e.g. nginx gzip W/...) also yields 304.
    weak_not_modified = await client_employee.get(
        "/api/v1/riskhub/public-config/kri_reminder_days_before",
        headers={"If-None-Match": f"W/{etag}"},
    )
    assert weak_not_modified.status_code == 304

    # Immediate freshness right after settings save: mutated value invalidates old ETag.
    cfg.value = "9"
    await db_session.commit()
    clear_config_cache()
    refreshed = await client_employee.get(
        "/api/v1/riskhub/public-config/kri_reminder_days_before",
        headers={"If-None-Match": etag},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["value"] == 9
    assert refreshed.headers.get("etag") != etag

    # Allowlisted default fallback key (total_assets_value) supports ETag/304 too.
    default_assets = await client_employee.get("/api/v1/riskhub/public-config/total_assets_value")
    assert default_assets.status_code == 200
    assert default_assets.headers.get("cache-control") == "private, no-cache"
    assert {"Authorization", "Cookie"} <= _vary_tokens(default_assets)
    assets_etag = default_assets.headers.get("etag")
    assert assets_etag
    assets_304 = await client_employee.get(
        "/api/v1/riskhub/public-config/total_assets_value",
        headers={"If-None-Match": assets_etag},
    )
    assert assets_304.status_code == 304

    # Allowlisted /public-risk-types: private, no-cache + Vary + ETag + 304.
    risk_types = await client_employee.get("/api/v1/riskhub/public-risk-types")
    assert risk_types.status_code == 200
    assert risk_types.headers.get("cache-control") == "private, no-cache"
    assert {"Authorization", "Cookie"} <= _vary_tokens(risk_types)
    rt_etag = risk_types.headers.get("etag")
    assert rt_etag
    rt_304 = await client_employee.get(
        "/api/v1/riskhub/public-risk-types",
        headers={"If-None-Match": rt_etag},
    )
    assert rt_304.status_code == 304
    assert rt_304.content == b""
    assert rt_304.headers.get("etag") == rt_etag

    # Non-allowlisted CRO-only key: NEVER cached (no-store + Vary, no ETag, never 304).
    cro_resp = await client_cro.get("/api/v1/riskhub/public-config/cro_private_threshold_secret")
    assert cro_resp.status_code == 200
    assert cro_resp.headers.get("cache-control") == "no-store"
    assert {"Authorization", "Cookie"} <= _vary_tokens(cro_resp)
    assert cro_resp.headers.get("etag") is None
    cro_wild = await client_cro.get(
        "/api/v1/riskhub/public-config/cro_private_threshold_secret",
        headers={"If-None-Match": "*"},
    )
    assert cro_wild.status_code == 200
    assert cro_wild.headers.get("cache-control") == "no-store"

    # Error responses never advertise cacheable headers.
    denied = await client_employee.get("/api/v1/riskhub/public-config/internal_only_secret")
    assert denied.status_code == 403
    assert denied.headers.get("etag") is None
    assert "private, no-cache" not in (denied.headers.get("cache-control") or "")

    missing = await client_cro.get("/api/v1/riskhub/public-config/nonexistent_wave5b_key")
    assert missing.status_code == 404
    assert missing.headers.get("etag") is None
    assert "private, no-cache" not in (missing.headers.get("cache-control") or "")


# ---------------------------------------------------------------------------
# 6. Nginx text/csv gzip_types in BOTH Configs (Area 7 M4)
# ---------------------------------------------------------------------------


def test_nginx_configs_include_text_csv_in_gzip_types() -> None:
    for rel_path in (
        "frontend/nginx.conf",
        "scripts/deploy/templates/linux/nginx-site.conf.tmpl",
    ):
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert "gzip_types" in text, rel_path
        gzip_block = text.split("gzip_types", 1)[1].split(";", 1)[0]
        assert "text/csv" in gzip_block, f"text/csv missing from gzip_types in {rel_path}"


# ---------------------------------------------------------------------------
# 7. Wave 5 R1A Logging Reliability, Reconfigure Swap, Fork Safety & Sync Drift
# ---------------------------------------------------------------------------


def test_queue_handler_never_drops_audit_records_under_queue_saturation(tmp_path: Path) -> None:
    """When queue is saturated, audit records emit synchronously via fallback with separate counter."""
    import queue

    audit_log = tmp_path / "audit.json.log"
    app_log = tmp_path / "app.json.log"
    formatter = logging.Formatter("%(name)s:%(message)s")
    app_handler = logging_handlers.build_file_handler(
        log_file=str(app_log),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=formatter,
        audit=False,
    )
    audit_handler = logging_handlers.build_file_handler(
        log_file=str(audit_log),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=formatter,
        audit=True,
    )
    bounded_queue: queue.Queue[object] = queue.Queue(maxsize=1)
    # Pre-fill queue so every put_nowait raises queue.Full.
    bounded_queue.put_nowait(logging.LogRecord("app.filler", logging.INFO, __file__, 0, "filler", (), None))

    q_handler = logging_handlers.StructlogQueueHandler(
        bounded_queue,
        fallback_handlers=(app_handler, audit_handler),
        audit_enqueue_timeout=0.01,
    )
    try:
        # 1. Non-audit record is dropped non-blocking when queue is full.
        q_handler.emit(logging.LogRecord("app.noisy", logging.INFO, __file__, 0, "dropped-msg", (), None))
        assert q_handler.dropped_records == 1
        assert q_handler.audit_fallback_records == 0

        # 2. Audit logger record bypasses full queue via synchronous fallback (NEVER dropped).
        q_handler.emit(logging.LogRecord("audit", logging.INFO, __file__, 0, "critical-audit-1", (), None))
        assert q_handler.dropped_records == 1
        assert q_handler.audit_fallback_records == 1

        # 3. Record tagged with feature="audit" also bypasses full queue via synchronous fallback.
        featured = logging.LogRecord("app.security", logging.WARNING, __file__, 0, "featured-audit-2", (), None)
        setattr(featured, "feature", "audit")
        q_handler.emit(featured)
        assert q_handler.dropped_records == 1
        assert q_handler.audit_fallback_records == 2

        assert "audit:critical-audit-1" in audit_log.read_text(encoding="utf-8")
        assert "app.security:featured-audit-2" in app_log.read_text(encoding="utf-8")
    finally:
        q_handler.close()
        app_handler.close()
        audit_handler.close()


def test_flushable_queue_listener_enqueue_sentinel_emits_evicted_audit_and_timeout_keeps_handlers_open(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """enqueue_sentinel never drops evicted audit records; stop timeout drains audit & leaves handlers open."""
    import queue

    # Part A: Full queue containing an audit record -> enqueue_sentinel emits evicted audit synchronously.
    audit_log_a = tmp_path / "evict_audit.json.log"
    audit_handler_a = logging_handlers.build_file_handler(
        log_file=str(audit_log_a),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=logging.Formatter("%(message)s"),
        audit=True,
    )
    full_queue: queue.Queue[object] = queue.Queue(maxsize=1)
    full_queue.put_nowait(logging.LogRecord("audit", logging.INFO, __file__, 0, "evicted-must-persist", (), None))
    listener_a = logging_handlers.FlushableQueueListener(
        full_queue,
        audit_handler_a,
        respect_handler_level=True,
        sentinel_timeout=0.02,
    )
    try:
        listener_a.enqueue_sentinel()
        assert listener_a.evicted_audit_records == 1
        assert "evicted-must-persist" in audit_log_a.read_text(encoding="utf-8")
        assert full_queue.get_nowait() is getattr(listener_a, "_sentinel", None)
    finally:
        audit_handler_a.close()

    # Part B: Stalled listener thread -> stop times out -> drains queued audit records, logs warning,
    # and _stop_active_queue_listener_locked() MUST NOT close underlying handlers while thread is alive!
    entered_stall = threading.Event()
    release_stall = threading.Event()
    closed_flags = {"stalled": False, "audit": False}

    class _StalledNonAuditHandler(logging.Handler):
        def __init__(self) -> None:
            super().__init__(logging.INFO)
            self.addFilter(logging_handlers.NonAuditFilter())

        def emit(self, record: logging.LogRecord) -> None:
            entered_stall.set()
            release_stall.wait(timeout=5.0)

        def close(self) -> None:
            closed_flags["stalled"] = True
            super().close()

    audit_log_b = tmp_path / "timeout_audit.json.log"
    audit_handler_b = logging_handlers.build_file_handler(
        log_file=str(audit_log_b),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=logging.Formatter("%(message)s"),
        audit=True,
    )
    real_audit_close = audit_handler_b.close

    def _spy_audit_close() -> None:
        closed_flags["audit"] = True
        real_audit_close()

    audit_handler_b.close = _spy_audit_close  # type: ignore[method-assign]
    stalled_handler = _StalledNonAuditHandler()

    stall_queue: queue.Queue[object] = queue.Queue(maxsize=4)
    stalled_listener = logging_handlers.FlushableQueueListener(
        stall_queue,
        stalled_handler,
        audit_handler_b,
        respect_handler_level=True,
        sentinel_timeout=0.05,
        stop_timeout=0.05,
    )
    stalled_listener.start()
    try:
        stall_queue.put_nowait(logging.LogRecord("app.slow", logging.INFO, __file__, 0, "block-listener", (), None))
        assert entered_stall.wait(timeout=2.0)
        # Queue an audit record behind the stalled non-audit emit.
        stall_queue.put_nowait(logging.LogRecord("audit", logging.INFO, __file__, 0, "drained-on-timeout", (), None))

        with logging_runtime._runtime_lock:
            logging_runtime._active_queue_listener = stalled_listener
            logging_runtime._active_listener_handlers = [stalled_handler, audit_handler_b]
            with caplog.at_level(logging.WARNING, logger="app.core"):
                stopped = logging_runtime._stop_active_queue_listener_locked()

        assert stopped is False
        assert stalled_listener.is_alive is True
        assert closed_flags["stalled"] is False
        assert closed_flags["audit"] is False
        assert "drained-on-timeout" in audit_log_b.read_text(encoding="utf-8")
        assert any("timed out" in rec.getMessage() or "remained alive" in rec.getMessage() for rec in caplog.records)
    finally:
        release_stall.set()
        assert stalled_listener.stop_and_wait(timeout=3.0) is True
        stalled_handler.close()
        audit_handler_b.close()


def test_reconfigure_logging_runtime_swaps_handlers_before_stopping_old_listener_with_zero_drop(
    tmp_path: Path,
) -> None:
    """Concurrent logging during async reconfigure never sees an empty root_logger or loses records."""
    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)
    stop_observations: list[tuple[int, bool]] = []

    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )
        first_listener = logging_runtime.get_active_queue_listener()
        assert first_listener is not None
        first_q_handler = logging.getLogger().handlers[0]
        real_stop = first_listener.stop_and_wait

        def _observing_stop(timeout: float | None = None) -> bool:
            root_handlers = list(logging.getLogger().handlers)
            stop_observations.append((len(root_handlers), first_q_handler not in root_handlers))
            return real_stop(timeout=timeout)

        first_listener.stop_and_wait = _observing_stop  # type: ignore[method-assign]

        # Emit concurrently from worker threads while reconfiguring repeatedly.
        total_per_thread = 60
        thread_count = 3
        expected_ids: set[str] = set()
        barrier = threading.Barrier(thread_count + 1)

        def _producer(worker_idx: int) -> None:
            audit_log = core_logging.get_audit_logger()
            barrier.wait()
            for i in range(total_per_thread):
                marker = f"reconf-{worker_idx}-{i}"
                audit_log.info(marker, feature="audit")

        for w in range(thread_count):
            for i in range(total_per_thread):
                expected_ids.add(f"reconf-{w}-{i}")

        threads = [threading.Thread(target=_producer, args=(w,)) for w in range(thread_count)]
        for t in threads:
            t.start()
        barrier.wait()

        for size_mb in (12, 16, 20):
            logging_runtime.configure_logging_runtime(
                context_processor=core_logging.add_context_vars,
                active_config=active_snapshot,
                log_directory=tmp_path,
                default_app_size_mb=10,
                default_app_count=10,
                default_audit_size_mb=50,
                default_audit_count=30,
                log_level="INFO",
                json_console=True,
                app_rotation_size_mb=size_mb,
                audit_rotation_size_mb=size_mb + 10,
                async_queue=True,
            )

        for t in threads:
            t.join(timeout=10.0)

        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True
        # When old listener stopped, new handler was ALREADY attached and old handler detached!
        assert stop_observations == [(1, True)]

        audit_lines = (tmp_path / "audit.json.log").read_text(encoding="utf-8").strip().splitlines()
        recorded_events = {json.loads(line)["event"] for line in audit_lines if line.strip()}
        missing = expected_ids - recorded_events
        assert missing == set(), (
            f"Lost {len(missing)} audit records during concurrent reconfigure: {sorted(missing)[:5]}"
        )
    finally:
        logging_runtime.shutdown_logging_runtime()
        core_logging.configure_logging_from_snapshot(original_config)


def test_fork_hooks_reinit_runtime_lock_and_rebuild_fresh_file_streams(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After fork, _runtime_lock is reinitialized and _reset_queue_after_fork opens fresh streams."""
    import os

    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)
    original_lock = logging_runtime._runtime_lock

    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )
        parent_listener = logging_runtime.get_active_queue_listener()
        assert parent_listener is not None
        parent_file_handlers = [
            h for h in parent_listener.handlers if isinstance(h, logging_handlers.LockedRotatingFileHandler)
        ]
        parent_streams = [h.stream for h in parent_file_handlers]
        assert len(parent_file_handlers) == 2

        # Exercise parent before/after fork hooks cleanly.
        logging_runtime._at_fork_before()
        logging_runtime._at_fork_after_in_parent()

        # Simulate forked child: stop parent listener first so no real thread is leaked in test process,
        # then invoke _at_fork_after_in_child and bump PID.
        assert parent_listener.stop_and_wait(timeout=3.0) is True
        logging_runtime._at_fork_after_in_child()
        assert logging_runtime._runtime_lock is not original_lock
        assert logging_runtime.get_active_queue_listener() is None

        real_pid = os.getpid()
        monkeypatch.setattr(os, "getpid", lambda: real_pid + 999)
        core_logging.get_audit_logger().info("child_after_fork_event", feature="audit")
        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True

        child_listener = logging_runtime.get_active_queue_listener()
        assert child_listener is not None and child_listener is not parent_listener
        child_file_handlers = [
            h for h in child_listener.handlers if isinstance(h, logging_handlers.LockedRotatingFileHandler)
        ]
        assert len(child_file_handlers) == 2
        # Child rebuilt completely fresh handler instances and fresh TextIOWrapper streams.
        assert all(ch not in parent_file_handlers for ch in child_file_handlers)
        assert all(ch.stream is not None and ch.stream not in parent_streams for ch in child_file_handlers)
        assert "child_after_fork_event" in (tmp_path / "audit.json.log").read_text(encoding="utf-8")
    finally:
        logging_runtime.shutdown_logging_runtime()
        core_logging.configure_logging_from_snapshot(original_config)


@pytest.mark.asyncio
async def test_sibling_worker_syncs_active_logging_config_and_rollback_never_reverts_to_stale_defaults(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sibling worker active_config stays synced with persisted rotation settings across reload & rollback."""
    from app.api.v1.endpoints.admin.log_config import update_log_config
    from app.schemas.admin import LogConfigUpdate

    original_config = core_logging.get_active_logging_config()
    try:
        with monkeypatch.context() as mp:
            mp.setenv("RISKHUB_LOG_DIR", str(tmp_path))
            # Worker 2 starts with startup defaults (10/10 app, 50/30 audit).
            core_logging.configure_logging(
                log_level="WARNING",
                json_console=False,
                app_rotation_size_mb=10,
                app_retention_count=10,
                audit_rotation_size_mb=50,
                audit_retention_count=30,
            )
            # Worker 1 persists updated settings in DB and publishes shared rotation file.
            for key, val in (
                ("app_log_rotation_size_mb", "22"),
                ("app_log_retention_count", "7"),
                ("audit_log_rotation_size_mb", "33"),
                ("audit_log_retention_count", "12"),
            ):
                db_session.add(
                    GlobalConfig(
                        key=key,
                        value=val,
                        value_type="int",
                        category="system",
                        display_name=key,
                        is_editable=True,
                    )
                )
            await db_session.commit()
            logging_handlers.publish_log_rotation_config(
                log_directory=tmp_path,
                app_rotation_size_mb=22,
                app_retention_count=7,
                audit_rotation_size_mb=33,
                audit_retention_count=12,
            )

            # 1. Emitting a log triggers _sync_rotation_config_if_changed(), updating _active_logging_config live.
            app_handler = next(
                h
                for h in logging.getLogger().handlers
                if isinstance(h, logging_handlers.LockedRotatingFileHandler) and h._config_section == "app"
            )
            app_handler._config_check_interval_seconds = 0.0
            app_handler.handle(logging.LogRecord("app.sibling", logging.WARNING, __file__, 0, "trigger-sync", (), None))
            assert core_logging._active_logging_config["app_rotation_size_mb"] == 22
            assert core_logging._active_logging_config["app_retention_count"] == 7
            assert core_logging._active_logging_config["audit_rotation_size_mb"] == 33
            assert core_logging._active_logging_config["audit_retention_count"] == 12

            # 2. Reading get_active_logging_config() on a sibling worker before any log emission also syncs disk.
            logging_handlers.publish_log_rotation_config(
                log_directory=tmp_path,
                app_rotation_size_mb=24,
                app_retention_count=8,
                audit_rotation_size_mb=36,
                audit_retention_count=14,
            )
            synced = core_logging.get_active_logging_config()
            assert synced["app_rotation_size_mb"] == 24
            assert synced["app_retention_count"] == 8
            assert synced["audit_rotation_size_mb"] == 36
            assert synced["audit_retention_count"] == 14
            assert synced["log_level"] == "WARNING"
            assert synced["json_console"] is False

            # 3. Even if in-process defaults were still stale (no file on disk), rollback on failed
            # POST /admin/logs/config restores persisted DB values (22/7/33/12), NOT stale 10/10/50/30.
            (tmp_path / logging_handlers.ROTATION_CONFIG_FILENAME).unlink()
            core_logging.configure_logging(
                log_level="WARNING",
                json_console=False,
                app_rotation_size_mb=10,
                app_retention_count=10,
                audit_rotation_size_mb=50,
                audit_retention_count=30,
            )

            async def _fail_commit():
                raise RuntimeError("simulated commit failure on sibling worker")

            mp.setattr(db_session, "commit", _fail_commit)
            with pytest.raises(RuntimeError, match="simulated commit failure on sibling worker"):
                await update_log_config(
                    LogConfigUpdate(
                        app_log_rotation_size_mb=99,
                        app_log_retention_count=4,
                        audit_log_rotation_size_mb=88,
                        audit_log_retention_count=5,
                    ),
                    db=db_session,
                    admin_user=None,
                )

            restored = core_logging.get_active_logging_config()
            assert restored["log_level"] == "WARNING"
            assert restored["json_console"] is False
            assert restored["app_rotation_size_mb"] == 22
            assert restored["app_retention_count"] == 7
            assert restored["audit_rotation_size_mb"] == 33
            assert restored["audit_retention_count"] == 12
    finally:
        core_logging.configure_logging_from_snapshot(original_config)


# ---------------------------------------------------------------------------
# 8. Wave 5 R2A Final Regression Tests (Shutdown Drain, Fork Safety, Fallback)
# ---------------------------------------------------------------------------


def test_r2a_shutdown_drain_preserves_locked_audit_ahead_of_sentinel_and_prioritizes_non_audit_eviction(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """R2A #1: Locked audit records are never dropped or falsely counted, and non-audit records evict first."""
    import queue

    # Part A: enqueue_sentinel prioritizes evicting non-audit records ahead of audit records.
    audit_log_a = tmp_path / "r2a_priority_audit.json.log"
    audit_handler_a = logging_handlers.build_file_handler(
        log_file=str(audit_log_a),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=logging.Formatter("%(message)s"),
        audit=True,
    )
    mixed_queue: queue.Queue[object] = queue.Queue(maxsize=2)
    audit_rec_1 = logging.LogRecord("audit", logging.INFO, __file__, 0, "keep-audit-1", (), None)
    non_audit_rec = logging.LogRecord("app.noisy", logging.INFO, __file__, 0, "drop-non-audit", (), None)
    mixed_queue.put_nowait(audit_rec_1)
    mixed_queue.put_nowait(non_audit_rec)

    listener_a = logging_handlers.FlushableQueueListener(
        mixed_queue,
        audit_handler_a,
        respect_handler_level=True,
        sentinel_timeout=0.02,
    )
    try:
        listener_a.enqueue_sentinel()
        assert listener_a.evicted_non_audit_records == 1
        assert listener_a.evicted_audit_records == 0
        first_item = mixed_queue.get_nowait()
        second_item = mixed_queue.get_nowait()
        assert first_item is audit_rec_1
        assert second_item is getattr(listener_a, "_sentinel", None)
    finally:
        audit_handler_a.close()

    # Part B: Full queue with ONLY an audit record whose handler lock is held -> NEVER discarded!
    locked_audit_log = tmp_path / "r2a_locked_evict.json.log"
    locked_audit_handler = logging_handlers.build_file_handler(
        log_file=str(locked_audit_log),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=logging.Formatter("%(message)s"),
        audit=True,
    )
    holder_acquired = threading.Event()
    release_holder = threading.Event()

    def _hold_audit_lock() -> None:
        assert locked_audit_handler.lock is not None
        with locked_audit_handler.lock:
            holder_acquired.set()
            release_holder.wait(timeout=5.0)

    holder_thread = threading.Thread(target=_hold_audit_lock)
    holder_thread.start()
    try:
        assert holder_acquired.wait(timeout=2.0)
        one_slot_q: queue.Queue[object] = queue.Queue(maxsize=1)
        locked_rec = logging.LogRecord("audit", logging.INFO, __file__, 0, "never-drop-locked-audit", (), None)
        one_slot_q.put_nowait(locked_rec)
        listener_locked = logging_handlers.FlushableQueueListener(
            one_slot_q,
            locked_audit_handler,
            respect_handler_level=True,
            sentinel_timeout=0.02,
        )
        assert listener_locked._emit_sync_during_shutdown(locked_rec, lock_timeout=0.02) is False
        listener_locked.enqueue_sentinel()
        assert listener_locked.evicted_audit_records == 0
        # The undelivered audit record MUST still be preserved in the queue.
        assert one_slot_q.get_nowait() is locked_rec
    finally:
        release_holder.set()
        holder_thread.join(timeout=3.0)
        locked_audit_handler.close()

    # Part C: Stalled listener holding audit handler lock -> stop_and_wait times out ->
    # drain_queued_audit_records counts 0 drained, re-queues undelivered audit AHEAD of sentinel,
    # logs accurately, and once stall clears the listener thread drains it before stopping!
    entered_audit_stall = threading.Event()
    release_audit_stall = threading.Event()
    emitted_messages: list[str] = []

    class _StallOnceAuditHandler(logging.Handler):
        def __init__(self) -> None:
            super().__init__(logging.INFO)
            self.addFilter(logging_handlers.AuditFilter())
            self._stalled_once = False

        def emit(self, record: logging.LogRecord) -> None:
            if not self._stalled_once:
                self._stalled_once = True
                entered_audit_stall.set()
                release_audit_stall.wait(timeout=5.0)
            emitted_messages.append(record.getMessage())

    stall_audit_handler = _StallOnceAuditHandler()
    stall_q: queue.Queue[object] = queue.Queue(maxsize=4)
    stalled_listener = logging_handlers.FlushableQueueListener(
        stall_q,
        stall_audit_handler,
        respect_handler_level=True,
        sentinel_timeout=0.05,
        stop_timeout=0.05,
    )
    stalled_listener.start()
    try:
        stall_q.put_nowait(logging.LogRecord("audit", logging.INFO, __file__, 0, "first-stalled-audit", (), None))
        assert entered_audit_stall.wait(timeout=2.0)
        # Queue a second audit record while listener holds stall_audit_handler.lock.
        stall_q.put_nowait(
            logging.LogRecord("audit", logging.INFO, __file__, 0, "must-requeue-ahead-of-sentinel", (), None)
        )

        with caplog.at_level(logging.WARNING, logger="app.core"):
            stopped = stalled_listener.stop_and_wait(timeout=0.05)

        assert stopped is False
        assert stalled_listener.drained_audit_records == 0
        assert stalled_listener.requeued_audit_records == 1
        assert any(
            "left 1 undelivered audit record(s) queued" in rec.getMessage() for rec in caplog.records
        )

        # Unblock the stalled listener: it MUST emit the re-queued audit record before exiting on sentinel!
        release_audit_stall.set()
        assert stalled_listener.stop_and_wait(timeout=3.0) is True
        assert "first-stalled-audit" in emitted_messages
        assert "must-requeue-ahead-of-sentinel" in emitted_messages
    finally:
        release_audit_stall.set()
        stalled_listener.stop_and_wait(timeout=3.0)
        stall_audit_handler.close()


@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded.*fork:DeprecationWarning")
def test_r2a_at_fork_lock_order_and_real_fork_with_active_listener(tmp_path: Path) -> None:
    """R2A #2: _at_fork_before acquires locks in deterministic order and real os.fork() never deadlocks."""
    import os
    import signal
    import time

    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)

    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )

        # 1. Verify deduplicated lock acquisition and reverse release order.
        managed = logging_runtime._collect_fork_managed_file_handlers()
        assert len(managed) == 2
        assert [id(h) for h in managed] == sorted(id(h) for h in managed)

        logging_runtime._at_fork_before()
        try:
            assert len(logging_runtime._at_fork_held_handler_locks) == 2
            assert logging_runtime._active_config_lock.locked() is True
        finally:
            logging_runtime._at_fork_after_in_parent()
        assert logging_runtime._at_fork_held_handler_locks == []
        assert logging_runtime._active_config_lock.locked() is False

        # 2. Real os.fork() with active background listener and concurrent writer thread.
        if not hasattr(os, "fork"):
            pytest.skip("os.fork not available on this platform")

        stop_writer = threading.Event()
        writer_started = threading.Event()

        def _active_writer() -> None:
            audit_log = core_logging.get_audit_logger()
            app_log = core_logging.get_logger("fork_parent_writer")
            idx = 0
            while not stop_writer.is_set():
                audit_log.info(f"parent_fork_audit_{idx}", feature="audit")
                app_log.info(f"parent_fork_app_{idx}")
                if idx == 5:
                    writer_started.set()
                idx += 1
                time.sleep(0.001)

        writer = threading.Thread(target=_active_writer, daemon=True)
        writer.start()
        try:
            assert writer_started.wait(timeout=3.0)
            pid = os.fork()
            if pid == 0:
                # Child process: must NEVER deadlock closing inherited streams or logging fresh events.
                try:
                    assert logging_runtime._at_fork_held_handler_locks == []
                    assert logging_runtime.get_active_queue_listener() is None
                    child_marker = f"real_fork_child_{os.getpid()}"
                    core_logging.get_audit_logger().info(child_marker, feature="audit")
                    ok = logging_runtime.flush_logging_runtime(timeout=3.0)
                    logging_runtime.shutdown_logging_runtime()
                    os._exit(0 if ok else 2)
                except BaseException:
                    os._exit(3)

            # Parent process: wait for child with bounded timeout to catch any C-lock deadlock.
            deadline = time.monotonic() + 5.0
            child_status: int | None = None
            while time.monotonic() < deadline:
                waited_pid, status = os.waitpid(pid, os.WNOHANG)
                if waited_pid == pid:
                    child_status = status
                    break
                time.sleep(0.02)

            if child_status is None:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                pytest.fail("Forked child deadlocked during active-listener logging!")

            assert os.WIFEXITED(child_status) and os.WEXITSTATUS(child_status) == 0, (
                f"Forked child exited abnormally: status={child_status}"
            )
        finally:
            stop_writer.set()
            writer.join(timeout=3.0)

        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True
        audit_text = (tmp_path / "audit.json.log").read_text(encoding="utf-8")
        events = [json.loads(line)["event"] for line in audit_text.strip().splitlines() if line.strip()]
        assert f"real_fork_child_{pid}" in events
    finally:
        logging_runtime.shutdown_logging_runtime()
        core_logging.configure_logging_from_snapshot(original_config)


def test_r2a_audit_fallback_evaluates_filters_before_lock_and_bounds_non_audit_handlers(
    tmp_path: Path,
) -> None:
    """R2A #3: Stalled console/app fallback handlers never block audit fallback emission."""
    import queue
    import time

    audit_log = tmp_path / "r2a_fallback_audit.json.log"
    app_log = tmp_path / "r2a_fallback_app.json.log"
    formatter = logging.Formatter("%(name)s:%(message)s")
    app_handler = logging_handlers.build_file_handler(
        log_file=str(app_log),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=formatter,
        audit=False,
    )
    audit_handler = logging_handlers.build_file_handler(
        log_file=str(audit_log),
        size_bytes=1024 * 1024,
        backup_count=2,
        formatter=formatter,
        audit=True,
    )
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)

    locks_acquired = threading.Event()
    release_locks = threading.Event()

    def _stall_non_audit_locks() -> None:
        assert app_handler.lock is not None and console_handler.lock is not None
        with app_handler.lock, console_handler.lock:
            locks_acquired.set()
            release_locks.wait(timeout=5.0)

    stall_thread = threading.Thread(target=_stall_non_audit_locks)
    stall_thread.start()
    bounded_q: queue.Queue[object] = queue.Queue(maxsize=1)
    bounded_q.put_nowait(logging.LogRecord("app.filler", logging.INFO, __file__, 0, "filler", (), None))

    q_handler = logging_handlers.StructlogQueueHandler(
        bounded_q,
        fallback_handlers=(app_handler, audit_handler, console_handler),
        audit_enqueue_timeout=0.02,
        non_audit_fallback_lock_timeout=0.05,
    )
    try:
        assert locks_acquired.wait(timeout=2.0)
        start = time.monotonic()
        q_handler.emit(logging.LogRecord("audit", logging.INFO, __file__, 0, "unblocked-audit-fallback", (), None))
        elapsed = time.monotonic() - start

        # Completed promptly (~50ms bounded console lock wait) without freezing on app/console locks!
        assert elapsed < 1.0
        assert q_handler.audit_fallback_records == 1
        assert q_handler.dropped_records == 0
        assert "audit:unblocked-audit-fallback" in audit_log.read_text(encoding="utf-8")
    finally:
        release_locks.set()
        stall_thread.join(timeout=3.0)
        q_handler.close()
        app_handler.close()
        audit_handler.close()
        console_handler.close()

    # Also verify runtime configure_logging_runtime excludes console StreamHandlers from fallback_handlers.
    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)
    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )
        root_handlers = logging.getLogger().handlers
        assert len(root_handlers) == 1
        active_q = root_handlers[0]
        assert isinstance(active_q, logging_handlers.StructlogQueueHandler)
        assert active_q._fallback_handlers
        assert all(isinstance(h, logging.FileHandler) for h in active_q._fallback_handlers)
    finally:
        logging_runtime.shutdown_logging_runtime()
        core_logging.configure_logging_from_snapshot(original_config)


def test_route_console_logs_to_stderr_redirects_async_queue_listener_and_reconfig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """route_console_logs_to_stderr redirects active QueueListener console handlers and persists across reconfig."""
    import io

    from app.services._local_auth.operator_io import route_console_logs_to_stderr

    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)
    fake_stdout = io.StringIO()
    fake_stderr = io.StringIO()

    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr(sys, "stderr", fake_stderr)

    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )

        listener = logging_runtime.get_active_queue_listener()
        assert listener is not None
        console_handlers = [
            h
            for h in listener.handlers
            if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        ]
        assert len(console_handlers) == 1
        assert console_handlers[0].stream is fake_stdout

        route_console_logs_to_stderr()
        assert console_handlers[0].stream is fake_stderr

        logging.getLogger("alembic.runtime.plugins").info("setup plugin alembic.autogenerate.schemas")
        core_logging.get_logger("operator_cli").info("operator_diagnostic_event")
        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True

        assert fake_stdout.getvalue() == ""
        stderr_output = fake_stderr.getvalue()
        assert "setup plugin alembic.autogenerate.schemas" in stderr_output
        assert "operator_diagnostic_event" in stderr_output

        # Subsequent reconfiguration keeps writing console logs to stderr, never stdout.
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )
        logging.getLogger("alembic.runtime.plugins").info("post_reconfig_plugin_log")
        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True

        assert fake_stdout.getvalue() == ""
        assert "post_reconfig_plugin_log" in fake_stderr.getvalue()
    finally:
        logging_runtime.shutdown_logging_runtime()
        logging_runtime.reset_console_stream_override()
        monkeypatch.undo()
        core_logging.configure_logging_from_snapshot(original_config)


def test_redirect_console_logs_to_stderr_tracks_rebound_stderr_and_flushes_outside_runtime_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R2A #6: stderr redirect resolves sys.stderr dynamically across rebind/reconfig and flushes unlocked."""
    import io

    original_config = core_logging.get_active_logging_config()
    active_snapshot = dict(original_config)
    fake_stdout = io.StringIO()
    stderr_first = io.StringIO()
    stderr_second = io.StringIO()
    stderr_third = io.StringIO()

    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr(sys, "stderr", stderr_first)

    try:
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )

        listener = logging_runtime.get_active_queue_listener()
        assert listener is not None
        lock_free_during_flush: list[bool] = []
        real_flush = listener.flush

        def _spy_flush(timeout: float = 5.0) -> bool:
            acquired = [False]

            def _probe() -> None:
                got = logging_runtime._runtime_lock.acquire(blocking=False)
                if got:
                    acquired[0] = True
                    logging_runtime._runtime_lock.release()

            probe_thread = threading.Thread(target=_probe)
            probe_thread.start()
            probe_thread.join(timeout=2.0)
            lock_free_during_flush.append(acquired[0])
            return real_flush(timeout=timeout)

        monkeypatch.setattr(listener, "flush", _spy_flush)

        logging_runtime.redirect_console_logs_to_stderr(timeout=5.0)
        assert lock_free_during_flush == [True]

        # Rebind sys.stderr and reconfigure: new console handler must resolve stderr_second, NOT pinned stderr_first.
        monkeypatch.setattr(sys, "stderr", stderr_second)
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )
        logging.getLogger("operator.reconfig").info("dynamic_stderr_after_reconfig")
        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True
        assert "dynamic_stderr_after_reconfig" in stderr_second.getvalue()
        assert "dynamic_stderr_after_reconfig" not in stderr_first.getvalue()
        assert fake_stdout.getvalue() == ""

        # Rebind sys.stderr again and re-invoke redirect_console_logs_to_stderr without reconfiguring.
        monkeypatch.setattr(sys, "stderr", stderr_third)
        logging_runtime.redirect_console_logs_to_stderr(timeout=5.0)
        logging.getLogger("operator.rebind").info("dynamic_stderr_after_rebind")
        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True
        assert "dynamic_stderr_after_rebind" in stderr_third.getvalue()
        assert "dynamic_stderr_after_rebind" not in stderr_second.getvalue()
        assert fake_stdout.getvalue() == ""

        # Clearing override restores dynamic sys.stdout on the next reconfiguration.
        logging_runtime.reset_console_stream_override()
        logging_runtime.configure_logging_runtime(
            context_processor=core_logging.add_context_vars,
            active_config=active_snapshot,
            log_directory=tmp_path,
            default_app_size_mb=10,
            default_app_count=10,
            default_audit_size_mb=50,
            default_audit_count=30,
            log_level="INFO",
            json_console=True,
            async_queue=True,
        )
        logging.getLogger("operator.reset").info("restored_stdout_after_reset")
        assert logging_runtime.flush_logging_runtime(timeout=5.0) is True
        assert "restored_stdout_after_reset" in fake_stdout.getvalue()
        assert "restored_stdout_after_reset" not in stderr_third.getvalue()
    finally:
        logging_runtime.shutdown_logging_runtime()
        logging_runtime.reset_console_stream_override()
        monkeypatch.undo()
        core_logging.configure_logging_from_snapshot(original_config)


@pytest.mark.asyncio
async def test_r1a_rate_limit_fail_closed_prefixes_and_mcp_subpath_security_headers() -> None:
    """R1A #4.1/#4.2: default fail-closed prefixes cover /api/oauth & /mcp; security headers cover /mcp/*."""
    from starlette.datastructures import Headers

    from app.core.config import Settings
    from app.middleware.security_headers import SecurityHeadersMiddleware

    settings = Settings(_env_file=None)
    prefixes = settings.redis.rate_limit_fail_closed_prefixes
    assert "/api/oauth" in prefixes
    assert "/mcp" in prefixes

    async def _ok_app(scope, receive, send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = SecurityHeadersMiddleware(_ok_app, enable_hsts=False)

    async def _headers_for_path(path: str) -> Headers:
        captured: list[dict[str, object]] = []

        async def _send(message) -> None:
            captured.append(message)

        async def _receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        await middleware({"type": "http", "path": path, "headers": []}, _receive, _send)
        return Headers(scope=captured[0])

    for sensitive_path in ("/mcp", "/mcp/", "/mcp/tools/list"):
        hdrs = await _headers_for_path(sensitive_path)
        assert hdrs.get("cache-control") == "no-store", sensitive_path
        assert hdrs.get("referrer-policy") == "no-referrer", sensitive_path

    for non_sensitive_path in ("/mcp-other", "/api/v1/health"):
        hdrs = await _headers_for_path(non_sensitive_path)
        assert hdrs.get("cache-control") is None, non_sensitive_path
        assert hdrs.get("referrer-policy") == "strict-origin-when-cross-origin", non_sensitive_path
