"""Public regressions for identity delivery group 1 (#193--#196)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core import production_contract
from app.core.config import Settings
from app.core.security import create_access_token, get_password_hash
from app.models import RefreshToken, User
from app.models.user import AccessScope
from app.schemas.directory import DirectoryUserRead
from app.services.directory_provider_service import DirectoryProviderService

TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def identity_settings(**overrides) -> Settings:
    values = dict(
        debug=True,
        mock_auth_enabled=False,
        auth_mode="microsoft_sso",
        directory_provider="graph",
        entra_tenant_id=TENANT,
        entra_client_id=CLIENT,
        entra_client_secret="test-credential-not-for-deployment",
        cors_origins=["http://test"],
        refresh_token_migration_grace=False,
        access_token_expire_minutes=30,
        platform_admin_access_token_expire_minutes=15,
    )
    values.update(overrides)
    return Settings(**values)


def write_native_security_files(directory, *, approvers: int = 2) -> dict[str, str]:
    """Owner-only native security files in their documented formats (ADR-019)."""
    import base64
    import json
    import secrets

    directory.mkdir(parents=True, exist_ok=True)
    payloads = {
        "local_auth_keyring": json.dumps(
            {
                "version": 1,
                "purposes": {
                    purpose: {
                        "active": "v1",
                        "keys": {"v1": base64.b64encode(secrets.token_bytes(32)).decode()},
                    }
                    for purpose in ("delivery", "totp", "action")
                },
            }
        ),
        "local_recovery_approvers": json.dumps(
            {
                "version": 1,
                "approvers": [
                    {
                        "id": f"approver-{index}",
                        "name": f"Recovery approver {index}",
                        "public_key": base64.b64encode(secrets.token_bytes(32)).decode(),
                    }
                    for index in range(approvers)
                ],
            }
        ),
        "local_smtp_password": "test-mail-credential-not-for-deployment\n",
    }
    paths = {}
    for name, payload in payloads.items():
        path = directory / name
        path.write_text(payload)
        path.chmod(0o600)
        paths[name] = str(path)
    return paths


def secure_native_settings(tmp_path, **overrides) -> Settings:
    """The complete secure native production profile from ADR-019 section 4."""
    files = write_native_security_files(tmp_path / "native-secrets")
    values = dict(
        debug=False,
        secret_key="test-secret-for-production-mode-123456",
        mock_auth_enabled=False,
        auth_mode="password",
        directory_provider="none",
        local_mfa_policy="required",
        public_url="https://riskhub.example.com",
        cors_origins=["https://riskhub.example.com"],
        allowed_hosts=["riskhub.example.com"],
        redis_url="redis://:redis-test@redis.example.com:6379/0",
        local_auth_keyring_file=files["local_auth_keyring"],
        local_recovery_approvers_file=files["local_recovery_approvers"],
        local_smtp_host="smtp.example.com",
        local_smtp_port=587,
        local_smtp_security="starttls",
        local_smtp_sender="riskhub@example.com",
        local_smtp_username="riskhub",
        local_smtp_password_file=files["local_smtp_password"],
        local_kdf_memory_budget_mib=1024,
        refresh_token_migration_grace=False,
        access_token_expire_minutes=30,
        platform_admin_access_token_expire_minutes=15,
    )
    values.update(overrides)
    return Settings(**values)


@pytest.mark.parametrize("policy", ["required", "optional"])
def test_complete_secure_native_profile_is_release_admitted(tmp_path, policy):
    settings = secure_native_settings(tmp_path, local_mfa_policy=policy)
    profile = production_contract.resolve_identity_profile(settings)
    assert (profile.auth_mode, profile.directory_provider) == ("password", "none")
    assert production_contract.native_secure_profile_violations(settings, api_workers=4) == ()
    production_contract.enforce_identity_release_admission(profile, settings, api_workers=4)


def test_entra_release_admission_is_unchanged():
    settings = identity_settings()
    profile = production_contract.resolve_identity_profile(settings)
    production_contract.enforce_identity_release_admission(profile, settings)


def _break_native_file(path: str, payload: str) -> None:
    from pathlib import Path

    Path(path).write_text(payload)


@pytest.mark.parametrize(
    ("variant", "fragment"),
    [
        ({"public_url": None}, "PUBLIC_URL"),
        ({"public_url": "http://riskhub.example.com"}, "PUBLIC_URL"),
        ({"public_url": "https://riskhub.example.com/app"}, "PUBLIC_URL"),
        ({"cors_origins": ["https://other.example.com"]}, "CORS_ORIGINS"),
        ({"allowed_hosts": ["other.example.com"]}, "ALLOWED_HOSTS"),
        ({"redis_url": None}, "REDIS_URL"),
        ({"local_auth_keyring_file": None}, "LOCAL_AUTH_KEYRING_FILE"),
        ({"local_auth_keyring_file": "/missing/native/keyring"}, "LOCAL_AUTH_KEYRING_FILE"),
        ({"local_recovery_approvers_file": None}, "LOCAL_RECOVERY_APPROVERS_FILE"),
        ({"local_smtp_host": None}, "LOCAL_SMTP_HOST"),
        ({"local_smtp_sender": None}, "LOCAL_SMTP_SENDER"),
        ({"local_smtp_sender": "not-an-address"}, "LOCAL_SMTP_SENDER"),
        ({"local_smtp_username": None}, "LOCAL_SMTP_USERNAME"),
        ({"local_smtp_password_file": None}, "LOCAL_SMTP_PASSWORD_FILE"),
        ({"local_smtp_ca_file": "/missing/native/ca.pem"}, "LOCAL_SMTP_CA_FILE"),
        ({"local_password_blocklist_file": "/missing/native/blocklist"}, "LOCAL_PASSWORD_BLOCKLIST_FILE"),
        ({"local_kdf_memory_budget_mib": 256}, "LOCAL_KDF_MEMORY_BUDGET_MIB"),
    ],
)
def test_incomplete_native_profile_is_refused_with_named_diagnostic(tmp_path, variant, fragment):
    settings = secure_native_settings(tmp_path, **variant)
    profile = production_contract.resolve_identity_profile(settings)
    with pytest.raises(RuntimeError, match=fragment) as refused:
        production_contract.enforce_identity_release_admission(profile, settings, api_workers=4)
    assert "test-mail-credential" not in str(refused.value)


@pytest.mark.parametrize(
    ("name", "payload", "fragment"),
    [
        ("local_auth_keyring", "{}", "LOCAL_AUTH_KEYRING_FILE"),
        ("local_recovery_approvers", '{"version": 1, "approvers": []}', "LOCAL_RECOVERY_APPROVERS_FILE"),
        ("local_smtp_password", "CHANGE_ME_LOCAL_SMTP_PASSWORD\n", "LOCAL_SMTP_PASSWORD_FILE"),
    ],
)
def test_unusable_native_security_files_are_refused(tmp_path, name, payload, fragment):
    settings = secure_native_settings(tmp_path)
    _break_native_file(str(tmp_path / "native-secrets" / name), payload)
    profile = production_contract.resolve_identity_profile(settings)
    with pytest.raises(RuntimeError, match=fragment):
        production_contract.enforce_identity_release_admission(profile, settings, api_workers=4)


def test_world_readable_native_keyring_is_refused(tmp_path):
    settings = secure_native_settings(tmp_path)
    (tmp_path / "native-secrets" / "local_auth_keyring").chmod(0o644)
    profile = production_contract.resolve_identity_profile(settings)
    with pytest.raises(RuntimeError, match="LOCAL_AUTH_KEYRING_FILE"):
        production_contract.enforce_identity_release_admission(profile, settings, api_workers=4)


# R1-P1: the startup layer of ADR-019 section 3 covers every Entra-owned key, derived
# from the single IDENTITY_METHOD_CONFIG_KEYS source; adding a key extends this matrix.
_FOREIGN_SENTINEL = "foreign-sentinel-Zq9x7Hk2"
_ENTRA_METHOD_KEYS = production_contract.IDENTITY_METHOD_CONFIG_KEYS["entra"]


def _entra_setting_value(key: str, directory) -> str:
    """A valid environment value of the field's type; text values carry a sentinel."""
    field = production_contract.identity_setting_field(Settings.model_fields, key)
    assert field is not None
    annotation = Settings.model_fields[field].annotation
    if key.endswith("_FILE"):
        path = directory / key.lower()
        path.write_text(_FOREIGN_SENTINEL + "\n")
        path.chmod(0o600)
        return str(path)
    if annotation is bool:  # the harmless default still counts as configured
        return str(Settings.model_fields[field].default).lower()
    if annotation is int:
        return "61"
    if annotation is float:
        return "5.5"
    if annotation == list[str]:
        return f'["{_FOREIGN_SENTINEL}.example.com"]'
    return _FOREIGN_SENTINEL


@pytest.mark.parametrize("key", _ENTRA_METHOD_KEYS)
def test_every_entra_method_key_maps_to_a_settings_field(key):
    assert production_contract.identity_setting_field(Settings.model_fields, key), (
        f"{key} has no Settings field, so a native runtime would silently ignore it"
    )


def test_every_entra_settings_field_is_an_entra_method_key():
    covered = {production_contract.identity_setting_field(Settings.model_fields, key) for key in _ENTRA_METHOD_KEYS}
    entra_fields = {
        name
        for name in Settings.model_fields
        if name.startswith(("entra_", "auth_sso_", "graph_")) or name.endswith("_external_id")
    }
    assert entra_fields <= covered, sorted(entra_fields - covered)


@pytest.mark.parametrize("key", _ENTRA_METHOD_KEYS)
def test_native_runtime_refuses_every_entra_setting_by_name(tmp_path, monkeypatch, key):
    from app.main import validate_settings_for_runtime

    monkeypatch.setenv("API_WORKERS", "4")
    monkeypatch.setenv(key, _entra_setting_value(key, tmp_path))
    settings = secure_native_settings(
        tmp_path,
        database_url="postgresql+asyncpg://riskhub:tests@prod-db:5432/riskhub",
        trusted_proxies=["127.0.0.1", "::1"],
    )
    with pytest.raises(RuntimeError, match=f"ENTRA configuration must be unset.*{key}") as refused:
        validate_settings_for_runtime(settings)
    assert _FOREIGN_SENTINEL not in str(refused.value)
    assert "test-mail-credential" not in str(refused.value)


def _entra_text_keys() -> list[str]:
    keys = []
    for key in _ENTRA_METHOD_KEYS:
        field = Settings.model_fields.get(production_contract.identity_setting_field(Settings.model_fields, key) or "")
        if field is not None and field.annotation == str | None and not key.endswith("_FILE"):
            keys.append(key)
    return keys


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
@pytest.mark.parametrize("key", _entra_text_keys())
def test_native_runtime_treats_empty_entra_text_settings_as_unset(tmp_path, monkeypatch, key, blank):
    monkeypatch.setenv(key, blank)
    settings = secure_native_settings(tmp_path)
    profile = production_contract.resolve_identity_profile(settings)
    production_contract.enforce_identity_release_admission(profile, settings, api_workers=4)


# R2P-6: "An empty value is treated as unset" (ADR-019 section 3) holds in both
# directions; an Entra runtime ignores blank native text settings.
def _native_text_fields() -> list[str]:
    return [
        name
        for name in production_contract._NATIVE_SETTING_FIELDS
        if Settings.model_fields[name].annotation == str | None
    ]


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
@pytest.mark.parametrize("field", _native_text_fields())
def test_entra_runtime_treats_empty_native_text_settings_as_unset(field, blank):
    settings = identity_settings(**{field: blank})
    assert field in settings.model_fields_set
    assert production_contract.resolve_identity_profile(settings).auth_mode == "microsoft_sso"


@pytest.mark.parametrize("field", _native_text_fields())
def test_entra_runtime_still_refuses_populated_native_text_settings(field):
    with pytest.raises(ValueError, match=field.upper()):
        production_contract.resolve_identity_profile(identity_settings(**{field: _FOREIGN_SENTINEL}))


@pytest.mark.parametrize("blank", ["", "   "])
def test_render_and_startup_share_the_blank_is_unset_rule(blank):
    for method, other in (("entra", "custom"), ("custom", "entra")):
        config = {key: blank for key in production_contract.IDENTITY_METHOD_CONFIG_KEYS[other]}
        assert production_contract.foreign_identity_method_inputs(method, config) == ()


# R1-P2: blank or malformed required values are unset (ADR-019 section 3); the
# shared security-state backend must be a Redis URL.
@pytest.mark.parametrize(
    ("variant", "fragment"),
    [
        ({"redis_url": "   "}, "REDIS_URL"),
        ({"redis_url": "memory://"}, "REDIS_URL"),
        ({"redis_url": "memory://redis.example.com:6379/0"}, "REDIS_URL"),  # a host but not Redis
        ({"redis_url": "redis.example.com:6379/0"}, "REDIS_URL"),
        ({"redis_url": "x"}, "REDIS_URL"),
        ({"redis_url": "redis://"}, "REDIS_URL"),
        ({"redis_url": f"https://:{_FOREIGN_SENTINEL}@redis.example.com:6379/0"}, "REDIS_URL"),
        ({"redis_url": " redis://redis.example.com:6379/0"}, "REDIS_URL"),
        ({"local_smtp_host": ""}, "LOCAL_SMTP_HOST"),
        ({"local_smtp_host": "   "}, "LOCAL_SMTP_HOST"),
        ({"local_smtp_host": "smtp example.com"}, "LOCAL_SMTP_HOST"),
        ({"local_smtp_username": ""}, "LOCAL_SMTP_USERNAME"),
        ({"local_smtp_username": "   "}, "LOCAL_SMTP_USERNAME"),
        ({"local_smtp_sender": "   "}, "LOCAL_SMTP_SENDER"),
        ({"public_url": "   "}, "PUBLIC_URL"),
        ({"local_auth_keyring_file": "   "}, "LOCAL_AUTH_KEYRING_FILE"),
        ({"local_recovery_approvers_file": "   "}, "LOCAL_RECOVERY_APPROVERS_FILE"),
        ({"local_smtp_password_file": "   "}, "LOCAL_SMTP_PASSWORD_FILE"),
    ],
)
def test_blank_or_malformed_native_values_are_refused(tmp_path, variant, fragment):
    settings = secure_native_settings(tmp_path, **variant)
    profile = production_contract.resolve_identity_profile(settings)
    with pytest.raises(RuntimeError, match=fragment) as refused:
        production_contract.enforce_identity_release_admission(profile, settings, api_workers=4)
    assert _FOREIGN_SENTINEL not in str(refused.value)
    assert "redis-test" not in str(refused.value)


@pytest.mark.parametrize(
    "redis_url", ["redis://:redis-test@redis.example.com:6379/0", "rediss://:redis-test@redis.example.com:6380/0"]
)
def test_native_profile_accepts_redis_and_tls_redis_urls(tmp_path, redis_url):
    settings = secure_native_settings(tmp_path, redis_url=redis_url)
    assert production_contract.native_secure_profile_violations(settings, api_workers=4) == ()


# R2P-7: the port must be numeric and in 1..65535; host, username and sender must
# not hide format, control, separator or non-ASCII space characters.
@pytest.mark.parametrize(
    "redis_url",
    [
        "redis://redis.example.com:99999/0",
        "redis://redis.example.com:abc/0",
        "redis://redis.example.com:0/0",
        "redis://redis.example.com:-1/0",
        "redis://:a#b@redis.example.com:6379/0",
        "redis://redis.example.com​:6379/0",
    ],
)
def test_redis_url_with_invalid_port_or_unencoded_userinfo_is_refused(tmp_path, redis_url):
    assert not production_contract.valid_redis_url(redis_url)
    settings = secure_native_settings(tmp_path, redis_url=redis_url)
    assert any(
        message.startswith("REDIS_URL")
        for message in production_contract.native_secure_profile_violations(settings, api_workers=4)
    )


@pytest.mark.parametrize("password", ["a#b", "pw/x?y", "p w", "pw@x:y", "%41", "pä​ss"])
def test_percent_encoded_redis_password_is_accepted_and_decoded_by_redis_py(tmp_path, password):
    from urllib.parse import quote

    from redis.connection import parse_url

    url = f"redis://:{quote(password, safe='')}@redis:6379/0"
    assert production_contract.valid_redis_url(url)
    assert parse_url(url)["password"] == password
    settings = secure_native_settings(tmp_path, redis_url=url)
    assert production_contract.native_secure_profile_violations(settings, api_workers=4) == ()


_INVISIBLE = ("​", "­", "﻿", " ", " ", " ", "　", "\x7f", "\x00")


@pytest.mark.parametrize("character", _INVISIBLE)
@pytest.mark.parametrize(
    ("field", "valid", "fragment"),
    [
        ("local_smtp_host", "smtp.example.com", "LOCAL_SMTP_HOST"),
        ("local_smtp_username", "riskhub", "LOCAL_SMTP_USERNAME"),
        ("local_smtp_sender", "riskhub@example.com", "LOCAL_SMTP_SENDER"),
    ],
)
def test_native_text_with_invisible_characters_is_refused(tmp_path, field, valid, fragment, character):
    for value in (character, valid + character, character + valid, valid[:3] + character + valid[3:]):
        settings = secure_native_settings(tmp_path, **{field: value})
        violations = production_contract.native_secure_profile_violations(settings, api_workers=4)
        assert any(message.startswith(fragment) for message in violations), (field, repr(value))


# R1-O1: LOCAL_MFA_POLICY is a Literal in Settings; the admission check stays as
# defense in depth for unvalidated objects and the dependency-free deploy adapter.
def test_unvalidated_mfa_policy_is_refused_by_admission(tmp_path):
    settings = secure_native_settings(tmp_path).model_copy(update={"local_mfa_policy": "disabled"})
    assert "LOCAL_MFA_POLICY must be required or optional" in production_contract.native_secure_profile_violations(
        settings, api_workers=4
    )
    adapter = production_contract.NativeSecureProfileInputs(
        **{
            name: getattr(settings, name)
            for name in production_contract.NativeSecureProfileInputs.__dataclass_fields__
            if name not in {"cors_origins", "allowed_hosts"}
        },
        cors_origins=tuple(settings.cors_origins),
        allowed_hosts=tuple(settings.allowed_hosts),
    )
    assert "LOCAL_MFA_POLICY must be required or optional" in production_contract.native_secure_profile_violations(
        adapter, api_workers=4
    )


# R1-O2: the sender is one bare addr-spec, judged like the app's EmailStr delivery check.
_VALID_SENDERS = ("riskhub@example.com", "security.ops+mfa@mail.example.co.uk")
_INVALID_SENDERS = (
    "a@b@c",
    "a@",
    "@example.com",
    "a b@example.com",
    "r..x@example.com",
    ".r@example.com",
    "r@example.com.",
    "r@-example.com",
    "r@exa_mple.com",
    '"q"@example.com',
    "r@[192.0.2.1]",
    "r@example",
    "user@example.123",  # numeric top-level label
)


@pytest.mark.parametrize("sender", _VALID_SENDERS)
def test_native_sender_accepts_a_single_addr_spec(tmp_path, sender):
    from pydantic import EmailStr, TypeAdapter

    TypeAdapter(EmailStr).validate_python(sender)
    settings = secure_native_settings(tmp_path, local_smtp_sender=sender)
    assert production_contract.native_secure_profile_violations(settings, api_workers=4) == ()


@pytest.mark.parametrize("sender", [*_INVALID_SENDERS, "RiskHub <riskhub@example.com>"])
def test_native_sender_refuses_anything_but_a_single_addr_spec(tmp_path, sender):
    from pydantic import EmailStr, TypeAdapter, ValidationError

    if sender in _INVALID_SENDERS:
        with pytest.raises(ValidationError):
            TypeAdapter(EmailStr).validate_python(sender)
    settings = secure_native_settings(tmp_path, local_smtp_sender=sender)
    assert "LOCAL_SMTP_SENDER must be a valid sender address" in (
        production_contract.native_secure_profile_violations(settings, api_workers=4)
    )


@pytest.mark.parametrize(
    "payload",
    ["changeme\n", "CHANGEME\n", "  ChangeMe  \n", "secret\n", "change_me_local_smtp_password\n", "CHANGE_ME\n"],
)
def test_placeholder_smtp_passwords_are_refused(tmp_path, payload):
    settings = secure_native_settings(tmp_path)
    _break_native_file(str(tmp_path / "native-secrets" / "local_smtp_password"), payload)
    violations = production_contract.native_secure_profile_violations(settings, api_workers=4)
    assert "LOCAL_SMTP_PASSWORD_FILE must be a populated owner-only file" in violations
    assert not any(payload.strip().lower() in message.lower() for message in violations)


# R2P-7: a BOM, format characters or compatibility forms do not hide a placeholder,
# and every entry of the single known-weak list is refused.
@pytest.mark.parametrize(
    "payload",
    [
        "﻿CHANGE_ME_LOCAL_SMTP_PASSWORD\n",
        "﻿changeme\r\n",
        "CHANGE­ME\n",
        "CHANGE​_ME_LOCAL_SMTP_PASSWORD\n",
        "ＣＨＡＮＧＥＭＥ\n",
        "​\n",
        "﻿\n",
        "PASSWORD\n",
        *(f"{weak}\n" for weak in sorted(production_contract.KNOWN_WEAK_SECRET_KEYS)),
    ],
)
def test_disguised_or_weak_smtp_passwords_are_refused(tmp_path, payload):
    settings = secure_native_settings(tmp_path)
    _break_native_file(str(tmp_path / "native-secrets" / "local_smtp_password"), payload)
    assert "LOCAL_SMTP_PASSWORD_FILE must be a populated owner-only file" in (
        production_contract.native_secure_profile_violations(settings, api_workers=4)
    )


@pytest.mark.parametrize(
    "native_setting",
    [
        {"local_mfa_policy": "optional"},
        {"local_auth_keyring_file": "/etc/riskhub/secrets/local_auth_keyring"},
        {"local_recovery_approvers_file": "/etc/riskhub/secrets/local_recovery_approvers"},
        {"local_smtp_host": "smtp.example.com"},
        {"local_smtp_password_file": "/etc/riskhub/secrets/local_smtp_password"},
        {"local_password_blocklist_file": "/etc/riskhub/secrets/local_password_blocklist"},
        {"local_kdf_memory_budget_mib": 2048},
    ],
)
def test_entra_method_refuses_native_configuration(native_setting):
    (name,) = native_setting
    with pytest.raises(ValueError, match=name.upper()):
        production_contract.resolve_identity_profile(identity_settings(**native_setting))


@pytest.mark.parametrize(
    "overrides",
    [
        {"directory_provider": "ad_emulator"},
        {"directory_provider": "auto"},
        {"auth_mode": "hybrid_dev"},
        {"mock_auth_enabled": True},
        {"entra_tenant_id": None},
        {"entra_client_id": None},
        {"entra_client_secret": None},
    ],
)
def test_production_profile_rejects_invalid_combinations(overrides):
    with pytest.raises(ValueError):
        production_contract.resolve_identity_profile(identity_settings(**overrides))


@pytest.mark.asyncio
async def test_password_change_invalidates_retained_access_and_refresh(
    db_session,
    client_factory,
    test_user,
    test_user_employee,
):
    employee = test_user_employee
    employee.hashed_password = get_password_hash("Old local password 123")
    await db_session.commit()
    settings = identity_settings(auth_mode="password", mock_auth_enabled=True)
    async with client_factory(settings=settings) as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": employee.email,
                "password": "Old local password 123",
            },
            headers={"Origin": "http://test"},
        )
        assert login.status_code == 200
        old_access = login.json()["access_token"]
        old_refresh = client.cookies.get("riskhub_refresh_token")
        csrf = client.cookies.get("riskhub_csrf_token")
        version = employee.token_version
        changed = await client.patch(
            f"/api/v1/users/{employee.id}",
            json={"password": "Replacement local password 123"},
            headers={"X-Mock-User-Id": str(test_user.id)},
        )
        assert changed.status_code == 200, changed.text
        old_me = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"}
        )
        assert old_me.status_code == 401
        refresh = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": "http://test",
                "X-CSRF-Token": str(csrf),
                "Cookie": f"riskhub_refresh_token={old_refresh}; riskhub_csrf_token={csrf}",
            },
        )
        assert refresh.status_code == 401
        await db_session.refresh(employee)
        assert employee.token_version == version + 1
        active = (
            (
                await db_session.execute(
                    select(RefreshToken).where(
                        RefreshToken.user_id == employee.id,
                        RefreshToken.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert not active


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ["users", "access/users"])
async def test_manual_deactivate_reactivate_cannot_revive_bearer(
    db_session,
    client_factory,
    test_user,
    test_user_employee,
    adapter,
):
    employee = test_user_employee
    settings = identity_settings(mock_auth_enabled=True)
    old = create_access_token(
        {"user_id": employee.id, "token_version": employee.token_version},
        settings=settings,
    )
    version = employee.token_version
    async with client_factory(settings=settings) as client:
        for active in (False, True):
            response = await client.patch(
                f"/api/v1/{adapter}/{employee.id}",
                json={"is_active": active},
                headers={"X-Mock-User-Id": str(test_user.id)},
            )
            assert response.status_code == 200, response.text
        result = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {old}"}
        )
        assert result.status_code == 401
        await db_session.refresh(employee)
        assert employee.token_version > version


@pytest.mark.asyncio
async def test_local_suspension_survives_directory_disable_then_reenable(
    db_session,
    client_factory,
    test_user,
    test_user_employee,
    monkeypatch,
):
    employee = test_user_employee
    employee.external_id = "11111111-0000-4000-8000-000000000001"
    await db_session.commit()

    def remote(enabled):
        return DirectoryUserRead(
            external_id=employee.external_id,
            display_name=employee.name,
            email=employee.email,
            user_principal_name=employee.email,
            account_enabled=enabled,
            source="graph",
        )

    monkeypatch.setattr(
        DirectoryProviderService,
        "get_user",
        AsyncMock(side_effect=[remote(False), remote(True)]),
    )
    async with client_factory(
        user=test_user, settings=identity_settings(mock_auth_enabled=True)
    ) as client:
        suspended = await client.patch(
            f"/api/v1/users/{employee.id}", json={"is_active": False}
        )
        assert suspended.status_code == 200
        for _ in range(2):
            check = await client.post(
                f"/api/v1/admin/directory/check-user/{employee.id}"
            )
            assert check.status_code == 200, check.text
        await db_session.refresh(employee)
        assert employee.is_active is False
        assert employee.local_suspended is True
        assert employee.directory_sync_status == "active"


@pytest.mark.asyncio
async def test_last_global_platform_admin_is_not_replaced_by_a_cro(
    db_session,
    client_factory,
    test_user,
    test_user_cro,
):
    actor = User(
        email="second-admin@example.com",
        name="Second administrator",
        role_id=test_user.role_id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(actor)
    await db_session.commit()
    async with client_factory(
        user=actor, settings=identity_settings(mock_auth_enabled=True)
    ) as client:
        result = await client.patch(
            f"/api/v1/users/{test_user.id}", json={"is_active": False}
        )
        assert result.status_code == 409, result.text
        await db_session.refresh(test_user)
        assert test_user.is_active is True


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [None, False, "0"])
async def test_production_bearer_requires_strict_version(
    client_factory, test_user, version
):
    settings = identity_settings(debug=False)
    claims = {"user_id": test_user.id}
    if version is not None:
        claims["token_version"] = version
    token = create_access_token(claims, settings=settings)
    async with client_factory(settings=settings) as client:
        result = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
        )
        assert result.status_code == 401


@pytest.mark.asyncio
async def test_installation_binding_requires_explicit_establishment(db_session):
    from app.services.identity_installation import (
        IdentityBindingError,
        validate_installation_binding,
    )

    with pytest.raises(IdentityBindingError, match="unbound"):
        await validate_installation_binding(db_session, settings=identity_settings())


@pytest.mark.asyncio
async def test_installation_binding_is_idempotent_and_rejects_tenant_drift(db_session):
    from app.models import InstallationIdentity
    from app.services.identity_installation import (
        IdentityBindingError,
        establish_installation_binding,
        validate_installation_binding,
    )

    settings = identity_settings()
    created = await establish_installation_binding(
        db_session, settings=settings, source="pytest-initialization"
    )
    installation_id = created.installation_id
    repeated = await establish_installation_binding(
        db_session, settings=settings, source="pytest-repeat"
    )
    assert repeated.installation_id == installation_id
    await validate_installation_binding(db_session, settings=settings)
    with pytest.raises(IdentityBindingError, match="tenant"):
        await validate_installation_binding(
            db_session,
            settings=identity_settings(
                entra_tenant_id="99999999-2222-4333-8444-555555555555"
            ),
        )
    assert (
        await db_session.execute(select(InstallationIdentity))
    ).scalars().one().installation_id == installation_id


@pytest.mark.asyncio
async def test_local_binding_refuses_populated_database(db_session, test_user):
    from app.services.identity_installation import (
        IdentityBindingError,
        establish_installation_binding,
    )

    settings = identity_settings(
        auth_mode="password",
        directory_provider="none",
        entra_tenant_id=None,
        entra_client_id=None,
        entra_client_secret=None,
    )
    with pytest.raises(IdentityBindingError, match="populated"):
        await establish_installation_binding(
            db_session, settings=settings, source="pytest-unsafe"
        )


@pytest.mark.asyncio
async def test_binding_dry_run_does_not_write(db_session):
    from app.models import InstallationIdentity
    from app.services.identity_installation import establish_installation_binding

    await establish_installation_binding(
        db_session, settings=identity_settings(), source="pytest", dry_run=True
    )
    assert not (await db_session.execute(select(InstallationIdentity))).scalars().all()


@pytest.mark.asyncio
async def test_access_change_revokes_once_but_noop_and_display_edit_do_not(
    db_session,
    client_factory,
    test_user,
    test_user_employee,
    test_user_cro,
):
    employee = test_user_employee
    settings = identity_settings(mock_auth_enabled=True)
    token = create_access_token(
        {"user_id": employee.id, "token_version": employee.token_version},
        settings=settings,
    )
    initial_version = employee.token_version
    async with client_factory(settings=settings) as client:
        for _ in range(2):
            result = await client.patch(
                f"/api/v1/access/users/{employee.id}",
                json={"access_scope": "global"},
                headers={"X-Mock-User-Id": str(test_user_cro.id)},
            )
            assert result.status_code == 200, result.text
        result = await client.patch(
            f"/api/v1/users/{employee.id}",
            json={"name": "Changed display name"},
            headers={"X-Mock-User-Id": str(test_user.id)},
        )
        assert result.status_code == 200
        assert (
            await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
            )
        ).status_code == 401
    await db_session.refresh(employee)
    assert employee.token_version == initial_version + 1


@pytest.mark.asyncio
async def test_break_glass_cannot_clear_local_suspension(
    db_session, client_factory, test_user, test_user_employee
):
    user = test_user_employee
    user.external_id = "11111111-0000-4000-8000-000000000001"
    user.local_suspended = True
    user.is_active = False
    user.deprovision_reason = "directory_disabled"
    await db_session.commit()
    async with client_factory(user=test_user) as client:
        result = await client.post(
            f"/api/v1/admin/directory/break-glass-enable/{user.id}",
            json={"reason": "Test recovery incident", "expires_in_hours": 1},
        )
        assert result.status_code == 409
    await db_session.refresh(user)
    assert user.is_active is False
    assert user.local_suspended is True
    assert user.break_glass_expires_at is None


@pytest.mark.asyncio
async def test_entra_identity_is_readonly_but_department_is_local(
    db_session,
    client_factory,
    test_user,
    test_user_cro,
    test_user_employee,
    test_department,
):
    test_user_employee.external_id = "11111111-0000-4000-8000-000000000001"
    await db_session.commit()
    async with client_factory(
        user=test_user, settings=identity_settings(mock_auth_enabled=True)
    ) as client:
        result = await client.patch(
            f"/api/v1/access/users/{test_user_employee.id}",
            json={"department_id": None},
            headers={"X-Mock-User-Id": str(test_user_cro.id)},
        )
        assert result.status_code == 200, result.text
        forbidden = await client.patch(
            f"/api/v1/users/{test_user_employee.id}",
            json={"name": "Forged upstream name"},
        )
        assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_admin_capabilities_report_last_admin_and_local_suspension(
    db_session,
    client_factory,
    test_user,
    test_user_employee,
):
    test_user_employee.local_suspended = True
    test_user_employee.is_active = False
    await db_session.commit()
    async with client_factory(
        user=test_user, settings=identity_settings(mock_auth_enabled=True)
    ) as client:
        response = await client.get("/api/v1/access/users")
        assert response.status_code == 200
        rows = {row["id"]: row for row in response.json()}
        admin = rows[test_user.id]["capabilities"]
        assert admin["active_status_block_reason"] == "LAST_PLATFORM_ADMIN"
        assert admin["can_deactivate"] is False
        employee = rows[test_user_employee.id]
        assert employee["local_suspended"] is True
        assert employee["capabilities"]["can_resume"] is True


def test_reserved_auth_schemas_and_frontend_types_have_one_source():
    from pydantic import ValidationError

    from app.schemas.local_auth import LocalAuthChallenge
    from scripts.export_local_auth_contract import documents

    for path, expected in documents().items():
        assert path.read_text() == expected, f"Regenerate {path}"
    with pytest.raises(ValidationError):
        LocalAuthChallenge(
            status="mfa_required", challenge="restricted", access_token="ordinary-token"
        )


@pytest.mark.asyncio
async def test_startup_unbound_fails_before_runtime_services(async_engine, monkeypatch):
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app import main
    from app.services.identity_installation import IdentityBindingError

    app = FastAPI()
    app.state.settings = identity_settings(debug=False)
    app.state.db_engine = async_engine
    app.state.db_sessionmaker = async_sessionmaker(async_engine, expire_on_commit=False)
    runtime = AsyncMock()
    monkeypatch.setattr(main, "bootstrap_runtime_services", runtime)
    with pytest.raises(IdentityBindingError, match="unbound"):
        async with main.lifespan(app):
            pytest.fail("An unbound installation must not admit requests")
    runtime.assert_not_awaited()


def test_additive_migration_backfill_preserves_inactivity_and_user_ids():
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text

    path = (
        Path(__file__).resolve().parents[3]
        / "backend/alembic/versions/t9u0v1w2x3y4_identity_foundations.py"
    )
    spec = importlib.util.spec_from_file_location(
        "identity_foundations_migration", path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, is_active BOOLEAN NOT NULL, "
                "external_id TEXT, deprovision_reason TEXT, hashed_password TEXT, role_id INTEGER)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO users (id, is_active, external_id, deprovision_reason) "
                "VALUES (10, true, 'oid-active', NULL), "
                "(20, false, 'oid-manual', NULL), (30, false, 'oid-auto', 'missing'), "
                "(40, false, NULL, 'missing')"
            )
        )
        conn.execute(
            text("CREATE TABLE ownership (user_id INTEGER REFERENCES users(id))")
        )
        conn.execute(text("INSERT INTO ownership VALUES (20)"))
        conn.execute(text("UPDATE users SET hashed_password = 'literal-verifier-' || id, role_id = id + 100"))
        conn.execute(text(
            "CREATE TABLE audit_reference (actor_id INTEGER REFERENCES users(id), "
            "target_id INTEGER REFERENCES users(id))"
        ))
        conn.execute(text("INSERT INTO audit_reference VALUES (10, 40)"))
        before = conn.execute(text("SELECT id, hashed_password, role_id FROM users ORDER BY id")).all()
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
        assert conn.execute(text("SELECT id, hashed_password, role_id FROM users ORDER BY id")).all() == before
        assert conn.execute(text("SELECT actor_id, target_id FROM audit_reference")).all() == [(10, 40)]
        assert conn.execute(
            text("SELECT id, is_active, local_suspended FROM users ORDER BY id")
        ).all() == [(10, 1, 0), (20, 0, 1), (30, 0, 0), (40, 0, 1)]
        assert conn.execute(text("SELECT user_id FROM ownership")).scalar_one() == 20
        assert (
            conn.execute(
                text("SELECT count(*) FROM installation_identity")
            ).scalar_one()
            == 0
        )
    engine.dispose()


@pytest.mark.asyncio
async def test_repeated_same_password_does_not_churn_session_authority(
    db_session,
    client_factory,
    test_user,
    test_user_employee,
):
    employee = test_user_employee
    employee.hashed_password = get_password_hash("Unchanged local password 123")
    await db_session.commit()
    original = (employee.hashed_password, employee.token_version)
    settings = identity_settings(auth_mode="password", mock_auth_enabled=True)
    async with client_factory(settings=settings) as client:
        for _ in range(2):
            result = await client.patch(
                f"/api/v1/users/{employee.id}",
                json={"password": "Unchanged local password 123"},
                headers={"X-Mock-User-Id": str(test_user.id)},
            )
            assert result.status_code == 200, result.text
        await db_session.refresh(employee)
        assert (employee.hashed_password, employee.token_version) == original


@pytest.mark.asyncio
@pytest.mark.parametrize("suspended", [False, True])
async def test_production_sso_bootstrap_never_restores_privilege_or_reactivates(
    db_session,
    test_role,
    monkeypatch,
    suspended,
):
    import argparse
    from contextlib import asynccontextmanager

    from app.services.identity_installation import establish_installation_binding
    from scripts import bootstrap_sso_user

    settings = identity_settings(debug=False)
    await establish_installation_binding(
        db_session, settings=settings, source="fresh test"
    )
    oid = "aabbccdd-0000-4000-8000-112233445566"
    user = User(
        email="existing@example.com",
        name="Existing",
        role_id=test_role.id,
        external_id=oid,
        access_scope=AccessScope.DEPARTMENT,
        is_active=not suspended,
        local_suspended=suspended,
    )
    db_session.add(user)
    await db_session.commit()

    @asynccontextmanager
    async def session(_settings):
        yield db_session

    monkeypatch.setattr(bootstrap_sso_user, "get_settings", lambda: settings)
    monkeypatch.setattr(bootstrap_sso_user, "session_context", session)
    with pytest.raises(SystemExit, match="authenticated identity lifecycle"):
        await bootstrap_sso_user._run(
            argparse.Namespace(
                email=user.email,
                external_id=oid,
                role=test_role.name,
                access_scope="global",
                department=None,
                name=None,
            )
        )
    await db_session.refresh(user)
    assert user.access_scope == AccessScope.DEPARTMENT
    assert user.is_active is (not suspended)
    assert user.local_suspended is suspended


@pytest.mark.asyncio
async def test_fresh_explicit_oid_bootstrap_commits_the_new_identity(
    db_session,
    test_role,
    monkeypatch,
):
    import argparse
    from contextlib import asynccontextmanager

    from app.services.identity_installation import establish_installation_binding
    from scripts import bootstrap_sso_user

    settings = identity_settings(debug=False)
    await establish_installation_binding(
        db_session, settings=settings, source="fresh test"
    )
    oid = "aabbccdd-0000-4000-8000-112233445566"

    @asynccontextmanager
    async def session(_settings):
        yield db_session

    monkeypatch.setattr(bootstrap_sso_user, "get_settings", lambda: settings)
    monkeypatch.setattr(bootstrap_sso_user, "session_context", session)
    assert (
        await bootstrap_sso_user._run(
            argparse.Namespace(
                email="fresh@example.com",
                external_id=oid,
                role=test_role.name,
                access_scope="global",
                department=None,
                name=None,
            )
        )
        == 0
    )
    await db_session.rollback()
    user = (
        await db_session.execute(select(User).where(User.external_id == oid))
    ).scalar_one()
    assert user.email == "fresh@example.com"
    assert user.hashed_password is None


@pytest.mark.asyncio
async def test_last_platform_admin_business_role_assignment_is_unauthorized(
    db_session, client_factory, test_user, test_user_employee,
):
    actor = User(
        name="Scoped lifecycle operator",
        email="scoped-lifecycle@example.com",
        role_id=test_user.role_id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(actor)
    await db_session.commit()
    original_role = test_user.role_id
    async with client_factory(
        user=actor, settings=identity_settings(mock_auth_enabled=True),
    ) as client:
        response = await client.patch(
            f"/api/v1/users/{test_user.id}",
            json={"role_id": test_user_employee.role_id},
        )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Only CRO can assign business roles"
    await db_session.refresh(test_user)
    assert test_user.role_id == original_role


def test_empty_object_wire_types_do_not_accept_primitives():
    from scripts.export_local_auth_contract import typescript_type

    closed_object = {"type": "object", "properties": {}, "additionalProperties": False}
    assert typescript_type(closed_object) == "Record<string, never>"
    assert typescript_type({"type": "object", "additionalProperties": False}) == "Record<string, never>"
    assert typescript_type({"type": "object", "properties": {}}) == "Record<string, unknown>"
    assert typescript_type({"type": "object", "additionalProperties": {"type": "string"}}) == "Record<string, string>"


def test_native_mfa_policy_is_explicit_and_validated():
    from pydantic import ValidationError

    from app.core.config import Settings

    assert Settings().local_mfa_policy == "required"
    assert Settings(local_mfa_policy="optional").local_mfa_policy == "optional"
    with pytest.raises(ValidationError):
        Settings(local_mfa_policy="disabled")


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["required", "optional"])
@pytest.mark.parametrize("mode,directory", [("password", "none"), ("microsoft_sso", "graph"), ("hybrid_dev", "graph")])
async def test_auth_config_reports_mfa_policy_only_for_native_identity(client_factory, policy, mode, directory):
    from app.core.config import Settings

    settings = Settings(auth_mode=mode, directory_provider=directory, local_mfa_policy=policy)
    async with client_factory(settings=settings) as client:
        result = await client.get("/api/v1/auth/config")
        assert result.status_code == 200
        assert result.json()["local_mfa_policy"] == (policy if mode == "password" else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["ABCDEFAB-1234-4567-89AB-ABCDEFABCDEF", "{abcdefab-1234-4567-89ab-abcdefabcdef}"])
async def test_entra_adoption_rejects_noncanonical_and_ambiguous_subjects(
    db_session, test_user, test_user_employee, monkeypatch, alias
):
    from app.models import InstallationIdentity
    from app.services.directory_provider_service import DirectoryProviderService
    from app.services.identity_installation import IdentityBindingError, establish_installation_binding

    test_user.external_id = "abcdefab-1234-4567-89ab-abcdefabcdef"
    test_user_employee.external_id = alias
    await db_session.commit()
    directory = AsyncMock()
    monkeypatch.setattr(DirectoryProviderService, "get_user", directory)
    for dry_run in (True, False):
        with pytest.raises(IdentityBindingError, match="unique canonical object ID"):
            await establish_installation_binding(
                db_session, settings=identity_settings(), source="reviewed-adoption",
                adopt_entra=True, dry_run=dry_run,
            )
    directory.assert_not_awaited()
    assert not (await db_session.execute(select(InstallationIdentity))).scalars().all()
    await db_session.refresh(test_user_employee)
    assert test_user_employee.external_id == alias


@pytest.mark.asyncio
async def test_eligibility_report_real_dispatch_is_read_only(db_session, test_role_employee, monkeypatch):
    from argparse import Namespace
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models import ActivityLog, InstallationIdentity
    from scripts import identity_installation as cli

    for index, (active, suspended, external, reason) in enumerate([
        (True, False, "report-active", None), (False, True, "report-manual", None),
        (False, False, "report-auto", "missing"), (False, True, None, "missing"),
    ]):
        db_session.add(User(
            name=f"Report state {index}", email=f"report-{index}@example.com", role_id=test_role_employee.id,
            is_active=active, local_suspended=suspended, external_id=external, deprovision_reason=reason,
            token_version=index + 3, hashed_password=f"unchanged-test-verifier-{index}",
        ))
    await db_session.commit()
    statement = select(User.id, User.role_id, User.hashed_password, User.token_version,
                       User.is_active, User.local_suspended, User.external_id,
                       User.deprovision_reason).order_by(User.id)
    before = (await db_session.execute(statement)).all()
    assert len(before) == 4
    settings = identity_settings(debug=False)

    @asynccontextmanager
    async def owned_session(actual_settings):
        assert actual_settings is settings
        yield db_session

    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "session_context", owned_session)
    assert await cli.run(Namespace(operation="eligibility-report")) == {
        "status": "read-only", "users": 4, "locally_suspended": 2,
        "inactive": 3, "inactive_upstream_or_unresolved": 1,
    }
    async with async_sessionmaker(db_session.bind, expire_on_commit=False)() as observer:
        assert (await observer.execute(statement)).all() == before
        assert not (await observer.execute(select(InstallationIdentity))).scalars().all()
        assert not (await observer.execute(select(ActivityLog))).scalars().all()
