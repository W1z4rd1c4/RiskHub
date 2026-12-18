from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.core.datetime_utils import utc_now
from app.core.policy import SAFE_DIRECTORY_DEFAULT_ROLE_CANDIDATES
from app.core.security import decode_access_token
from app.core.tokens import get_sso_challenge_cookie_name
from app.main import app
from app.models import Role, User
from app.services.sso_token_service import VerifiedIdentity


def _sso_settings(**overrides) -> Settings:
    base = {
        "debug": True,
        "secret_key": "test-secret-key-32-chars-minimum-value",
        "mock_auth_enabled": True,
        "auth_mode": "microsoft_sso",
        "entra_tenant_id": "00000000-0000-0000-0000-000000000000",
        "entra_client_id": "11111111-1111-1111-1111-111111111111",
        "entra_jit_provisioning_enabled": True,
        "auth_sso_allow_email_link": True,
        "cors_origins": ["http://test"],
    }
    base.update(overrides)
    return Settings(**base)


async def _start_sso_challenge(client: AsyncClient, *, return_to: str = "/") -> dict[str, str | int]:
    response = await client.post(
        "/api/v1/auth/sso/start",
        json={"return_to": return_to},
        headers={"Origin": "http://test"},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _exchange_sso_user(
    client: AsyncClient,
    db_session: AsyncSession,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    *,
    external_id: str,
    expires_at: datetime | None = None,
) -> dict[str, object]:
    user.external_id = external_id
    db_session.add(user)
    await db_session.commit()
    challenge = await _start_sso_challenge(client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        identity_kwargs: dict[str, Any] = {
            "external_id": external_id,
            "tenant_id": settings.entra_tenant_id or "",
            "email": user.email,
            "name": user.name,
            "nonce": str(challenge["nonce"]),
        }
        if expires_at is not None:
            identity_kwargs["expires_at"] = expires_at
        return VerifiedIdentity(**identity_kwargs)

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)
    response = await client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assert_access_token_expires_at(
    token_response: dict[str, object],
    *,
    settings: Settings,
    expected: datetime,
) -> None:
    access_token = token_response["access_token"]
    assert isinstance(access_token, str)
    claims = decode_access_token(access_token, settings=settings)
    assert datetime.fromtimestamp(claims["exp"], tz=UTC) == expected


async def _assert_sso_access_token_expiry(
    client_factory,
    db_session: AsyncSession,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    *,
    external_id: str,
    expected: datetime,
    session_expires_at: datetime | None = None,
) -> None:
    settings = _sso_settings(
        access_token_expire_minutes=30,
        platform_admin_access_token_expire_minutes=15,
    )
    async with client_factory(settings=settings) as client:
        token_response = await _exchange_sso_user(
            client,
            db_session,
            user,
            monkeypatch,
            external_id=external_id,
            expires_at=session_expires_at,
        )
    _assert_access_token_expires_at(token_response, settings=settings, expected=expected)


@pytest_asyncio.fixture(scope="function")
async def sso_client(client_factory) -> AsyncClient:
    async with client_factory(settings=_sso_settings) as ac:
        yield ac


@pytest.mark.asyncio
async def test_sso_exchange_success_external_id_match(
    sso_client: AsyncClient, db_session: AsyncSession, test_user: User, monkeypatch
):
    body = await _exchange_sso_user(
        sso_client,
        db_session,
        test_user,
        monkeypatch,
        external_id="oid-123",
    )
    assert "access_token" in body
    assert body["user"]["email"] == test_user.email


@pytest.mark.asyncio
async def test_sso_exchange_issues_ordinary_user_access_token_for_30_minutes(
    client_factory,
    db_session: AsyncSession,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
    frozen_clock,
) -> None:
    await _assert_sso_access_token_expiry(
        client_factory,
        db_session,
        test_user_employee,
        monkeypatch,
        external_id="oid-ordinary-access-lifetime",
        expected=datetime(2026, 5, 7, 12, 30, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_sso_exchange_issues_platform_admin_access_token_for_15_minutes(
    client_factory,
    db_session: AsyncSession,
    test_user_platform_admin: User,
    monkeypatch: pytest.MonkeyPatch,
    frozen_clock,
) -> None:
    await _assert_sso_access_token_expiry(
        client_factory,
        db_session,
        test_user_platform_admin,
        monkeypatch,
        external_id="oid-admin-access-lifetime",
        expected=datetime(2026, 5, 7, 12, 15, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_sso_exchange_issues_cro_access_token_for_ordinary_30_minutes(
    client_factory,
    db_session: AsyncSession,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
    frozen_clock,
) -> None:
    await _assert_sso_access_token_expiry(
        client_factory,
        db_session,
        test_user_cro,
        monkeypatch,
        external_id="oid-cro-access-lifetime",
        expected=datetime(2026, 5, 7, 12, 30, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_sso_exchange_caps_admin_access_token_at_absolute_session_expiry(
    client_factory,
    db_session: AsyncSession,
    test_user_platform_admin: User,
    monkeypatch: pytest.MonkeyPatch,
    frozen_clock,
) -> None:
    absolute_expiry = datetime(2026, 5, 7, 12, 5, tzinfo=UTC)
    await _assert_sso_access_token_expiry(
        client_factory,
        db_session,
        test_user_platform_admin,
        monkeypatch,
        external_id="oid-admin-capped-access-lifetime",
        expected=absolute_expiry,
        session_expires_at=absolute_expiry,
    )


@pytest.mark.asyncio
async def test_sso_start_and_exchange_strict_mode_returns_server_redirect(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-strict-flow"
    db_session.add(test_user)
    await db_session.commit()

    def override_settings_strict():
        return _sso_settings(auth_sso_require_challenge=True)

    app.dependency_overrides[get_settings] = override_settings_strict

    start = await sso_client.post(
        "/api/v1/auth/sso/start",
        json={"return_to": "/risks"},
        headers={"Origin": "http://test"},
    )
    assert start.status_code == 200, start.text
    start_payload = start.json()

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-strict-flow",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=start_payload["nonce"],
            expires_at=utc_now() + timedelta(minutes=10),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    exchange = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": start_payload["state"]},
        headers={"Origin": "http://test"},
    )
    assert exchange.status_code == 200, exchange.text
    assert exchange.json()["post_login_redirect_to"] == "/risks"


@pytest.mark.asyncio
async def test_sso_exchange_strict_mode_rejects_stale_tab_challenge(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-stale-tab"
    db_session.add(test_user)
    await db_session.commit()

    def override_settings_strict():
        return _sso_settings(auth_sso_require_challenge=True)

    app.dependency_overrides[get_settings] = override_settings_strict

    first_start = await sso_client.post(
        "/api/v1/auth/sso/start",
        json={"return_to": "/first"},
        headers={"Origin": "http://test"},
    )
    second_start = await sso_client.post(
        "/api/v1/auth/sso/start",
        json={"return_to": "/second"},
        headers={"Origin": "http://test"},
    )
    first_payload = first_start.json()
    _ = second_start.json()

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-stale-tab",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=first_payload["nonce"],
            expires_at=utc_now() + timedelta(minutes=10),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    exchange = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": first_payload["state"]},
        headers={"Origin": "http://test"},
    )
    assert exchange.status_code == 401, exchange.text
    assert exchange.json()["code"] == "SSO_STATE_MISMATCH"
    set_cookie = exchange.headers.get("set-cookie", "")
    assert f"{get_sso_challenge_cookie_name()}=" in set_cookie
    assert "Max-Age=0" in set_cookie


@pytest.mark.asyncio
async def test_sso_exchange_strict_mode_sanitizes_backslash_return_to(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-sanitized-return-to"
    db_session.add(test_user)
    await db_session.commit()

    def override_settings_strict():
        return _sso_settings(auth_sso_require_challenge=True)

    app.dependency_overrides[get_settings] = override_settings_strict

    start = await sso_client.post(
        "/api/v1/auth/sso/start",
        json={"return_to": "/\\evil.com"},
        headers={"Origin": "http://test"},
    )
    assert start.status_code == 200, start.text
    start_payload = start.json()

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-sanitized-return-to",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=start_payload["nonce"],
            expires_at=utc_now() + timedelta(minutes=10),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    exchange = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": start_payload["state"]},
        headers={"Origin": "http://test"},
    )
    assert exchange.status_code == 200, exchange.text
    assert exchange.json()["post_login_redirect_to"] == "/"


@pytest.mark.asyncio
async def test_sso_exchange_requires_state_field(
    sso_client: AsyncClient,
    test_user: User,
    db_session: AsyncSession,
    monkeypatch,
):
    test_user.external_id = "oid-missing-state"
    db_session.add(test_user)
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-missing-state",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    response = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake"},
        headers={"Origin": "http://test"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_sso_exchange_rejects_missing_challenge_cookie(
    sso_client: AsyncClient,
    test_user: User,
    db_session: AsyncSession,
    monkeypatch,
):
    test_user.external_id = "oid-missing-cookie"
    db_session.add(test_user)
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-missing-cookie",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)
    sso_client.cookies.clear()

    response = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "SSO_CHALLENGE_MISSING"


@pytest.mark.asyncio
async def test_sso_exchange_disabled_in_password_mode(sso_client: AsyncClient):
    def override_settings_password_mode():
        return _sso_settings(auth_mode="password")

    app.dependency_overrides[get_settings] = override_settings_password_mode

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": "server-state"},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 403
    assert res.json()["code"] == "SSO_DISABLED"


@pytest.mark.asyncio
async def test_sso_exchange_links_user_by_email_when_external_id_null(
    sso_client: AsyncClient, db_session: AsyncSession, test_user: User, monkeypatch
):
    assert test_user.external_id is None
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-linked",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 200

    refreshed = (await db_session.execute(select(User).where(User.id == test_user.id))).scalar_one()
    assert refreshed.external_id == "oid-linked"


@pytest.mark.asyncio
async def test_sso_exchange_requires_explicit_link_when_email_linking_disabled(
    sso_client: AsyncClient, db_session: AsyncSession, test_user: User, monkeypatch
):
    assert test_user.external_id is None

    def override_settings_email_link_off():
        return _sso_settings(
            entra_jit_provisioning_enabled=False,
            auth_sso_allow_email_link=False,
        )

    app.dependency_overrides[get_settings] = override_settings_email_link_off
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-link-required",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "SSO_LINK_REQUIRED"


@pytest.mark.asyncio
async def test_sso_exchange_rejects_email_conflict(
    sso_client: AsyncClient, db_session: AsyncSession, test_user: User, monkeypatch
):
    test_user.external_id = "oid-existing"
    db_session.add(test_user)
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-other",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "SSO_IDENTITY_COLLISION"


@pytest.mark.asyncio
async def test_sso_exchange_jit_creates_unknown_user(sso_client: AsyncClient, db_session: AsyncSession, monkeypatch):
    # Seed a safe default role for JIT provisioning (test DB only seeds admin by default).
    db_session.add(
        Role(
            name=SAFE_DIRECTORY_DEFAULT_ROLE_CANDIDATES[0].value,
            display_name="Employee",
            description="Default employee role for SSO JIT tests",
        )
    )
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-unknown",
            tenant_id=settings.entra_tenant_id or "",
            email="Unknown@Example.com",
            name="Unknown",
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 200

    created = (
        await db_session.execute(
            select(User).options(selectinload(User.role)).where(User.email == "unknown@example.com")
        )
    ).scalar_one()
    assert created.hashed_password is None
    assert created.external_id == "oid-unknown"
    assert created.role.name in SAFE_DIRECTORY_DEFAULT_ROLE_CANDIDATES


@pytest.mark.asyncio
async def test_sso_exchange_syncs_linked_user_profile_fields(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-profile-sync"
    test_user.name = "Old Name"
    test_user.email = "old.profile@example.com"
    db_session.add(test_user)
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-profile-sync",
            tenant_id=settings.entra_tenant_id or "",
            email="new.profile@example.com",
            name="New Name",
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 200, res.text

    refreshed = (await db_session.execute(select(User).where(User.id == test_user.id))).scalar_one()
    assert refreshed.email == "new.profile@example.com"
    assert refreshed.name == "New Name"


@pytest.mark.asyncio
async def test_sso_exchange_updates_entra_business_role_from_token_when_present(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-business-role"
    db_session.add(test_user)
    await db_session.commit()

    def override_settings_business_role():
        return _sso_settings(entra_business_role_attribute_name="riskhubBusinessRole")

    app.dependency_overrides[get_settings] = override_settings_business_role
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-business-role",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            business_role="Regional Director",
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["user"]["entra_business_role"] == "Regional Director"

    refreshed = (await db_session.execute(select(User).where(User.id == test_user.id))).scalar_one()
    assert refreshed.entra_business_role == "Regional Director"
    assert refreshed.entra_business_role_last_synced_at is not None


@pytest.mark.asyncio
async def test_sso_exchange_does_not_clear_entra_business_role_when_token_claim_absent(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-business-role-absent"
    test_user.entra_business_role = "Existing Role"
    db_session.add(test_user)
    await db_session.commit()

    def override_settings_business_role():
        return _sso_settings(entra_business_role_attribute_name="riskhubBusinessRole")

    app.dependency_overrides[get_settings] = override_settings_business_role
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-business-role-absent",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            business_role=None,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["user"]["entra_business_role"] == "Existing Role"

    refreshed = (await db_session.execute(select(User).where(User.id == test_user.id))).scalar_one()
    assert refreshed.entra_business_role == "Existing Role"


@pytest.mark.asyncio
async def test_auth_me_includes_entra_business_role_after_sso_login(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-me-business-role"
    db_session.add(test_user)
    await db_session.commit()

    def override_settings_business_role():
        return _sso_settings(entra_business_role_attribute_name="riskhubBusinessRole")

    app.dependency_overrides[get_settings] = override_settings_business_role
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-me-business-role",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            business_role="Claims Manager",
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    login = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert login.status_code == 200, login.text
    access_token = login.json()["access_token"]

    me = await sso_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200, me.text
    assert me.json()["entra_business_role"] == "Claims Manager"


@pytest.mark.asyncio
async def test_sso_exchange_blocks_unknown_user_when_jit_disabled(
    sso_client: AsyncClient, db_session: AsyncSession, monkeypatch
):
    def override_settings_jit_disabled():
        return _sso_settings(entra_jit_provisioning_enabled=False)

    app.dependency_overrides[get_settings] = override_settings_jit_disabled
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-unknown",
            tenant_id=settings.entra_tenant_id or "",
            email="unknown@example.com",
            name="Unknown",
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 403
    assert res.json()["code"] == "SSO_USER_NOT_PROVISIONED"
    set_cookie = res.headers.get("set-cookie", "")
    assert f"{get_sso_challenge_cookie_name()}=" in set_cookie
    assert "Max-Age=0" in set_cookie


@pytest.mark.asyncio
async def test_sso_exchange_blocks_inactive_user(
    sso_client: AsyncClient, db_session: AsyncSession, test_user: User, monkeypatch
):
    test_user.external_id = "oid-inactive"
    test_user.is_active = False
    db_session.add(test_user)
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-inactive",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user.email,
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 403
    assert res.json()["code"] == "USER_INACTIVE"


@pytest.mark.asyncio
async def test_password_login_disabled_in_microsoft_sso_mode(sso_client: AsyncClient):
    res = await sso_client.post("/api/v1/auth/login", json={"email": "admin@test.com", "password": "x"})
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_demo_login_requires_hybrid_dev_mode(sso_client: AsyncClient, test_user: User):
    by_id = await sso_client.post(f"/api/v1/auth/demo-login/{test_user.id}")
    assert by_id.status_code == 404

    by_email = await sso_client.post("/api/v1/auth/demo-login", json={"email": test_user.email})
    assert by_email.status_code == 404


@pytest.mark.asyncio
async def test_demo_login_by_email_succeeds_in_hybrid_dev_mode(sso_client: AsyncClient, test_user: User):
    def override_settings_hybrid_mode():
        return Settings(
            debug=True,
            secret_key="test-secret-key-32-chars-minimum-value",
            mock_auth_enabled=True,
            auth_mode="hybrid_dev",
        )

    app.dependency_overrides[get_settings] = override_settings_hybrid_mode

    res = await sso_client.post("/api/v1/auth/demo-login", json={"email": test_user.email})
    assert res.status_code == 200, res.text
    assert res.json()["user"]["email"] == test_user.email


@pytest.mark.asyncio
async def test_demo_login_by_email_returns_404_for_unknown_user(sso_client: AsyncClient):
    def override_settings_hybrid_mode():
        return Settings(
            debug=True,
            secret_key="test-secret-key-32-chars-minimum-value",
            mock_auth_enabled=True,
            auth_mode="hybrid_dev",
        )

    app.dependency_overrides[get_settings] = override_settings_hybrid_mode

    res = await sso_client.post("/api/v1/auth/demo-login", json={"email": "missing@test.com"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_sso_exchange_rejects_missing_or_disallowed_origin(sso_client: AsyncClient):
    missing = await sso_client.post("/api/v1/auth/sso/exchange", json={"id_token": "fake", "state": "s"})
    assert missing.status_code == 403

    disallowed = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": "s"},
        headers={"Origin": "https://evil.example"},
    )
    assert disallowed.status_code == 403


@pytest.mark.asyncio
async def test_sso_exchange_validates_challenge_cookie_before_verifying_id_token(
    sso_client: AsyncClient,
    monkeypatch,
):
    verifier_called = False

    async def fail_if_called(*, id_token: str, settings: Settings):
        nonlocal verifier_called
        verifier_called = True
        raise AssertionError("JWKS/token verifier must not run without a valid challenge cookie")

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", fail_if_called)
    sso_client.cookies.clear()

    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": "bogus"},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 401
    assert res.json()["code"] == "SSO_CHALLENGE_MISSING"
    assert verifier_called is False


@pytest.mark.asyncio
async def test_sso_challenge_store_error_returns_503(sso_client: AsyncClient):
    class FailingStore:
        async def store(self, challenge):
            raise OSError("redis down")

        async def delete(self, challenge_id: str):
            raise OSError("redis down")

        async def consume(self, challenge_id: str):
            raise OSError("redis down")

    previous_store = getattr(app.state, "sso_challenge_store", None)
    app.state.sso_challenge_store = FailingStore()
    try:
        start_res = await sso_client.post(
            "/api/v1/auth/sso/start",
            json={"return_to": "/"},
            headers={"Origin": "http://test"},
        )
        assert start_res.status_code == 503
        assert start_res.json()["code"] == "SSO_CHALLENGE_UNAVAILABLE"

        sso_client.cookies.set(get_sso_challenge_cookie_name(), "some-challenge")
        exch_res = await sso_client.post(
            "/api/v1/auth/sso/exchange",
            json={"id_token": "fake", "state": "state"},
            headers={"Origin": "http://test"},
        )
        assert exch_res.status_code == 503
        assert exch_res.json()["code"] == "SSO_CHALLENGE_UNAVAILABLE"
    finally:
        app.state.sso_challenge_store = previous_store


@pytest.mark.asyncio
async def test_sso_exchange_rolls_back_partial_profile_mutation_on_email_collision(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch,
):
    user_id = test_user.id
    test_user.external_id = "oid-partial-rollback"
    test_user.name = "Original Name"
    db_session.add(test_user)
    await db_session.commit()
    challenge = await _start_sso_challenge(sso_client)

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-partial-rollback",
            tenant_id=settings.entra_tenant_id or "",
            email=test_user_employee.email,
            name="Should Not Persist",
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)
    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 409
    assert res.json()["code"] == "SSO_IDENTITY_COLLISION"

    refreshed = (
        await db_session.execute(select(User).where(User.id == user_id).execution_options(populate_existing=True))
    ).scalar_one()
    assert refreshed.name == "Original Name"


@pytest.mark.asyncio
async def test_sso_exchange_sanitizes_tab_return_to_and_invalidates_prior_sessions_on_email_change(
    sso_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch,
):
    test_user.external_id = "oid-tab-and-email-change"
    test_user.email = "before.sso@example.com"
    initial_version = test_user.token_version
    db_session.add(test_user)
    await db_session.commit()

    challenge = await _start_sso_challenge(sso_client, return_to="/\t/evil.com")

    async def stub_verify_entra_id_token(*, id_token: str, settings: Settings):
        return VerifiedIdentity(
            external_id="oid-tab-and-email-change",
            tenant_id=settings.entra_tenant_id or "",
            email="after.sso@example.com",
            name=test_user.name,
            nonce=str(challenge["nonce"]),
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", stub_verify_entra_id_token)
    res = await sso_client.post(
        "/api/v1/auth/sso/exchange",
        json={"id_token": "fake", "state": challenge["state"]},
        headers={"Origin": "http://test"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["post_login_redirect_to"] == "/"

    refreshed = (
        await db_session.execute(select(User).where(User.id == test_user.id).execution_options(populate_existing=True))
    ).scalar_one()
    assert refreshed.email == "after.sso@example.com"
    assert refreshed.token_version > initial_version
    # New access token must work with the incremented token_version.
    me = await sso_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {res.json()['access_token']}"},
    )
    assert me.status_code == 200, me.text
