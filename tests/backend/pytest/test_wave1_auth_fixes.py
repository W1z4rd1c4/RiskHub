"""Regression tests for Wave 1 Track A (Auth, Sessions, SSO, Native Auth & Directory Transport)."""

from __future__ import annotations

import asyncio
import json
import os
import smtplib
import socket
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import jwt
import pyotp
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.exceptions import AuthorizationError, ServiceFailure
from app.core.identity_policy import can_authenticate_user, projected_account_active
from app.core.local_session import LocalSessionContext
from app.core.outbound_guard import OutboundRequestError
from app.core.permissions import get_effective_permissions, has_permission
from app.core.security import create_access_token, get_password_hash
from app.core.tokens import (
    clear_refresh_cookie,
    clear_sso_challenge_cookie,
    create_refresh_token,
    new_token_jti,
)
from app.models import (
    ActivityLog,
    Department,
    InstallationIdentity,
    LocalAuthDelivery,
    LocalAuthGrant,
    RefreshToken,
    Role,
    User,
)
from app.models.activity_log import ActivityAction
from app.models.user import AccessScope
from app.schemas.directory import DirectoryUserRead
from app.services._auth_session import refresh as refresh_service
from app.services._auth_session.sso_challenges import _sanitize_return_to
from app.services._graph_directory.auth import (
    GraphAccessTokenProvider,
    _build_msal_http_client,
    reset_graph_token_cache_for_tests,
)
from app.services._graph_directory.errors import GraphDirectoryProviderError, GraphTransientError
from app.services._graph_directory.service import GraphDirectoryService
from app.services._graph_directory.transport import GraphApiTransport
from app.services._identity_access_lifecycle.policy import prepare_manual_activity_update
from app.services._local_auth import common as local_common
from app.services._local_auth import credentials as local_credentials
from app.services._local_auth import delivery as local_delivery
from app.services._local_auth import enrollment as local_enrollment
from app.services._local_auth import recovery as local_recovery
from app.services._local_auth.common import (
    clear_keyring_cache,
    load_cached_keyring,
)
from app.services._local_auth.delivery import (
    _get_smtp_ssl_context,
    clear_smtp_ssl_context_cache,
    deliver_mail,
)
from app.services.ad_deprovision_service import ADDeprovisionService
from app.services.directory_provider_service import (
    DirectoryProviderError,
    DirectoryProviderUnavailableError,
    DirectoryUserNotFoundError,
    _ADEmulatorDirectoryService,
)
from app.services.identity_installation import (
    IdentityBindingError,
    validate_installation_binding,
)
from app.services.outbox.errors import FatalOutboxError, RetryableOutboxError
from app.services.sso_challenge_store import (
    RedisSsoChallengeStore,
    SsoChallenge,
    SsoChallengeStoreUnavailableError,
)
from app.services.sso_token_service import (
    EntraTokenVerifier,
    SsoProviderUnavailableError,
    VerifiedIdentity,
)
from tests.backend.pytest._credential_fixtures import TEST_SIGNING_KEY
from tests.backend.pytest.test_local_identity import (
    PASSWORD,
    create_invitation,
    csrf,
    latest_mail,
    login_password_only,
)

TEST_ORIGIN = "http://test"


def _sso_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "debug": True,
        "secret_key": TEST_SIGNING_KEY,
        "mock_auth_enabled": False,
        "auth_mode": "microsoft_sso",
        "entra_tenant_id": "00000000-0000-0000-0000-000000000000",
        "entra_client_id": "11111111-1111-1111-1111-111111111111",
        "entra_jit_provisioning_enabled": True,
        "auth_sso_allow_email_link": True,
        "cors_origins": [TEST_ORIGIN],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _directory_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "debug": True,
        "secret_key": TEST_SIGNING_KEY,
        "mock_auth_enabled": True,
        "auth_mode": "microsoft_sso",
        "directory_provider": "ad_emulator",
        "ad_emulator_base_url": "http://ad-emulator.local",
        "entra_tenant_id": "00000000-0000-0000-0000-000000000000",
        "entra_client_id": "11111111-1111-1111-1111-111111111111",
        "entra_client_secret": "test-secret-value",
        "cors_origins": [TEST_ORIGIN],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


# ---------------------------------------------------------------------------
# C-A1-02: Invitation authorization before DB reads, target rate limits, locks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_02_invitation_endpoints_authorize_before_lookup_limiter_and_lock(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = utc_now()
    await db_session.commit()

    lock_spy = AsyncMock(side_effect=AssertionError("lock_identity_transition must not run for unauthorized actor"))
    monkeypatch.setattr(local_enrollment, "lock_identity_transition", lock_spy)

    async with client_factory(
        current_user=test_user_employee,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as employee_client:
        await csrf(employee_client)
        # Flood invite attempts for a target email as a non-admin: must fail 403 without burning invite-target quota.
        for _ in range(5):
            resp = await employee_client.post(
                "/api/v1/users/invitations",
                json={"email": "victim-quota@example.com", "name": "Victim"},
            )
            assert resp.status_code == 403, resp.text

        # Non-existent user_id must return 403 (not 404 oracle) on resend and cancel.
        for action in ("resend", "cancel"):
            resp = await employee_client.post(
                f"/api/v1/users/999999/invitations/{action}",
                json={"reason": "probe"},
            )
            assert resp.status_code == 403, (action, resp.text)

    assert lock_spy.await_count == 0

    # Unenrolled admin must also be rejected with 403 before lock/limiter.
    test_user.local_enrollment_state = "invited"
    await db_session.commit()
    async with client_factory(
        current_user=test_user,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as unready_admin:
        await csrf(unready_admin)
        resp = await unready_admin.post(
            "/api/v1/users/999999/invitations/resend",
            json={"reason": "probe"},
        )
        assert resp.status_code == 403, resp.text
    assert lock_spy.await_count == 0

    # Restore admin + real lock and verify victim-quota@example.com still has full quota.
    monkeypatch.undo()
    test_user.local_enrollment_state = "enrolled"
    await db_session.commit()
    async with client_factory(
        current_user=test_user,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as admin_client:
        await csrf(admin_client)
        ok = await admin_client.post(
            "/api/v1/users/invitations",
            json={
                "email": "victim-quota@example.com",
                "name": "Victim",
                "role_id": test_user_employee.role_id,
            },
        )
        assert ok.status_code == 202, ok.text


# ---------------------------------------------------------------------------
# C-A1-03: Concurrent refresh rotation race loser preserves cookies + audits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_03_concurrent_rotation_race_loser_preserves_cookies_and_emits_audit(
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.v1.endpoints.auth import refresh as refresh_endpoint

    settings = _sso_settings()
    now = utc_now()
    jti = new_token_jti()
    raw_refresh, expires_at = create_refresh_token(
        user_id=test_user.id,
        token_version=test_user.token_version,
        jti=jti,
        settings=settings,
        expires_at=now + timedelta(hours=1),
    )
    row = RefreshToken(
        user_id=test_user.id,
        jti=jti,
        token_version=test_user.token_version,
        issued_at=now,
        last_used_at=now,
        expires_at=expires_at,
        created_ip="127.0.0.1",
        user_agent="pytest",
    )
    db_session.add(row)
    await db_session.commit()

    # Simulate winning concurrent request rotating the row right before the loser's UPDATE runs.
    original_lock = refresh_endpoint.lock_refresh_rotation_user

    async def winning_race_lock(*, db: AsyncSession, user_id: int, expected_token_version: int, settings: Settings):
        locked = await original_lock(
            db=db,
            user_id=user_id,
            expected_token_version=expected_token_version,
            settings=settings,
        )
        target = await db.get(RefreshToken, row.id)
        assert target is not None
        target.revoked_at = utc_now()
        target.revoked_reason = "rotated"
        target.replaced_by_jti = new_token_jti()
        await db.flush()
        return locked

    audit_events: list[dict[str, object]] = []

    def capture_audit(event: str, **kwargs: object) -> None:
        audit_events.append({"event": event, **kwargs})

    monkeypatch.setattr(refresh_endpoint, "lock_refresh_rotation_user", winning_race_lock)
    monkeypatch.setattr(refresh_endpoint.audit_logger, "warning", capture_audit)

    async with client_factory(settings=settings, headers={"Origin": TEST_ORIGIN}) as client:
        csrf_res = await client.get("/api/v1/auth/csrf")
        csrf_token = csrf_res.headers["X-CSRF-Token"]
        client.cookies.set("riskhub_refresh_token", raw_refresh)
        client.cookies.set("riskhub_refresh_hint", "1")
        loser = await client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf_token},
        )
        assert loser.status_code == 401
        assert loser.json() == {"detail": "Refresh session not found"}
        assert loser.headers.get_list("set-cookie") == []

    assert any(
        ev.get("event") == "failed_refresh"
        and ev.get("changes") == {"failure_code": "concurrent_rotation"}
        for ev in audit_events
    )


# ---------------------------------------------------------------------------
# C-A1-04: Directory oid validation and URL-encoding
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_oid",
    [".", "..", "../admin", "oid?admin=1", "oid#frag", "oid%2f..", "oid\r\nX-Inject: 1", "oid\\evil"],
)
async def test_c_a1_04_directory_oid_validation_rejects_injection(
    client_factory,
    test_user_platform_admin: User,
    bad_oid: str,
) -> None:
    settings = _directory_settings()
    graph_service = GraphDirectoryService(settings)
    with pytest.raises(GraphDirectoryProviderError, match="Invalid directory object id"):
        await graph_service.get_user(bad_oid)

    emulator_service = _ADEmulatorDirectoryService(settings)
    with pytest.raises(DirectoryProviderError, match="Invalid directory object id"):
        await emulator_service.get_user(bad_oid)

    transport = GraphApiTransport(
        settings, token_provider=SimpleNamespace(get_access_token=AsyncMock(return_value="t"))
    )
    with pytest.raises(GraphDirectoryProviderError, match="Invalid Graph API path"):
        await transport.get(f"/users/{bad_oid}")

    # Endpoint rejects percent-encoded query/fragment/dot-segments with 400 (never reaches provider).
    if "/" not in bad_oid and "\r" not in bad_oid and "\n" not in bad_oid and "\\" not in bad_oid:
        async with client_factory(user=test_user_platform_admin, settings=settings) as client:
            from urllib.parse import quote

            res = await client.get(f"/api/v1/directory/users/{quote(bad_oid, safe='')}")
            assert res.status_code in {400, 404}, (bad_oid, res.status_code, res.text)
            if bad_oid not in {".", ".."}:
                assert res.status_code == 400


# ---------------------------------------------------------------------------
# C-A1-05: Inactive role blocks auth, permissions, reactivation & AD sync
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_05_inactive_role_blocks_auth_permissions_reactivation_and_ad_sync(
    client_factory,
    db_session: AsyncSession,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _directory_settings(mock_auth_enabled=False)
    role = await db_session.get(Role, test_user_employee.role_id)
    assert role is not None
    assert get_effective_permissions(test_user_employee)

    access_token = create_access_token(
        data={
            "sub": test_user_employee.email,
            "user_id": test_user_employee.id,
            "token_version": test_user_employee.token_version,
        },
        settings=settings,
    )

    role.is_active = False
    await db_session.commit()
    await db_session.refresh(test_user_employee, attribute_names=["role"])

    assert not can_authenticate_user(test_user_employee, settings=settings)
    assert get_effective_permissions(test_user_employee) == []
    assert not has_permission(test_user_employee, "risks", "read")

    with pytest.raises(AuthorizationError) as exc_info:
        prepare_manual_activity_update(
            user=test_user_employee,
            update_data={"is_active": True},
            settings=settings,
        )
    assert exc_info.value.code == "ROLE_INACTIVE"

    async with client_factory(settings=settings) as client:
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me.status_code == 401

    # AD sync must NOT re-activate a previously deprovisioned user whose role is inactive.
    test_user_employee.external_id = "oid-inactive-role-sync"
    test_user_employee.is_active = False
    test_user_employee.directory_sync_status = "directory_disabled"
    test_user_employee.deprovision_reason = ADDeprovisionService.DEPROVISION_REASON_DIRECTORY_DISABLED
    await db_session.commit()

    async def stub_get_user(self, external_id: str) -> DirectoryUserRead:
        return DirectoryUserRead(
            external_id=external_id,
            display_name="Employee",
            email=test_user_employee.email,
            user_principal_name=test_user_employee.email,
            account_enabled=True,
            source="ad_emulator",
        )

    monkeypatch.setattr("app.services.directory_provider_service.DirectoryProviderService.get_user", stub_get_user)
    result = await ADDeprovisionService.check_user_by_id(
        db_session,
        user_id=test_user_employee.id,
        settings=settings,
        trigger="pytest",
    )
    assert result["status"] == "inactive"
    await db_session.refresh(test_user_employee)
    assert test_user_employee.is_active is False


# ---------------------------------------------------------------------------
# C-A1-06: SSO exchange requires Origin & challenge cookie BEFORE verification
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_06_sso_exchange_requires_origin_and_challenge_before_token_verification(
    client_factory,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _sso_settings()
    verifier_spy = AsyncMock(side_effect=AssertionError("Token verifier must not run without valid challenge"))
    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", verifier_spy)

    async with client_factory(settings=settings) as client:
        # 1. Missing Origin -> 403 origin_not_allowed
        no_origin = await client.post("/api/v1/auth/sso/exchange", json={"id_token": "x", "state": "s"})
        assert no_origin.status_code == 403
        assert no_origin.json()["code"] == "origin_not_allowed"

        # 2. Disallowed Origin -> 403 origin_not_allowed
        bad_origin = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "x", "state": "s"},
            headers={"Origin": "https://evil.example"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["code"] == "origin_not_allowed"

        # 3. Allowed Origin but missing challenge cookie -> 401 SSO_CHALLENGE_MISSING, NO verifier, NO DB write
        no_cookie = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "x", "state": "s"},
            headers={"Origin": TEST_ORIGIN},
        )
        assert no_cookie.status_code == 401
        assert no_cookie.json()["code"] == "SSO_CHALLENGE_MISSING"

        # 4. Forged challenge cookie -> 401 SSO_CHALLENGE_EXPIRED, NO verifier
        client.cookies.set("riskhub_sso_challenge", "forged-cookie-value")
        forged = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "x", "state": "s"},
            headers={"Origin": TEST_ORIGIN},
        )
        assert forged.status_code == 401
        assert forged.json()["code"] == "SSO_CHALLENGE_EXPIRED"

        # 5. Real challenge but wrong state -> 401 SSO_STATE_MISMATCH, NO verifier
        client.cookies.clear()
        start = await client.post("/api/v1/auth/sso/start", json={"return_to": "/"}, headers={"Origin": TEST_ORIGIN})
        assert start.status_code == 200
        wrong_state = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "x", "state": "wrong-state"},
            headers={"Origin": TEST_ORIGIN},
        )
        assert wrong_state.status_code == 401
        assert wrong_state.json()["code"] == "SSO_STATE_MISMATCH"

    assert verifier_spy.await_count == 0
    logs = (await db_session.execute(select(ActivityLog))).scalars().all()
    assert logs == []


# ---------------------------------------------------------------------------
# C-A1-07: SSO exchange failures never commit JIT, link, or profile mutations
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_07_sso_exchange_failure_never_commits_jit_link_or_profile_mutations(
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _sso_settings(entra_jit_provisioning_enabled=True, auth_sso_allow_email_link=True)
    async with client_factory(settings=settings) as client:
        # Case A: 401 SSO_TOKEN_EXPIRED must NOT persist a JIT-created user.
        start_a = await client.post("/api/v1/auth/sso/start", json={"return_to": "/"}, headers={"Origin": TEST_ORIGIN})
        payload_a = start_a.json()

        async def stub_expiring(*, id_token: str, settings: Settings) -> VerifiedIdentity:
            return VerifiedIdentity(
                external_id="oid-jit-expiring",
                tenant_id=settings.entra_tenant_id or "",
                email="jit.expiring@example.com",
                name="Expiring JIT",
                nonce=payload_a["nonce"],
                expires_at=utc_now() + timedelta(seconds=30),
            )

        monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_expiring)
        res_a = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "fake", "state": payload_a["state"]},
            headers={"Origin": TEST_ORIGIN},
        )
        assert res_a.status_code == 401
        assert res_a.json()["code"] == "SSO_TOKEN_EXPIRED"
        jit_user = (
            await db_session.execute(select(User).where(User.email == "jit.expiring@example.com"))
        ).scalar_one_or_none()
        assert jit_user is None

        # Case B: 409 SSO_IDENTITY_COLLISION in sync_sso_user_profile must NOT persist name change.
        await db_session.refresh(test_user)
        await db_session.refresh(test_user_employee)
        test_user.external_id = "oid-collision-rollback"
        original_name = test_user.name
        employee_email = test_user_employee.email
        await db_session.commit()

        start_b = await client.post("/api/v1/auth/sso/start", json={"return_to": "/"}, headers={"Origin": TEST_ORIGIN})
        payload_b = start_b.json()

        async def stub_collision(*, id_token: str, settings: Settings) -> VerifiedIdentity:
            return VerifiedIdentity(
                external_id="oid-collision-rollback",
                tenant_id=settings.entra_tenant_id or "",
                email=employee_email,  # collides with another user!
                name="Mutated Name That Must Roll Back",
                nonce=payload_b["nonce"],
                expires_at=utc_now() + timedelta(minutes=10),
            )

        monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_collision)
        res_b = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "fake", "state": payload_b["state"]},
            headers={"Origin": TEST_ORIGIN},
        )
        assert res_b.status_code == 409
        assert res_b.json()["code"] == "SSO_IDENTITY_COLLISION"
        await db_session.refresh(test_user)
        assert test_user.name == original_name

        # Case C: 403 USER_INACTIVE on unlinked inactive user must NOT persist external_id link.
        await db_session.refresh(test_user_employee)
        test_user_employee.external_id = None
        test_user_employee.is_active = False
        await db_session.commit()

        start_c = await client.post("/api/v1/auth/sso/start", json={"return_to": "/"}, headers={"Origin": TEST_ORIGIN})
        payload_c = start_c.json()

        async def stub_inactive(*, id_token: str, settings: Settings) -> VerifiedIdentity:
            return VerifiedIdentity(
                external_id="oid-must-not-link-inactive",
                tenant_id=settings.entra_tenant_id or "",
                email=employee_email,
                name="Should Not Persist",
                nonce=payload_c["nonce"],
                expires_at=utc_now() + timedelta(minutes=10),
            )

        monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_inactive)
        res_c = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "fake", "state": payload_c["state"]},
            headers={"Origin": TEST_ORIGIN},
        )
        assert res_c.status_code == 403
        assert res_c.json()["code"] == "USER_INACTIVE"
        await db_session.refresh(test_user_employee)
        assert test_user_employee.external_id is None


# ---------------------------------------------------------------------------
# C-A1-08: identity_status normalizes internal statuses & redeemed grants
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("internal_status", "expected_public"),
    [
        ("bootstrap_pending", "pending"),
        ("bootstrap_delivered", "sent"),
        ("completed", "sent"),
        ("aborted", "cancelled"),
        ("superseded", "cancelled"),
    ],
)
async def test_c_a1_08_identity_status_normalizes_internal_delivery_statuses(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    internal_status: str,
    expected_public: str,
) -> None:
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None

    delivery = LocalAuthDelivery(
        id=uuid4().hex,
        user_id=test_user_employee.id,
        installation_id=binding.installation_id,
        grant_id=None,
        key_id="v1",
        ciphertext=None,
        status=internal_status,
        created_at=utc_now(),
        expires_at=utc_now() + timedelta(hours=1),
        sent_at=utc_now() if internal_status in {"bootstrap_delivered", "completed"} else None,
    )
    db_session.add(delivery)
    await db_session.commit()

    async with client_factory(
        current_user=test_user,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as client:
        resp = await client.get(f"/api/v1/users/{test_user_employee.id}/local-auth/status")
        assert resp.status_code == 200, resp.text
        assert resp.json()["delivery_status"] == expected_public


@pytest.mark.asyncio
async def test_c_a1_08_identity_status_does_not_mark_redeemed_grant_cancelled(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
) -> None:
    user_id = await create_invitation(
        client_factory, native_context, db_session, test_user, test_user_employee.role_id
    )
    delivery, _ = await latest_mail(db_session, native_context, user_id=user_id, kind="invitation")
    grant = await db_session.get(LocalAuthGrant, delivery.grant_id)
    target = await db_session.get(User, user_id)
    assert grant is not None and target is not None

    # Simulate completed redemption that bumped user.token_version.
    delivery.status = "sent"
    delivery.sent_at = utc_now()
    grant.consumed_at = utc_now()
    target.token_version = grant.token_version + 1
    await db_session.commit()

    async with client_factory(
        current_user=test_user,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as client:
        resp = await client.get(f"/api/v1/users/{user_id}/local-auth/status")
        assert resp.status_code == 200, resp.text
        assert resp.json()["delivery_status"] == "sent"


# ---------------------------------------------------------------------------
# C-A1-09: DirectoryUserNotFoundError honors active break-glass override
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_09_ad_deprovision_missing_honors_active_break_glass(
    db_session: AsyncSession,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_user_employee.external_id = "oid-missing-break-glass"
    test_user_employee.is_active = True
    test_user_employee.break_glass_reason = "INC-missing-override"
    test_user_employee.break_glass_expires_at = utc_now() + timedelta(hours=2)
    await db_session.commit()

    async def stub_missing(self, external_id: str) -> DirectoryUserRead:
        raise DirectoryUserNotFoundError("not found")

    monkeypatch.setattr("app.services.directory_provider_service.DirectoryProviderService.get_user", stub_missing)
    result = await ADDeprovisionService.check_user_by_id(
        db_session,
        user_id=test_user_employee.id,
        settings=_directory_settings(),
        trigger="pytest",
    )
    assert result["status"] == "active"
    assert result["reason"] == "break_glass_override"
    assert result["revoked_sessions"] == 0
    await db_session.refresh(test_user_employee)
    assert test_user_employee.is_active is True
    assert test_user_employee.directory_sync_status == "missing"
    assert test_user_employee.deprovision_reason == ADDeprovisionService.DEPROVISION_REASON_MISSING


# ---------------------------------------------------------------------------
# C-A1-11: Microsecond vs integer-second session_exp mismatch never 500s
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_11_refresh_in_60_61s_window_never_500s_or_emits_phantom_refresh(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    ctx = LocalSessionContext.completed(factor_generation=None, installation_id=str(uuid4()))
    assert ctx.authenticated_at.microsecond == 0
    assert ctx.expires_at.microsecond == 0

    native_context.local_mfa_policy = "optional"
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    test_user.hashed_password = get_password_hash(PASSWORD)
    await db_session.commit()

    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None

    # Construct a legacy row where RefreshToken.expires_at has .900000us (60.4s remaining)
    # while integer-second session_exp in the JWT has 59.5s remaining.
    base_now = utc_now().replace(microsecond=500_000)
    truncated_exp = base_now.replace(microsecond=0) + timedelta(seconds=60)
    micro_expires_at = truncated_exp.replace(microsecond=900_000)
    legacy_ctx = LocalSessionContext(
        authenticated_at=truncated_exp - timedelta(hours=8),
        expires_at=micro_expires_at,
        factor_generation=None,
        installation_id=binding.installation_id,
    )
    jti = new_token_jti()
    raw_refresh, _ = create_refresh_token(
        user_id=test_user.id,
        token_version=test_user.token_version,
        jti=jti,
        settings=native_context,
        expires_at=micro_expires_at,
        local_context=legacy_ctx,
    )
    db_session.add(
        RefreshToken(
            user_id=test_user.id,
            jti=jti,
            token_version=test_user.token_version,
            issued_at=legacy_ctx.authenticated_at,
            last_used_at=base_now,
            expires_at=micro_expires_at,
            created_ip="127.0.0.1",
            user_agent="pytest",
            auth_method=legacy_ctx.auth_method,
            authenticated_at=legacy_ctx.authenticated_at,
            factor_generation=None,
            installation_id=binding.installation_id,
        )
    )
    await db_session.commit()

    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as client:
        csrf_res = await client.get("/api/v1/auth/csrf")
        csrf_token = csrf_res.headers["X-CSRF-Token"]
        client.cookies.set("riskhub_refresh_token", raw_refresh)
        res = await client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf_token},
        )
        assert res.status_code == 401, res.text
        assert res.json() == {"detail": "Refresh token expired"}

    refresh_logs = (
        await db_session.execute(
            select(ActivityLog).where(ActivityLog.action == ActivityAction.REFRESH.value)
        )
    ).scalars().all()
    assert refresh_logs == []


# ---------------------------------------------------------------------------
# C-A1-12: Cookie clear attributes and POST /local/mfa/confirm clears cookie
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_12_cookie_clear_attributes_and_mfa_confirm_clears_refresh_cookie(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    from starlette.responses import Response

    prod_settings = Settings(
        _env_file=None,
        debug=False,
        secret_key=TEST_SIGNING_KEY,
        refresh_cookie_samesite="strict",
    )
    resp = Response()
    clear_refresh_cookie(resp, prod_settings)
    clear_sso_challenge_cookie(resp, prod_settings)
    set_cookies = resp.headers.getlist("set-cookie")
    assert len(set_cookies) == 4
    by_name = {header.split("=", 1)[0]: header for header in set_cookies}
    assert "Secure" in by_name["riskhub_refresh_token"]
    assert "HttpOnly" in by_name["riskhub_refresh_token"]
    assert "SameSite=strict" in by_name["riskhub_refresh_token"]
    assert "Path=/api/v1/auth" in by_name["riskhub_refresh_token"]

    assert "Secure" in by_name["riskhub_refresh_hint"]
    assert "HttpOnly" not in by_name["riskhub_refresh_hint"]
    assert "SameSite=strict" in by_name["riskhub_refresh_hint"]
    assert "Path=/" in by_name["riskhub_refresh_hint"]

    assert "Secure" in by_name["riskhub_sso_challenge"]
    assert "HttpOnly" in by_name["riskhub_sso_challenge"]
    assert "SameSite=strict" in by_name["riskhub_sso_challenge"]
    assert "Path=/api/v1/auth" in by_name["riskhub_sso_challenge"]

    # Optional MFA enrollment via POST /local/mfa/confirm must clear existing refresh cookies.
    native_context.local_mfa_policy = "optional"
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    test_user.hashed_password = get_password_hash(PASSWORD)
    await db_session.commit()

    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as client:
        await login_password_only(client, test_user.email)
        assert client.cookies.get("riskhub_refresh_token") is not None
        proof = await client.post(
            "/api/v1/auth/local/recent-auth",
            json={"password": PASSWORD, "target_user_id": test_user.id, "operation": "factor_enroll"},
        )
        assert proof.status_code == 200, proof.text
        enroll_resp = await client.post(
            "/api/v1/auth/local/mfa/enroll",
            json={"recent_auth_proof": proof.json()["proof"]},
        )
        assert enroll_resp.status_code == 202, enroll_resp.text
        setup = await client.post(
            "/api/v1/auth/local/mfa/setup",
            json={"challenge": enroll_resp.json()["challenge"]},
        )
        assert setup.status_code == 200, setup.text
        code = pyotp.parse_uri(setup.json()["provisioning_uri"]).now()
        confirm = await client.post(
            "/api/v1/auth/local/mfa/confirm",
            json={"challenge": setup.json()["challenge"], "code": code},
        )
        assert confirm.status_code == 200, confirm.text
        cookie_headers = confirm.headers.get_list("set-cookie")
        assert any(h.startswith("riskhub_refresh_token=") and "Max-Age=0" in h for h in cookie_headers)
        assert any(h.startswith("riskhub_refresh_hint=") and "Max-Age=0" in h for h in cookie_headers)


# ---------------------------------------------------------------------------
# C-A1-13: Separate self-service vs admin reset buckets, audit & lockout clear
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_13_reset_bucket_isolation_audit_and_lockout_clearing(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    native_context.local_mfa_policy = "optional"
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    test_user.hashed_password = get_password_hash(PASSWORD)
    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = utc_now()
    test_user_employee.hashed_password = get_password_hash(PASSWORD)
    await db_session.commit()

    rate_limit_audits: list[dict[str, object]] = []

    def capture_audit(event: str, **kwargs: object) -> None:
        rate_limit_audits.append({"event": event, **kwargs})

    monkeypatch.setattr(local_credentials.audit_logger, "warning", capture_audit)

    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as anon:
        await csrf(anon)
        # 4 public self-service resets exhaust reset-target (max 3), 4th returns 202 and emits security audit.
        for _ in range(4):
            res = await anon.post(
                "/api/v1/auth/local/password/reset/request",
                json={"email": test_user_employee.email},
            )
            assert res.status_code == 202

    assert any(ev.get("event") == "local_password_reset_rate_limited" for ev in rate_limit_audits)

    # Admin reset uses separate admin-reset-target bucket and still creates a fresh grant!
    before_deliveries = len(
        (
            await db_session.execute(
                select(LocalAuthDelivery).where(LocalAuthDelivery.user_id == test_user_employee.id)
            )
        )
        .scalars()
        .all()
    )
    async with client_factory(
        current_user=test_user,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as admin_client:
        await csrf(admin_client)
        admin_res = await admin_client.post(
            f"/api/v1/users/{test_user_employee.id}/password-reset",
            json={"reason": "Admin recovery despite public flood"},
        )
        assert admin_res.status_code == 202, admin_res.text

    after_deliveries = (
        await db_session.execute(
            select(LocalAuthDelivery).where(LocalAuthDelivery.user_id == test_user_employee.id)
        )
    ).scalars().all()
    assert len(after_deliveries) == before_deliveries + 1

    admin_email = test_user.email
    employee_id = test_user_employee.id
    employee_email = test_user_employee.email

    # Lock out test_user_employee via 5 failed password attempts, then complete reset -> lockout must clear.
    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as client:
        await csrf(client)
        for _ in range(5):
            bad = await client.post(
                "/api/v1/auth/login",
                json={"email": employee_email, "password": "wrong password 123456!"},
            )
            assert bad.status_code == 401
        locked = await client.post(
            "/api/v1/auth/login",
            json={"email": employee_email, "password": PASSWORD},
        )
        assert locked.status_code == 401

        _, mail = await latest_mail(db_session, native_context, user_id=employee_id, kind="reset")
        new_pw = "Freshly reset unique passphrase 77!"
        done = await client.post(
            "/api/v1/auth/local/password/reset/complete",
            json={"grant": mail["credential"], "password": new_pw},
        )
        assert done.status_code == 200, done.text

        # Immediately log in with the new password: lockout keys must have been cleared!
        await csrf(client)
        ok_login = await client.post(
            "/api/v1/auth/login",
            json={"email": employee_email, "password": new_pw},
        )
        assert ok_login.status_code == 200, ok_login.text

    # End-to-end complete_recovery lockout-clear regression test (C-A1-13):
    # Lock out test_user_employee via 5 failed password attempts, complete assisted
    # credential_and_factor_recovery through HTTP endpoints, then verify lockout is cleared.
    from app.main import app as fastapi_app

    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None
    limiter = local_common.NativeRateLimiter(fastapi_app.state.redis, binding.installation_id)

    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as admin_client:
        await login_password_only(admin_client, admin_email, PASSWORD)
        status_resp = await admin_client.get(f"/api/v1/users/{employee_id}/local-auth/status")
        assert status_resp.status_code == 200, status_resp.text
        authority_version = status_resp.json()["authority_version"]
        proof_resp = await admin_client.post(
            "/api/v1/auth/local/recent-auth",
            json={
                "password": PASSWORD,
                "target_user_id": employee_id,
                "operation": "assisted_recovery",
                "expected_token_version": authority_version,
                "intended_recovery_operation": "credential_and_factor_recovery",
            },
        )
        assert proof_resp.status_code == 200, proof_resp.text
        proof = proof_resp.json()["proof"]
        initiated = await admin_client.post(
            f"/api/v1/users/{employee_id}/recovery",
            json={
                "recent_auth_proof": proof,
                "expected_token_version": authority_version,
                "operation": "credential_and_factor_recovery",
                "incident_reference": "INC-lockout-clear-1",
                "verification_method": "in-person",
                "reason": "Verify complete_recovery clears password lockout",
            },
        )
        assert initiated.status_code == 202, initiated.text

    _, recovery_mail = await latest_mail(db_session, native_context, user_id=employee_id, kind="recovery")

    # Induce a real password lockout on the account before completing recovery.
    for _ in range(5):
        await limiter.password_failed(employee_email)
    assert await limiter.password_locked(employee_email) is True

    recovered_pw = "Recovered unique passphrase after lockout 99!"
    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as client:
        await csrf(client)
        started = await client.post(
            "/api/v1/auth/local/recovery/start",
            json={"grant": recovery_mail["credential"], "new_password": recovered_pw},
        )
        assert started.status_code == 200, started.text
        totp_uri = started.json()["provisioning_uri"]
        totp_secret = pyotp.parse_uri(totp_uri).secret
        confirmed = await client.post(
            "/api/v1/auth/local/recovery/confirm",
            json={
                "challenge": started.json()["challenge"],
                "code": pyotp.TOTP(totp_secret).now(),
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        assert await limiter.password_locked(employee_email) is False

        # Log in immediately using the recovered password + fresh TOTP (not blocked by prior lockout).
        step_now = int(utc_now().timestamp()) // 30
        next_code = pyotp.TOTP(totp_secret).at((step_now + 1) * 30)
        await csrf(client)
        pw_step = await client.post(
            "/api/v1/auth/login",
            json={"email": employee_email, "password": recovered_pw},
        )
        assert pw_step.status_code == 202, pw_step.text
        mfa_step = await client.post(
            "/api/v1/auth/local/mfa/verify",
            json={"challenge": pw_step.json()["challenge"], "code": next_code, "method": "totp"},
        )
        assert mfa_step.status_code == 200, mfa_step.text
        assert mfa_step.json()["access_token"]
        assert hasattr(local_recovery, "complete_recovery")


# ---------------------------------------------------------------------------
# C-A1-14: RedisSsoChallengeStore failures map to 503 SSO_CHALLENGE_UNAVAILABLE
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_factory",
    [lambda: RedisError("down"), lambda: OSError("reset"), lambda: TimeoutError()],
)
async def test_c_a1_14_redis_sso_challenge_store_errors_return_503(
    client_factory,
    state_patch,
    error_factory,
) -> None:
    from app.main import app as fastapi_app

    class BrokenRedis:
        async def set(self, *args, **kwargs):
            raise error_factory()

        async def delete(self, *args, **kwargs):
            raise error_factory()

        async def eval(self, *args, **kwargs):
            raise error_factory()

    store = RedisSsoChallengeStore(BrokenRedis())
    with pytest.raises(SsoChallengeStoreUnavailableError):
        await store.delete("cid")

    state_patch.setattr(fastapi_app.state, "sso_challenge_store", store)
    async with client_factory(settings=_sso_settings()) as client:
        start = await client.post(
            "/api/v1/auth/sso/start",
            json={"return_to": "/"},
            headers={"Origin": TEST_ORIGIN},
        )
        assert start.status_code == 503
        assert start.json()["code"] == "SSO_CHALLENGE_UNAVAILABLE"

        client.cookies.set("riskhub_sso_challenge", "some-challenge")
        exchange = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "fake", "state": "some-state"},
            headers={"Origin": TEST_ORIGIN},
        )
        assert exchange.status_code == 503
        assert exchange.json()["code"] == "SSO_CHALLENGE_UNAVAILABLE"


# ---------------------------------------------------------------------------
# C-A1-16: Safe caching for installation binding, keyring, SSL & auth loads
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_16_caches_installation_keyring_and_ssl_context_safely(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user_employee: User,
    test_user_risk_manager: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_keyring_cache()
    clear_smtp_ssl_context_cache()

    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None

    # 1. Installation binding validation runs directly without stale-TTL bypass:
    # external_id contamination is detected immediately on the very next session check.
    from app.services._local_auth.sessions import validate_native_session

    native_context.local_mfa_policy = "optional"
    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = utc_now()
    test_user_employee.is_active = True
    await db_session.commit()

    valid_binding = await validate_installation_binding(db_session, settings=native_context)
    assert valid_binding.installation_id == binding.installation_id

    session_ctx = LocalSessionContext.completed(factor_generation=None, installation_id=binding.installation_id)
    session_payload = {**session_ctx.claims(), "exp": int(session_ctx.expires_at.timestamp())}
    validated = await validate_native_session(
        db_session,
        settings=native_context,
        user=test_user_employee,
        payload=session_payload,
    )
    assert validated.installation_id == binding.installation_id

    # Contaminate another user row with an external_id: next call MUST fail immediately (zero TTL window).
    test_user_risk_manager.external_id = "oid-immediate-contamination"
    await db_session.commit()
    with pytest.raises(IdentityBindingError, match="directory-bound"):
        await validate_installation_binding(db_session, settings=native_context)
    with pytest.raises(ValueError, match="Installation binding mismatch"):
        await validate_native_session(
            db_session,
            settings=native_context,
            user=test_user_employee,
            payload=session_payload,
        )
    test_user_risk_manager.external_id = None
    await db_session.commit()

    # 2. Keyring cache reuses parsed keyring, evicts retired material immediately on rotation,
    # and evicts/rejects on chmod 0o644.
    key_path = Path(native_context.local_auth_keyring_file or "")
    abspath = os.path.abspath(str(key_path))
    k1 = load_cached_keyring(str(key_path))
    k2 = load_cached_keyring(str(key_path))
    assert k1 is k2
    assert len([key for key in local_common._KEYRING_CACHE if key[0] == abspath]) == 1

    # Rotate keyring file in place via atomic replacement with fresh key material ->
    # prior entry for abspath MUST be evicted immediately.
    import base64

    raw_keyring = json.loads(key_path.read_text())
    for purpose_cfg in raw_keyring["purposes"].values():
        purpose_cfg["active"] = "rotated-v2"
        purpose_cfg["keys"] = {"rotated-v2": base64.b64encode(os.urandom(32)).decode("ascii")}
    rotated_tmp = key_path.with_suffix(".rotated")
    rotated_tmp.write_text(json.dumps(raw_keyring, indent=2) + "\n")
    rotated_tmp.chmod(0o600)
    os.replace(rotated_tmp, key_path)
    k_rotated = load_cached_keyring(str(key_path))
    assert k_rotated is not k1
    assert k_rotated != k1
    matching_keys = [key for key in local_common._KEYRING_CACHE if key[0] == abspath]
    assert len(matching_keys) == 1
    assert local_common._KEYRING_CACHE[matching_keys[0]] is k_rotated
    assert all(cached_ring is not k1 and cached_ring != k1 for cached_ring in local_common._KEYRING_CACHE.values())

    key_path.chmod(0o644)
    with pytest.raises(ServiceFailure):
        load_cached_keyring(str(key_path))
    assert [key for key in local_common._KEYRING_CACHE if key[0] == abspath] == []
    key_path.chmod(0o600)
    k3 = load_cached_keyring(str(key_path))
    assert k3.purposes.keys() == k1.purposes.keys()

    # 3. Default SSL context is reused without re-parsing OS CA bundle.
    ssl_1 = _get_smtp_ssl_context(None)
    ssl_2 = _get_smtp_ssl_context(None)
    assert ssl_1 is ssl_2

    # 4. AccessScope.MANAGER user with department_id=None still resolves manager.department_id via deps.py.
    dept = Department(name="Manager Fallback Dept", code="MGR-FB")
    db_session.add(dept)
    await db_session.flush()
    test_user_risk_manager.department_id = dept.id
    test_user_employee.department_id = None
    test_user_employee.manager_id = test_user_risk_manager.id
    test_user_employee.access_scope = AccessScope.MANAGER
    await db_session.commit()

    sso = _sso_settings(mock_auth_enabled=False)
    token = create_access_token(
        data={
            "sub": test_user_employee.email,
            "user_id": test_user_employee.id,
            "token_version": test_user_employee.token_version,
        },
        settings=sso,
    )
    async with client_factory(settings=sso) as client:
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200, me.text
        assert me.json()["scope_label"] == "dept"


# ---------------------------------------------------------------------------
# C-A1-17: Refresh replay short-circuits stale token_version without FOR UPDATE / walk
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_17_refresh_replay_short_circuits_stale_token_version(
    db_session: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _sso_settings()
    now = utc_now()
    test_user.token_version = 2
    db_session.add(test_user)

    stale_jti = new_token_jti()
    raw_stale, expires_at = create_refresh_token(
        user_id=test_user.id,
        token_version=0,
        jti=stale_jti,
        settings=settings,
        expires_at=now + timedelta(hours=1),
    )
    parent = RefreshToken(
        user_id=test_user.id,
        jti=stale_jti,
        token_version=0,
        issued_at=now - timedelta(minutes=10),
        last_used_at=now - timedelta(minutes=5),
        expires_at=expires_at,
        revoked_at=now - timedelta(minutes=5),
        revoked_reason="rotated",
        replaced_by_jti="child-jti-0",
        created_ip="127.0.0.1",
        user_agent="pytest",
    )
    db_session.add(parent)
    await db_session.commit()

    contain_spy = AsyncMock(side_effect=AssertionError("Must not acquire User FOR UPDATE for stale token_version"))
    monkeypatch.setattr(refresh_service, "_contain_rotated_refresh_replay", contain_spy)

    resolution = await refresh_service.resolve_refresh_session(
        db=db_session,
        raw_token=raw_stale,
        settings=settings,
        current_ip="127.0.0.1",
        current_user_agent="pytest",
    )
    assert not resolution.is_authorized
    assert resolution.outcome.status == "session_not_found"
    assert contain_spy.await_count == 0

    # Also verify direct _contain_rotated_refresh_replay short-circuits before chain walk.
    monkeypatch.undo()
    walk_spy = AsyncMock(side_effect=AssertionError("Must not walk descendant chain when token_version differs"))
    monkeypatch.setattr(refresh_service, "_find_active_rotated_descendant", walk_spy)
    revoked = await refresh_service._contain_rotated_refresh_replay(
        db=db_session,
        user_id=test_user.id,
        parent_id=parent.id,
        now=utc_now(),
    )
    assert revoked == 0
    assert walk_spy.await_count == 0


# ---------------------------------------------------------------------------
# C-A1-18: GET /api/v1/auth/csrf reuses valid token & replaces invalid ones
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_18_csrf_endpoint_reuses_valid_cookie_and_replaces_invalid(
    client_factory,
) -> None:
    async with client_factory(settings=_sso_settings()) as client:
        first = await client.get("/api/v1/auth/csrf")
        assert first.status_code == 204
        token = first.headers["X-CSRF-Token"]
        assert client.cookies.get("riskhub_csrf_token") == token

        second = await client.get("/api/v1/auth/csrf")
        assert second.status_code == 204
        assert second.headers["X-CSRF-Token"] == token

        client.cookies.set("riskhub_csrf_token", "bad;token")
        third = await client.get("/api/v1/auth/csrf")
        assert third.status_code == 204
        assert third.headers["X-CSRF-Token"] != "bad;token"
        assert third.headers["X-CSRF-Token"] != token


# ---------------------------------------------------------------------------
# C-A5-17: Guard response.json(), JWKS issuer_host, permanent delivery errors
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_17_non_json_directory_responses_raise_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _directory_settings()

    @asynccontextmanager
    async def fake_client():
        yield object()

    async def html_response(*args, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("GET", "https://graph.microsoft.com/v1.0/users"),
            text="<html>",
        )

    async def list_response(*args, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("GET", "http://ad-emulator.local/users/oid-1"),
            json=["not-dict"],
        )

    monkeypatch.setattr("app.services._graph_directory.transport.guard_outbound_url", lambda **kwargs: None)
    monkeypatch.setattr("app.services._graph_directory.transport.build_outbound_client", lambda **kwargs: fake_client())
    monkeypatch.setattr("app.services._graph_directory.transport.guarded_get", html_response)

    transport = GraphApiTransport(
        settings, token_provider=SimpleNamespace(get_access_token=AsyncMock(return_value="t"))
    )
    with pytest.raises(GraphDirectoryProviderError, match="not valid JSON"):
        await transport.get("/users")

    monkeypatch.setattr("app.services.directory_provider_service.build_outbound_client", lambda **kwargs: fake_client())
    monkeypatch.setattr("app.services.directory_provider_service.guarded_get", html_response)
    emulator = _ADEmulatorDirectoryService(settings)
    with pytest.raises(DirectoryProviderError, match="not valid JSON"):
        await emulator.get_user("oid-1")

    monkeypatch.setattr("app.services.directory_provider_service.guarded_get", list_response)
    with pytest.raises(DirectoryProviderError, match="invalid"):
        await emulator.get_user("oid-1")


@pytest.mark.asyncio
async def test_c_a5_17_entra_token_verifier_allows_validated_issuer_host_for_jwks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = "00000000-0000-0000-0000-000000000000"
    client_id = "11111111-1111-1111-1111-111111111111"
    discovery_url = "https://discovery.example.test/.well-known/openid-configuration"
    issuer = f"https://issuer.example.test/{tenant_id}/v2.0"
    jwks_url = "https://issuer.example.test/discovery/v2.0/keys"

    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    priv_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = "k1"

    settings = _sso_settings(entra_oidc_discovery_url=discovery_url)
    verifier = EntraTokenVerifier(settings=settings)

    seen_hosts: list[tuple[str, list[str] | None]] = []

    async def fake_guard(*, url: str, settings: Settings, allowed_hosts=None, allow_private: bool = False) -> None:
        seen_hosts.append((url, list(allowed_hosts) if allowed_hosts else None))
        if allowed_hosts and httpx.URL(url).host not in allowed_hosts:
            raise OutboundRequestError(f"Host not allowed: {url}")

    async def fake_guarded_get(client, *, url: str, settings: Settings, allowed_hosts=None, **kwargs):
        await fake_guard(url=url, settings=settings, allowed_hosts=allowed_hosts)
        if url == discovery_url:
            return httpx.Response(200, request=httpx.Request("GET", url), json={"issuer": issuer, "jwks_uri": jwks_url})
        if url == jwks_url:
            return httpx.Response(200, request=httpx.Request("GET", url), json={"keys": [jwk]})
        raise AssertionError(f"Unexpected url {url}")

    @asynccontextmanager
    async def fake_client(**kwargs):
        yield object()

    monkeypatch.setattr("app.services.sso_token_service.guard_resolved_outbound_url", fake_guard)
    monkeypatch.setattr("app.services.sso_token_service.build_outbound_client", fake_client)
    monkeypatch.setattr("app.services.sso_token_service.guarded_get", fake_guarded_get)

    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "iss": issuer,
            "aud": client_id,
            "tid": tenant_id,
            "oid": "oid-issuer-host",
            "preferred_username": "issuer@example.com",
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        priv_pem,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    identity = await verifier.verify_id_token(id_token=token)
    assert identity.external_id == "oid-issuer-host"
    assert any(url == jwks_url and hosts and "issuer.example.test" in hosts for url, hosts in seen_hosts)


@pytest.mark.asyncio
async def test_c_a5_17_deliver_mail_distinguishes_permanent_vs_transient_and_logs_sanitized(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uid = await create_invitation(
        client_factory, native_context, db_session, test_user, test_user_employee.role_id
    )
    row, mail = await latest_mail(db_session, native_context, user_id=uid, kind="invitation")
    logged: list[dict[str, object]] = []

    def capture_warn(event: str, **kwargs: object) -> None:
        logged.append({"event": event, **kwargs})

    monkeypatch.setattr(local_delivery.logger, "warning", capture_warn)

    # 1. Permanent SMTP 550 -> FatalOutboxError
    monkeypatch.setattr(
        local_delivery,
        "send_smtp",
        lambda *a, **kw: (_ for _ in ()).throw(smtplib.SMTPDataError(550, b"5.1.1 user unknown secret-reply")),
    )
    with pytest.raises(FatalOutboxError):
        await deliver_mail(db_session, row.id, settings=native_context)
    assert logged[-1]["error_category"] == "smtp_permanent_error"
    assert logged[-1]["smtp_code"] == 550
    assert logged[-1]["permanent"] is True
    assert "secret-reply" not in repr(logged[-1])
    assert mail["credential"] not in repr(logged[-1])

    # 2. Transient SMTP 421 -> RetryableOutboxError
    monkeypatch.setattr(
        local_delivery,
        "send_smtp",
        lambda *a, **kw: (_ for _ in ()).throw(smtplib.SMTPServerDisconnected("421 try later")),
    )
    with pytest.raises(RetryableOutboxError):
        await deliver_mail(db_session, row.id, settings=native_context)
    assert logged[-1]["permanent"] is False

    # 3. SMTP auth errors (SMTPAuthenticationError / 530 / 534 / 535) -> RetryableOutboxError
    for auth_exc, expected_code in (
        (smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials"), 535),
        (smtplib.SMTPDataError(530, b"5.7.0 authentication required"), 530),
        (smtplib.SMTPResponseException(534, b"5.7.9 application-specific password required"), 534),
    ):
        monkeypatch.setattr(
            local_delivery,
            "send_smtp",
            lambda *a, _exc=auth_exc, **kw: (_ for _ in ()).throw(_exc),
        )
        with pytest.raises(RetryableOutboxError):
            await deliver_mail(db_session, row.id, settings=native_context)
        assert logged[-1]["error_category"] == "smtp_auth_error"
        assert logged[-1]["smtp_code"] == expected_code
        assert logged[-1]["permanent"] is False

    # 4. Recoverable keyring load failure (ServiceFailure) -> RetryableOutboxError (NOT FatalOutboxError)
    monkeypatch.setattr(
        local_delivery,
        "load_cached_keyring",
        lambda _path: (_ for _ in ()).throw(ServiceFailure("keyring temporarily unreadable")),
    )
    with pytest.raises(RetryableOutboxError):
        await deliver_mail(db_session, row.id, settings=native_context)
    assert logged[-1]["error_category"] == "configuration_error"
    assert logged[-1]["permanent"] is False
    monkeypatch.undo()
    monkeypatch.setattr(local_delivery.logger, "warning", capture_warn)

    # 5. Corrupt ciphertext -> FatalOutboxError (decryption_failed)
    row.ciphertext = "not-valid-ciphertext"
    await db_session.commit()
    with pytest.raises(FatalOutboxError):
        await deliver_mail(db_session, row.id, settings=native_context)
    assert logged[-1]["error_category"] == "decryption_failed"
    assert logged[-1]["permanent"] is True


# ---------------------------------------------------------------------------
# C-A5-03: Hardened MSAL requests.Session and bounded thread timeout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_03_msal_uses_hardened_session_and_bounded_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_graph_token_cache_for_tests()
    settings = _directory_settings(directory_provider="graph", graph_timeout_seconds=2.0)

    # Direct session hardening checks.
    from requests.adapters import HTTPAdapter

    from app.services._graph_directory import auth as graph_auth_module

    def _make_response(status_code: int, *, location: str | None = None, body: bytes = b"{}") -> requests.Response:
        resp = requests.Response()
        resp.status_code = status_code
        resp._content = body
        if location is not None:
            resp.headers["Location"] = location
        return resp

    class _StubAdapter(HTTPAdapter):
        def __init__(self, response: requests.Response) -> None:
            super().__init__()
            self._response = response

        def send(self, request, *args, **kwargs) -> requests.Response:
            self._response.request = request
            return self._response

    session = _build_msal_http_client(settings)
    try:
        assert session.trust_env is False
        assert session.max_redirects == 0
        assert session.verify is True
        assert session.default_timeout == (2.0, 2.0)
        with pytest.raises(OutboundRequestError, match="HTTPS"):
            session.get("http://login.microsoftonline.com/common/discovery/instance")
        with pytest.raises(OutboundRequestError, match="not allowlisted"):
            session.get("https://evil.example/token")

        # _HardenedMsalHTTPAdapter.send validates resolved destination IPs before super().send.
        monkeypatch.setattr(
            graph_auth_module.socket,
            "getaddrinfo",
            lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 0))],
        )
        def _fail_super_send(self, req, *a, **kw):
            raise AssertionError("HTTPAdapter.send must not execute for blocked resolved IP")

        monkeypatch.setattr(HTTPAdapter, "send", _fail_super_send)
        with pytest.raises(OutboundRequestError, match="blocked IP"):
            session.get("https://login.microsoftonline.com/common/discovery/instance")

        # When DNS resolves to a public IP, real session.get returns 200 OK cleanly!
        monkeypatch.setattr(
            graph_auth_module.socket,
            "getaddrinfo",
            lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("20.190.151.1", 0))],
        )
        monkeypatch.setattr(
            HTTPAdapter,
            "send",
            lambda self, req, *a, **kw: _make_response(200, body=b'{"tenant_discovery_endpoint":"ok"}'),
        )
        ok_resp = session.get("https://login.microsoftonline.com/common/discovery/instance")
        assert ok_resp.status_code == 200
        assert ok_resp.json()["tenant_discovery_endpoint"] == "ok"

        # Even with allow_redirects=False, _HardenedMsalHTTPAdapter.send fails closed on 302 Found.
        monkeypatch.setattr(
            HTTPAdapter,
            "send",
            lambda self, req, *a, **kw: _make_response(302, location="https://evil.example/redirect"),
        )
        with pytest.raises(OutboundRequestError, match="redirects are disabled"):
            session.get("https://login.microsoftonline.com/common/discovery/instance", allow_redirects=False)

        # Also verify _HardenedMsalSession.resolve_redirects via a mounted custom adapter:
        # 200 OK succeeds and 302 with Location raises OutboundRequestError.
        session.mount("https://", _StubAdapter(_make_response(200, body=b'{"ok":true}')))
        mounted_ok = session.get("https://login.microsoftonline.com/common/discovery/instance")
        assert mounted_ok.status_code == 200
        assert mounted_ok.json() == {"ok": True}

        session.mount("https://", _StubAdapter(_make_response(302, location="https://evil.example/steal")))
        with pytest.raises(OutboundRequestError, match="redirects are disabled"):
            session.get("https://login.microsoftonline.com/common/discovery/instance")
    finally:
        session.close()
        monkeypatch.undo()

    # Verify ConfidentialClientApplication receives http_client + timeout and timeout bounds lock wait.
    captured: dict[str, object] = {}

    class CapturingMsalApp:
        def __init__(self, *, client_id, authority, client_credential, http_client=None, timeout=None):
            captured["http_client"] = http_client
            captured["timeout"] = timeout

        def acquire_token_for_client(self, *, scopes: list[str]) -> dict[str, object]:
            return {"access_token": "hardened-token", "expires_in": 600}

    from app.services._graph_directory import auth as graph_auth_module

    async def allow_guard(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(graph_auth_module, "guard_resolved_outbound_url", allow_guard)
    original_import_module = graph_auth_module.importlib.import_module
    monkeypatch.setattr(
        graph_auth_module.importlib,
        "import_module",
        lambda name: (
            SimpleNamespace(ConfidentialClientApplication=CapturingMsalApp)
            if name == "msal"
            else original_import_module(name)
        ),
    )

    provider = GraphAccessTokenProvider(settings)
    token = await provider.get_access_token()
    assert token == "hardened-token"
    assert isinstance(captured["http_client"], requests.Session)
    assert captured["http_client"].trust_env is False
    assert captured["timeout"] == (2.0, 2.0)

    # Blocking call exceeding overall timeout raises GraphTransientError without hanging.
    reset_graph_token_cache_for_tests()

    class HangingMsalApp:
        def __init__(self, *, client_id, authority, client_credential, http_client=None, timeout=None):
            del client_id, authority, client_credential, http_client, timeout

        def acquire_token_for_client(self, *, scopes: list[str]) -> dict[str, object]:
            time.sleep(0.5)
            return {"access_token": "too-late", "expires_in": 600}

    monkeypatch.setattr(
        graph_auth_module.importlib,
        "import_module",
        lambda name: (
            SimpleNamespace(ConfidentialClientApplication=HangingMsalApp)
            if name == "msal"
            else original_import_module(name)
        ),
    )

    original_wait_for = asyncio.wait_for

    async def short_wait_for(coro, timeout):
        return await original_wait_for(coro, timeout=0.05)

    monkeypatch.setattr(graph_auth_module.asyncio, "wait_for", short_wait_for)
    with pytest.raises(GraphTransientError, match="Timed out"):
        await provider.get_access_token()


# ---------------------------------------------------------------------------
# C-A5-15: Directory endpoint sanitizes upstream error details
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_15_directory_endpoint_sanitizes_upstream_errors(
    client_factory,
    test_user_platform_admin: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _directory_settings()

    async def raise_upstream_error(self, *args, **kwargs):
        raise DirectoryProviderError("Graph 400 raw body: AADSTS7000215 internal_secret=leak")

    async def raise_unavailable(self, *args, **kwargs):
        raise DirectoryProviderUnavailableError("httpx.ConnectError: internal-host.corp:8443 traceback")

    async with client_factory(user=test_user_platform_admin, settings=settings) as client:
        monkeypatch.setattr(
            "app.services.directory_provider_service.DirectoryProviderService.search_users",
            raise_upstream_error,
        )
        res_502 = await client.get("/api/v1/directory/users/search?q=alice")
        assert res_502.status_code == 502
        assert res_502.json()["detail"] == "Directory provider request failed"
        assert "AADSTS" not in res_502.text and "internal_secret" not in res_502.text

        monkeypatch.setattr(
            "app.services.directory_provider_service.DirectoryProviderService.get_user",
            raise_unavailable,
        )
        res_503 = await client.get("/api/v1/directory/users/oid-123")
        assert res_503.status_code == 503
        assert res_503.json()["detail"] == "Directory provider is unavailable"
        assert "internal-host" not in res_503.text and "httpx" not in res_503.text


# ---------------------------------------------------------------------------
# C-A5-19: return_to control chars & SafeAuthRoute on users/crud + users/detail
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "malicious",
    [
        "/risks\tfoo",
        "\t/risks",
        "/risks\r\nSet-Cookie: a=b",
        "/risks\x0bfoo",
        "/risks\x0cfoo",
        "/risks\x00foo",
        "/risks\x1ffoo",
        "/risks\x7ffoo",
    ],
)
def test_c_a5_19_return_to_rejects_ascii_control_characters(malicious: str) -> None:
    assert _sanitize_return_to(malicious) == "/"
    assert _sanitize_return_to("/risks?tab=open") == "/risks?tab=open"


@pytest.mark.asyncio
async def test_c_a5_19_users_routes_never_echo_password_in_422_errors(
    client_factory,
    test_user_platform_admin: User,
    test_user_employee: User,
) -> None:
    sentinel = "Sentinel-Unleaked-Secret-987654!"
    async with client_factory(user=test_user_platform_admin) as client:
        create_422 = await client.post(
            "/api/v1/users",
            json={
                "email": "not-an-email",
                "name": "Bad User",
                "password": sentinel,
                "role_id": test_user_employee.role_id,
            },
        )
        assert create_422.status_code == 422
        assert sentinel not in create_422.text
        assert create_422.headers.get("cache-control") == "no-store"

        patch_422 = await client.patch(
            f"/api/v1/users/{test_user_employee.id}",
            json={
                "email": "not-an-email",
                "password": sentinel,
            },
        )
        assert patch_422.status_code == 422
        assert sentinel not in patch_422.text
        assert patch_422.headers.get("cache-control") == "no-store"


# ---------------------------------------------------------------------------
# C-A5-06: list_users deterministic pagination ordering by User.id ASC
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_06_list_users_uses_deterministic_id_ordering(
    client_factory,
    db_session: AsyncSession,
    test_user_platform_admin: User,
    test_role_employee: Role,
) -> None:
    for idx in range(4):
        db_session.add(
            User(
                email=f"page-order-{idx}@example.com",
                name=f"Order User {idx}",
                role_id=test_role_employee.id,
                is_active=True,
            )
        )
    await db_session.commit()

    async with client_factory(user=test_user_platform_admin) as client:
        all_resp = await client.get("/api/v1/users?skip=0&limit=100")
        assert all_resp.status_code == 200
        all_ids = [item["id"] for item in all_resp.json()]
        assert all_ids == sorted(all_ids)
        assert len(all_ids) >= 5

        page1 = [item["id"] for item in (await client.get("/api/v1/users?skip=0&limit=2")).json()]
        page2 = [item["id"] for item in (await client.get("/api/v1/users?skip=2&limit=2")).json()]
        assert page1 == all_ids[0:2]
        assert page2 == all_ids[2:4]
        assert set(page1).isdisjoint(page2)


# ---------------------------------------------------------------------------
# Pass 1 Regression Tests: C-A1-05 (cutover, review, import, patch, demo, local)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_05_unloaded_role_fails_closed_and_cutover_keeps_inactive_role_disabled(
    native_context: Settings,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
) -> None:
    from app.services._identity_restore.checkpoint import capture_checkpoint
    from app.services._identity_restore.cutover import reconcile_restored_security
    from app.services._identity_restore.files import fingerprint

    # 1. Transient User without loaded role is still allowed by projected_account_active,
    # while a persistent DB row with unloaded 'role' MUST fail closed.
    transient_user = User(
        email="transient@example.com",
        name="Transient",
        is_active=True,
        local_suspended=False,
        local_recovery_pending=False,
        restore_quarantined=False,
        local_enrollment_state="enrolled",
    )
    assert projected_account_active(transient_user, settings=native_context) is True

    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = utc_now()
    test_user_employee.is_active = True
    await db_session.commit()
    db_session.expire(test_user_employee, ["role"])
    assert projected_account_active(test_user_employee, settings=native_context) is False

    # 2. Restore cutover MUST keep a user with an inactive role inactive even when checkpoint had is_active=True.
    now = utc_now()
    native_context.local_mfa_policy = "optional"
    for account in (test_user, test_user_employee):
        account.local_enrollment_state = "enrolled"
        account.local_email_verified_at = now
        account.hashed_password = get_password_hash("Cutover inactive role passphrase 42!")
        account.is_active = True
    await db_session.commit()

    employee_role = await db_session.get(Role, test_user_employee.role_id)
    assert employee_role is not None
    employee_role.is_active = False
    await db_session.commit()

    checkpoint = await capture_checkpoint(
        db_session,
        native_context,
        source="cutover-inactive-role-test",
        evidence_key=b"e" * 32,
    )
    # Restore settings with rotated signing authority for cutover.
    cutover_settings = native_context.model_copy(update={"secret_key": "cutover-inactive-role-authority-" * 3})
    await reconcile_restored_security(
        db_session,
        cutover_settings,
        checkpoint=checkpoint,
        evidence_key=b"e" * 32,
        epoch="46f710ad-f003-4102-af1f-cbd1989f28f2",
        manifest_digest="1" * 64,
        checkpoint_digest="2" * 64,
        previous_signing_fingerprint="f" * 64,
        signing_fingerprint=fingerprint(cutover_settings.secret_key.encode()),
        source="pytest-cutover",
    )
    await db_session.refresh(test_user_employee)
    await db_session.refresh(test_user)
    assert test_user.is_active is True
    assert test_user_employee.is_active is False


@pytest.mark.asyncio
async def test_c_a1_05_role_reassignment_activates_in_review_directory_import_and_profile_patch(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    test_role_risk_manager: Role,
    tmp_path: Path,
) -> None:
    from app.models import IdentityRestoreCutover
    from app.schemas.directory import DirectoryImportRequest
    from app.services._identity_access_lifecycle.directory_import import import_directory_identity
    from app.services._identity_restore.checkpoint import role_digests
    from app.services._identity_restore.files import fingerprint
    from app.services._identity_restore.ownership import ownership_digest
    from app.services._identity_restore.review import AccessReview, reconcile_user

    inactive_role = Role(
        name="retired_role",
        display_name="Retired Role",
        description="Deactivated role",
        is_active=False,
    )
    db_session.add(inactive_role)
    await db_session.flush()

    # 1. PATCH /api/v1/users/{id}: reactivate user while changing from inactive role -> active role in one PATCH.
    admin_role_id = test_user.role_id
    test_user_employee.role_id = inactive_role.id
    test_user_employee.is_active = False
    test_user_employee.local_suspended = True
    await db_session.commit()

    async with client_factory(
        user=test_user,
        settings=_directory_settings(mock_auth_enabled=True, auth_mode="hybrid_dev"),
    ) as client:
        patch_resp = await client.patch(
            f"/api/v1/users/{test_user_employee.id}",
            json={"role_id": admin_role_id, "is_active": True},
        )
        assert patch_resp.status_code == 200, patch_resp.text
        assert patch_resp.json()["is_active"] is True
    await db_session.refresh(test_user_employee)
    assert test_user_employee.is_active is True
    assert test_user_employee.role_id == admin_role_id

    # 2. directory_import: previously directory-disabled user with inactive role
    # re-imported with active override_role_id.
    test_user_employee.role_id = inactive_role.id
    test_user_employee.external_id = "oid-reimport-active-role"
    test_user_employee.is_active = False
    test_user_employee.local_suspended = False
    test_user_employee.directory_sync_status = "directory_disabled"
    test_user_employee.deprovision_reason = ADDeprovisionService.DEPROVISION_REASON_DIRECTORY_DISABLED
    await db_session.commit()

    dir_settings = _directory_settings()
    outcome = await import_directory_identity(
        db=db_session,
        settings=dir_settings,
        current_user=test_user,
        directory_user=DirectoryUserRead(
            external_id="oid-reimport-active-role",
            display_name="Reimported Employee",
            email=test_user_employee.email,
            user_principal_name=test_user_employee.email,
            account_enabled=True,
            source="ad_emulator",
        ),
        payload=DirectoryImportRequest(role_id=test_role_risk_manager.id),
        provider_name="ad_emulator",
    )
    assert outcome.user.is_active is True
    assert outcome.user.role_id == test_role_risk_manager.id

    # 3. review.reconcile_user: quarantined native user with inactive role reassigned to active role becomes active.
    now = utc_now()
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = now
    test_user.is_active = True
    test_user_employee.external_id = None
    test_user_employee.role_id = inactive_role.id
    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = now
    test_user_employee.hashed_password = get_password_hash("Review reassignment passphrase 55!")
    test_user_employee.restore_quarantined = True
    test_user_employee.local_recovery_pending = False
    test_user_employee.local_suspended = False
    test_user_employee.is_active = False

    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None
    key_file = tmp_path / "review-signing-key"
    key_file.write_text("review signing key material " * 3)
    key_file.chmod(0o600)
    review_settings = native_context.model_copy(
        update={
            "local_mfa_policy": "optional",
            "secret_key_file": str(key_file),
            "secret_key": key_file.read_text(),
        }
    )
    cutover_row = IdentityRestoreCutover(
        id=1,
        installation_id=binding.installation_id,
        epoch="review-epoch-1",
        signing_fingerprint=fingerprint(key_file.read_bytes()),
        manifest_digest="1" * 64,
        checkpoint_digest=None,
        cutover_at=now,
    )
    db_session.add(cutover_row)
    await db_session.commit()

    marker = Path(str(key_file) + ".restore-state.json")
    marker.write_text(
        json.dumps(
            {
                "version": 1,
                "installation_id": binding.installation_id,
                "epoch": "review-epoch-1",
                "signing_fingerprint": cutover_row.signing_fingerprint,
                "manifest_digest": "1" * 64,
                "checkpoint_digest": None,
                "status": "ready",
            }
        )
    )
    marker.chmod(0o600)

    digests = await role_digests(db_session)
    review_result = await reconcile_user(
        db_session,
        review_settings,
        AccessReview(
            epoch="review-epoch-1",
            user_id=test_user_employee.id,
            expected_token_version=test_user_employee.token_version,
            role_id=test_role_risk_manager.id,
            role_digest=digests[test_role_risk_manager.id],
            ownership_digest=await ownership_digest(db_session),
            access_scope="department",
            department_id=test_user_employee.department_id,
            manager_id=None,
            suspended=False,
            reason="Reassigning quarantined user to active role",
            reviewer="security-admin",
            incident_reference="INC-review-1",
        ),
    )
    assert review_result["active"] is True
    await db_session.refresh(test_user_employee)
    assert test_user_employee.is_active is True
    assert test_user_employee.role_id == test_role_risk_manager.id


@pytest.mark.asyncio
async def test_c_a1_05_demo_login_start_enrollment_and_setup_factor_reject_inactive_role(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
) -> None:
    # 1. Demo login rejects users whose role is inactive.
    demo_settings = Settings(
        _env_file=None,
        debug=True,
        secret_key=TEST_SIGNING_KEY,
        mock_auth_enabled=True,
        auth_mode="hybrid_dev",
        cors_origins=[TEST_ORIGIN],
    )
    emp_role = await db_session.get(Role, test_user_employee.role_id)
    assert emp_role is not None
    emp_role.is_active = False
    await db_session.commit()

    async with client_factory(settings=demo_settings, headers={"Origin": TEST_ORIGIN}) as client:
        by_email = await client.post("/api/v1/auth/demo-login", json={"email": test_user_employee.email})
        assert by_email.status_code == 403
        by_id = await client.post(f"/api/v1/auth/demo-login/{test_user_employee.id}")
        assert by_id.status_code == 403

    # Re-enable role to invite a native user, then deactivate before start_enrollment.
    emp_role.is_active = True
    await db_session.commit()
    invited_id = await create_invitation(
        client_factory, native_context, db_session, test_user, emp_role.id
    )
    _, invite_mail = await latest_mail(db_session, native_context, user_id=invited_id, kind="invitation")

    emp_role.is_active = False
    await db_session.commit()

    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as client:
        await csrf(client)
        denied_enroll = await client.post(
            "/api/v1/auth/local/enrollment/start",
            json={"grant": invite_mail["credential"], "password": PASSWORD},
        )
        assert denied_enroll.status_code == 401

    # Re-enable role, start enrollment (under required MFA -> challenge), then deactivate role before setup_factor.
    emp_role.is_active = True
    native_context.local_mfa_policy = "required"
    await db_session.commit()

    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as client:
        await csrf(client)
        started = await client.post(
            "/api/v1/auth/local/enrollment/start",
            json={"grant": invite_mail["credential"], "password": PASSWORD},
        )
        assert started.status_code == 202, started.text
        enrollment_challenge = started.json()["challenge"]

        emp_role.is_active = False
        await db_session.commit()

        denied_setup = await client.post(
            "/api/v1/auth/local/mfa/setup",
            json={"challenge": enrollment_challenge},
        )
        assert denied_setup.status_code == 401


# ---------------------------------------------------------------------------
# Pass 1 Regression Tests: C-A5-17 stale _issuer_host excluded on refresh
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_17_entra_token_verifier_excludes_stale_issuer_host_on_discovery_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = "00000000-0000-0000-0000-000000000000"
    discovery_url = "https://discovery.example.test/.well-known/openid-configuration"
    old_issuer = f"https://old-issuer.example.test/{tenant_id}/v2.0"
    old_jwks = "https://old-issuer.example.test/keys"
    new_issuer = f"https://new-issuer.example.test/{tenant_id}/v2.0"

    settings = _sso_settings(entra_oidc_discovery_url=discovery_url)
    verifier = EntraTokenVerifier(settings=settings)
    phase = {"step": 1}

    async def fake_guard(*, url: str, settings: Settings, allowed_hosts=None, allow_private: bool = False) -> None:
        if allowed_hosts and httpx.URL(url).host not in allowed_hosts:
            raise OutboundRequestError(f"Host not allowed: {url}")

    async def fake_guarded_get(client, *, url: str, settings: Settings, allowed_hosts=None, **kwargs):
        await fake_guard(url=url, settings=settings, allowed_hosts=allowed_hosts)
        if phase["step"] == 1:
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json={"issuer": old_issuer, "jwks_uri": old_jwks},
            )
        # Second fetch switches issuer to new-issuer.example.test, but jwks_uri still points at stale old-issuer.
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"issuer": new_issuer, "jwks_uri": old_jwks},
        )

    @asynccontextmanager
    async def fake_client(**kwargs):
        yield object()

    monkeypatch.setattr("app.services.sso_token_service.guard_resolved_outbound_url", fake_guard)
    monkeypatch.setattr("app.services.sso_token_service.build_outbound_client", fake_client)
    monkeypatch.setattr("app.services.sso_token_service.guarded_get", fake_guarded_get)

    now = asyncio.get_running_loop().time()
    first = await verifier._get_discovery(now=now)
    assert first["issuer"] == old_issuer
    assert verifier._issuer_host == "old-issuer.example.test"

    # Force expiry relative to loop.time() and verify stale _issuer_host is NOT accepted for refreshed jwks_uri.
    phase["step"] = 2
    verifier._discovery_fetched_at = now - verifier.DISCOVERY_TTL_SECONDS - 10.0
    with pytest.raises(SsoProviderUnavailableError, match="Host not allowed"):
        await verifier._get_discovery(now=now)


# ---------------------------------------------------------------------------
# Pass 1 Regression Tests: Minors (bytes challenge, admin 503, sso expiring)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pass1_minors_bytes_sso_challenge_sanitized_admin_503_and_sso_session_expiring(
    client_factory,
    db_session: AsyncSession,
    test_user_platform_admin: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. RedisSsoChallengeStore decodes UTF-8 bytes returned from Redis eval cleanly.
    now = utc_now()
    sample = SsoChallenge(
        challenge_id="cid-bytes-1",
        nonce="nonce-bytes-1",
        state="state-bytes-1",
        return_to="/risks",
        issued_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    raw_bytes = RedisSsoChallengeStore._serialize(sample).encode("utf-8")

    class BytesRedis:
        async def eval(self, *args, **kwargs):
            return raw_bytes

    store = RedisSsoChallengeStore(BytesRedis())
    consumed = await store.consume("cid-bytes-1")
    assert consumed == sample

    # 2. Admin directory sync endpoints log raw exceptions and return sanitized 503 detail.
    from app.api.v1.endpoints.admin import directory_sync as admin_dir_sync

    logged_warnings: list[dict[str, object]] = []

    def capture_admin_warn(event: str, **kwargs: object) -> None:
        logged_warnings.append({"event": event, **kwargs})

    async def raise_raw_unavailable(*args, **kwargs):
        raise DirectoryProviderUnavailableError("httpx.ConnectError: secret-internal-ad.corp:636 stack")

    monkeypatch.setattr(admin_dir_sync.logger, "warning", capture_admin_warn)
    monkeypatch.setattr(ADDeprovisionService, "check_user_by_id", raise_raw_unavailable)
    monkeypatch.setattr(ADDeprovisionService, "check_all_users", raise_raw_unavailable)

    async with client_factory(user=test_user_platform_admin, settings=_directory_settings()) as client:
        r1 = await client.post(f"/api/v1/admin/directory/check-user/{test_user_employee.id}")
        assert r1.status_code == 503
        assert r1.json()["detail"] == "Directory provider is unavailable"
        assert "secret-internal-ad" not in r1.text

        r2 = await client.post("/api/v1/admin/directory/check-all")
        assert r2.status_code == 503
        assert r2.json()["detail"] == "Directory provider is unavailable"
        assert "secret-internal-ad" not in r2.text

    assert len(logged_warnings) == 2
    assert any("secret-internal-ad" in str(entry.get("error", "")) for entry in logged_warnings)

    # 3. SSO exchange catches ValueError("session_expiring") from _build_token_response -> 401 + rollback.
    from app.api.v1.endpoints.auth import sso as sso_endpoint

    sso_settings = _sso_settings(entra_jit_provisioning_enabled=True)
    async with client_factory(settings=sso_settings) as client:
        start = await client.post("/api/v1/auth/sso/start", json={"return_to": "/"}, headers={"Origin": TEST_ORIGIN})
        assert start.status_code == 200
        start_body = start.json()

        async def stub_valid_identity(*, id_token: str, settings: Settings) -> VerifiedIdentity:
            return VerifiedIdentity(
                external_id="oid-sso-expiring-catch",
                tenant_id=settings.entra_tenant_id or "",
                email="sso.expiring.catch@example.com",
                name="Expiring Catch User",
                nonce=start_body["nonce"],
                expires_at=utc_now() + timedelta(minutes=10),
            )

        def raise_session_expiring(*args, **kwargs):
            raise ValueError("session_expiring")

        monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_valid_identity)
        monkeypatch.setattr(sso_endpoint, "_build_token_response", raise_session_expiring)

        exch = await client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "fake", "state": start_body["state"]},
            headers={"Origin": TEST_ORIGIN},
        )
        assert exch.status_code == 401
        assert exch.json()["code"] == "SSO_TOKEN_EXPIRED"

    rolled_back = (
        await db_session.execute(select(User).where(User.email == "sso.expiring.catch@example.com"))
    ).scalar_one_or_none()
    assert rolled_back is None


# ---------------------------------------------------------------------------
# Pass 2 Regression Tests: C-A1-05 (Inactive-role enforcement in local auth,
# lifecycle, capabilities, break-glass, resend, recovery, privileged survival)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_05_pass2_inactive_role_blocks_local_reset_login_lockout_and_capabilities(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
) -> None:
    from app.core.user_query_options import user_selectinload_options
    from app.main import app as fastapi_app
    from app.services._local_auth.common import local_user_ready
    from app.services._local_auth.limiter import NativeRateLimiter
    from app.services.identity_capabilities import (
        current_identity_capabilities,
        target_identity_capabilities,
    )

    async def _reload_user(user_id: int) -> User:
        return (
            await db_session.execute(
                select(User)
                .options(*user_selectinload_options(include_permissions=True))
                .where(User.id == user_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()

    admin_id = test_user.id
    emp_id = test_user_employee.id
    native_context.local_mfa_policy = "optional"
    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = utc_now()
    test_user_employee.hashed_password = get_password_hash(PASSWORD)
    test_user_employee.is_active = True
    await db_session.commit()
    admin_loaded = await _reload_user(admin_id)
    emp_loaded = await _reload_user(emp_id)

    assert local_user_ready(emp_loaded) is True
    assert current_identity_capabilities(emp_loaded, native_context).can_manage_own_credentials is True
    assert target_identity_capabilities(admin_loaded, emp_loaded, native_context)[
        "can_request_password_reset"
    ] is True

    # Issue a valid reset grant while role is still active.
    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as anon_client:
        await csrf(anon_client)
        req_ok = await anon_client.post(
            "/api/v1/auth/local/password/reset/request",
            json={"email": emp_loaded.email},
        )
        assert req_ok.status_code == 202, req_ok.text
    _, reset_mail = await latest_mail(db_session, native_context, user_id=emp_id, kind="reset")
    raw_reset_grant = reset_mail["credential"]
    grants_before = (
        await db_session.scalars(
            select(LocalAuthGrant).where(
                LocalAuthGrant.user_id == emp_id,
                LocalAuthGrant.purpose == "reset",
            )
        )
    ).all()
    assert len(grants_before) == 1
    emp_loaded = await _reload_user(emp_id)
    original_hash = emp_loaded.hashed_password
    emp_email = emp_loaded.email

    # Record prior failed login attempts so we can verify lockout state is preserved, not cleared.
    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None
    limiter = NativeRateLimiter(fastapi_app.state.redis, binding.installation_id)
    for _ in range(4):
        await limiter.password_failed(emp_email)
    assert await limiter.password_locked(emp_email) is False

    # Deactivate the employee's role.
    role = await db_session.get(Role, emp_loaded.role_id)
    assert role is not None
    role.is_active = False
    await db_session.commit()
    admin_loaded = await _reload_user(admin_id)
    emp_loaded = await _reload_user(emp_id)

    assert local_user_ready(emp_loaded) is False
    assert local_user_ready(emp_loaded, enrollment=True) is False
    assert current_identity_capabilities(emp_loaded, native_context).can_manage_own_credentials is False
    assert target_identity_capabilities(admin_loaded, emp_loaded, native_context)[
        "can_request_password_reset"
    ] is False

    # 1. Self-service and admin password reset requests must NOT issue any new grant.
    async with client_factory(settings=native_context, headers={"Origin": TEST_ORIGIN}) as anon_client:
        await csrf(anon_client)
        self_reset = await anon_client.post(
            "/api/v1/auth/local/password/reset/request",
            json={"email": emp_email},
        )
        assert self_reset.status_code == 202, self_reset.text

        # 2. Completing the prior reset grant must fail closed without changing password or clearing lockout.
        complete_res = await anon_client.post(
            "/api/v1/auth/local/password/reset/complete",
            json={"grant": raw_reset_grant, "password": "A brand new local passphrase 88!"},
        )
        assert complete_res.status_code == 401, complete_res.text

        # 3. Password login with the CORRECT password must fail closed AND increment (not clear!) password lockout.
        login_res = await anon_client.post(
            "/api/v1/auth/login",
            json={"email": emp_email, "password": PASSWORD},
        )
        assert login_res.status_code == 401, login_res.text

    # 4 prior failures + 1 failure from the inactive-role attempt => account is now locked (counter was NOT cleared).
    assert await limiter.password_locked(emp_email) is True

    admin_loaded = await _reload_user(admin_id)
    async with client_factory(
        current_user=admin_loaded,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as admin_client:
        await csrf(admin_client)
        admin_reset = await admin_client.post(
            f"/api/v1/users/{emp_id}/password-reset",
            json={"reason": "inactive role probe"},
        )
        assert admin_reset.status_code == 202, admin_reset.text

    grants_after = (
        await db_session.scalars(
            select(LocalAuthGrant).where(
                LocalAuthGrant.user_id == emp_id,
                LocalAuthGrant.purpose == "reset",
            )
        )
    ).all()
    assert len(grants_after) == 1
    assert grants_after[0].consumed_at is None
    emp_loaded = await _reload_user(emp_id)
    assert emp_loaded.hashed_password == original_hash


@pytest.mark.asyncio
async def test_c_a1_05_pass2_inactive_role_blocks_invitation_resend_and_guards_recovery_pending(
    native_context: Settings,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
) -> None:
    from app.core.exceptions import AuthenticationError
    from app.core.user_query_options import user_selectinload_options
    from app.services.identity_capabilities import target_identity_capabilities

    test_user.local_enrollment_state = "enrolled"
    test_user.local_email_verified_at = utc_now()
    await db_session.commit()

    # Create a pending invitation while the employee role is active.
    invited_user_id = await create_invitation(
        client_factory,
        native_context,
        db_session,
        test_user,
        test_user_employee.role_id,
    )
    invite_grants_before = (
        await db_session.scalars(
            select(LocalAuthGrant).where(
                LocalAuthGrant.user_id == invited_user_id,
                LocalAuthGrant.purpose == "invite",
            )
        )
    ).all()
    assert len(invite_grants_before) == 1

    # Deactivate the employee role.
    emp_role = await db_session.get(Role, test_user_employee.role_id)
    assert emp_role is not None
    emp_role.is_active = False
    await db_session.commit()

    admin_loaded = (
        await db_session.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == test_user.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    invited_user = (
        await db_session.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == invited_user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()

    # 1. manage_invitation(resend=True) rejects inactive role (403 ROLE_INACTIVE), while cancel still succeeds.
    invite_caps = target_identity_capabilities(admin_loaded, invited_user, native_context)
    assert invite_caps["can_reissue_invitation"] is False
    assert invite_caps["can_cancel_invitation"] is True
    async with client_factory(
        current_user=admin_loaded,
        settings=native_context,
        headers={"Origin": TEST_ORIGIN},
    ) as native_admin_client:
        await csrf(native_admin_client)
        resend_res = await native_admin_client.post(
            f"/api/v1/users/{invited_user_id}/invitations/resend",
            json={"reason": "resend to inactive role"},
        )
        assert resend_res.status_code == 403, resend_res.text
        assert resend_res.json()["detail"]["code"] == "ROLE_INACTIVE"

        invite_grants_after_resend = (
            await db_session.scalars(
                select(LocalAuthGrant).where(
                    LocalAuthGrant.user_id == invited_user_id,
                    LocalAuthGrant.purpose == "invite",
                )
            )
        ).all()
        assert len(invite_grants_after_resend) == 1
        assert invite_grants_after_resend[0].revoked_at is None

        # atomic_local_work rolled back on resend's 403, expiring admin_loaded in the shared session.
        await db_session.refresh(admin_loaded)
        await db_session.refresh(admin_loaded, attribute_names=["role"])
        cancel_res = await native_admin_client.post(
            f"/api/v1/users/{invited_user_id}/invitations/cancel",
            json={"reason": "clean up inactive-role invite"},
        )
        assert cancel_res.status_code == 200, cancel_res.text

    # 2. recovery.require_pending safely handles missing (None) and inactive roles without AttributeError.
    pending_none_role = SimpleNamespace(
        local_recovery_pending=True,
        local_suspended=False,
        external_id=None,
        local_enrollment_state="enrolled",
        role=None,
    )
    with pytest.raises(AuthenticationError) as none_exc:
        local_recovery.require_pending(pending_none_role)
    assert none_exc.value.code == "LOCAL_AUTH_INVALID"

    pending_inactive_role = SimpleNamespace(
        local_recovery_pending=True,
        local_suspended=False,
        external_id=None,
        local_enrollment_state="enrolled",
        role=SimpleNamespace(is_active=False),
    )
    with pytest.raises(AuthenticationError) as inactive_exc:
        local_recovery.require_pending(pending_inactive_role)
    assert inactive_exc.value.code == "LOCAL_AUTH_INVALID"


@pytest.mark.asyncio
async def test_c_a1_05_pass2_inactive_role_create_capabilities_break_glass_and_privileged_survival(
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    from app.core.exceptions import ValidationError
    from app.core.user_query_options import user_selectinload_options
    from app.schemas import UserCreate
    from app.services._access_workflow.policy import access_user_capabilities
    from app.services._identity_access_lifecycle.policy import ensure_remaining_global_privileged_user
    from app.services._identity_access_lifecycle.profile_updates import create_user_profile

    emp_role = await db_session.get(Role, test_user_employee.role_id)
    assert emp_role is not None
    emp_role.is_active = False

    dir_settings = _directory_settings()
    test_user_employee.external_id = "oid-inactive-role-bg"
    test_user_employee.is_active = False
    test_user_employee.deprovision_reason = ADDeprovisionService.DEPROVISION_REASON_DIRECTORY_DISABLED
    await db_session.commit()

    admin_loaded = (
        await db_session.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == test_user.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    emp_loaded = (
        await db_session.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == test_user_employee.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()

    # 1. create_user_profile rejects inactive role (and missing role).
    dev_settings = Settings(debug=True, secret_key=TEST_SIGNING_KEY, mock_auth_enabled=True, auth_mode="password")
    with pytest.raises(ValidationError, match="Cannot assign an inactive role"):
        await create_user_profile(
            db=db_session,
            settings=dev_settings,
            current_user=admin_loaded,
            user_data=UserCreate(
                email="new-inactive-role@example.com",
                name="Inactive Role User",
                role_id=emp_role.id,
                password="ValidPassword123!",
                is_active=True,
            ),
        )
    with pytest.raises(ValidationError, match="Invalid role_id"):
        await create_user_profile(
            db=db_session,
            settings=dev_settings,
            current_user=admin_loaded,
            user_data=UserCreate(
                email="new-missing-role@example.com",
                name="Missing Role User",
                role_id=999_999,
                password="ValidPassword123!",
                is_active=True,
            ),
        )

    # 2. access_user_capabilities blocks resume, break-glass, and active-status changes with ROLE_INACTIVE.
    caps = access_user_capabilities(admin_loaded, emp_loaded, settings=dir_settings)
    assert caps.can_resume is False
    assert caps.can_break_glass_enable is False
    assert caps.can_change_active_status is False
    assert caps.active_status_block_reason == "ROLE_INACTIVE"

    # 3. break_glass_enable_directory_user rejects inactive role with HTTP 403 ROLE_INACTIVE without persisting.
    async with client_factory(user=admin_loaded, settings=dir_settings) as dir_admin_client:
        bg_res = await dir_admin_client.post(
            f"/api/v1/admin/directory/break-glass-enable/{emp_loaded.id}",
            json={"reason": "Emergency override attempt", "expires_in_hours": 4},
        )
        assert bg_res.status_code == 403, bg_res.text
        assert bg_res.json()["detail"]["code"] == "ROLE_INACTIVE"
    await db_session.refresh(test_user_employee)
    assert test_user_employee.is_active is False
    assert test_user_employee.break_glass_reason is None
    assert test_user_employee.break_glass_expires_at is None

    # 4. ensure_remaining_global_privileged_user ignores accounts whose role is inactive.
    cro_role = await db_session.get(Role, test_user_cro.role_id)
    assert cro_role is not None
    cro_role.is_active = False
    await db_session.commit()

    for require_active in (True, False):
        with pytest.raises(ValidationError, match="Cannot deactivate the last admin/CRO user"):
            await ensure_remaining_global_privileged_user(
                db_session,
                user=admin_loaded,
                detail="Cannot deactivate the last admin/CRO user",
                require_active=require_active,
            )


# ---------------------------------------------------------------------------
# Pass 2 Regression Test: C-A5-15 (ADDeprovisionService._check_user exception sanitization)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc_cls", "raw_secret_message", "expected_reason"),
    [
        (
            DirectoryProviderUnavailableError,
            "httpx.ConnectError: ldaps://secret-ad-host.internal:636 api_key=leak-98765",
            "provider_unavailable",
        ),
        (
            DirectoryProviderError,
            "Malformed Graph payload from internal-proxy.corp: bearer=secret-token-4321",
            "provider_error",
        ),
    ],
)
async def test_c_a5_15_pass2_ad_deprovision_sanitizes_provider_exceptions_in_check_endpoints(
    client_factory,
    db_session: AsyncSession,
    test_user_platform_admin: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
    exc_cls: type[Exception],
    raw_secret_message: str,
    expected_reason: str,
) -> None:
    import app.services.ad_deprovision_service as ad_deprovision_module

    test_user_employee.external_id = f"oid-sanitize-{expected_reason}"
    await db_session.commit()

    logged_warnings: list[dict[str, object]] = []

    def capture_warning(event: str, **kwargs: object) -> None:
        logged_warnings.append({"event": event, **kwargs})

    async def raise_secret_provider_error(self, external_id: str) -> DirectoryUserRead:
        raise exc_cls(raw_secret_message)

    monkeypatch.setattr(ad_deprovision_module.logger, "warning", capture_warning)
    monkeypatch.setattr(
        "app.services.directory_provider_service.DirectoryProviderService.get_user",
        raise_secret_provider_error,
    )

    async with client_factory(user=test_user_platform_admin, settings=_directory_settings()) as client:
        single = await client.post(f"/api/v1/admin/directory/check-user/{test_user_employee.id}")
        assert single.status_code == 200, single.text
        single_body = single.json()
        assert single_body["status"] == "error"
        assert single_body["reason"] == expected_reason
        assert raw_secret_message not in single.text
        assert "secret-" not in single.text
        assert "leak-98765" not in single.text

        batch = await client.post("/api/v1/admin/directory/check-all")
        assert batch.status_code == 200, batch.text
        batch_body = batch.json()
        assert batch_body["errors"] >= 1
        matched = next(item for item in batch_body["results"] if item["user_id"] == test_user_employee.id)
        assert matched["status"] == "error"
        assert matched["reason"] == expected_reason
        assert raw_secret_message not in batch.text
        assert "secret-" not in batch.text
        assert "leak-98765" not in batch.text

    assert len(logged_warnings) >= 2
    assert any(raw_secret_message in str(entry.get("error", "")) for entry in logged_warnings)

