"""Close-out evidence for #197/#198/#200 criteria that lacked a public-seam test.

* one offline password policy (packaged list + operator additions) at every native
  credential-write HTTP seam, with non-mutating, retryable denials;
* native login against missing/malformed/unsupported stored hashes is the generic
  401 of an unknown account and spends only current-cost dummy work;
* KDF admission at the HTTP boundary: overload is a 503, not a password failure,
  and the per-process memory envelope refuses admission beyond the budget;
* Entra and hybrid profiles reject every native credential route server-side.
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from pwdlib.hashers.bcrypt import BcryptHasher
from sqlalchemy import func, select

from app.core.datetime_utils import utc_now
from app.core.security import get_password_hash, verify_password
from app.models import LocalAuthDelivery, LocalAuthGrant, RefreshToken, User
from tests.backend.pytest.test_local_identity import PASSWORD, create_invitation, csrf, latest_mail

# 15-128 code points, absent from the packaged list: only the operator addition blocks it.
BLOCKED = "Operator denied passphrase 4471!"
ALLOWED = "An accepted replacement passphrase 2290!"


async def user_state(db, uid):
    user = await db.get(User, uid, populate_existing=True)
    return user.hashed_password, user.token_version, user.local_enrollment_state, user.is_active


async def grant_state(db, credential):
    grant = await db.get(LocalAuthGrant, credential.split(".")[0], populate_existing=True)
    return grant.consumed_at, grant.revoked_at, grant.failures


def assert_policy_denial(response, *secrets):
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "PASSWORD_POLICY"
    assert "access_token" not in response.text
    for secret in secrets:
        assert secret not in response.text
    assert "riskhub_refresh_token=" not in response.headers.get("set-cookie", "")


async def login_password_only(client, email, password):
    await csrf(client)
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    client.headers["X-CSRF-Token"] = client.cookies.get("riskhub_csrf_token")


@pytest.fixture
def operator_blocklist(native_context, tmp_path):
    additions = tmp_path / "operator-password-additions.txt"
    additions.write_text(BLOCKED + "\n")
    native_context.local_password_blocklist_file = str(additions)
    native_context.local_mfa_policy = "optional"
    return native_context


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["required", "optional"])
async def test_enrollment_start_applies_operator_blocklist_without_consuming_invitation(
    operator_blocklist, client_factory, db_session, test_user, test_user_employee, policy
):
    operator_blocklist.local_mfa_policy = policy
    uid = await create_invitation(client_factory, operator_blocklist, db_session, test_user, test_user_employee.role_id)
    _, mail = await latest_mail(db_session, operator_blocklist, user_id=uid, kind="invitation")
    before_user, before_grant = await user_state(db_session, uid), await grant_state(db_session, mail["credential"])
    async with client_factory(settings=operator_blocklist, headers={"Origin": "http://test"}) as client:
        await csrf(client)
        denied = await client.post(
            "/api/v1/auth/local/enrollment/start", json={"grant": mail["credential"], "password": BLOCKED}
        )
        assert_policy_denial(denied, BLOCKED, mail["credential"])
        assert await user_state(db_session, uid) == before_user
        assert await grant_state(db_session, mail["credential"]) == before_grant
        # Same invitation, compliant password: the denial left the grant retryable.
        allowed = await client.post(
            "/api/v1/auth/local/enrollment/start", json={"grant": mail["credential"], "password": ALLOWED}
        )
        assert allowed.status_code == 202, allowed.text
        assert allowed.json()["status"] == ("enrollment_required" if policy == "required" else "completed")
    hashed, *_ = await user_state(db_session, uid)
    assert verify_password(ALLOWED, hashed) and not verify_password(BLOCKED, hashed)


@pytest.mark.asyncio
async def test_reset_completion_applies_operator_blocklist_and_keeps_grant_retryable(
    operator_blocklist, credential_account, client_factory, db_session
):
    uid = credential_account
    email = (await db_session.get(User, uid)).email
    async with client_factory(settings=operator_blocklist, headers={"Origin": "http://test"}) as client:
        await csrf(client)
        requested = await client.post("/api/v1/auth/local/password/reset/request", json={"email": email})
        assert requested.status_code == 202, requested.text
        _, mail = await latest_mail(db_session, operator_blocklist, user_id=uid, kind="reset")
        before_user, before_grant = await user_state(db_session, uid), await grant_state(db_session, mail["credential"])
        denied = await client.post(
            "/api/v1/auth/local/password/reset/complete", json={"grant": mail["credential"], "password": BLOCKED}
        )
        assert_policy_denial(denied, BLOCKED, mail["credential"])
        assert await user_state(db_session, uid) == before_user
        assert await grant_state(db_session, mail["credential"]) == before_grant
        allowed = await client.post(
            "/api/v1/auth/local/password/reset/complete", json={"grant": mail["credential"], "password": ALLOWED}
        )
        assert allowed.status_code == 200, allowed.text
    hashed, version, *_ = await user_state(db_session, uid)
    assert verify_password(ALLOWED, hashed) and version == before_user[1] + 1


@pytest.mark.asyncio
async def test_authenticated_change_applies_operator_blocklist_and_keeps_proof_retryable(
    operator_blocklist, credential_account, client_factory, db_session
):
    uid = credential_account
    email = (await db_session.get(User, uid)).email
    async with client_factory(settings=operator_blocklist, headers={"Origin": "http://test"}) as client:
        await login_password_only(client, email, PASSWORD)
        proof = await client.post(
            "/api/v1/auth/local/recent-auth",
            json={"password": PASSWORD, "target_user_id": uid, "operation": "password_change",
                  "intended_password": BLOCKED},
        )
        assert proof.status_code == 200, proof.text
        raw_proof = proof.json()["proof"]
        before_user, before_grant = await user_state(db_session, uid), await grant_state(db_session, raw_proof)
        denied = await client.post(
            "/api/v1/auth/local/password/change", json={"recent_auth_proof": raw_proof, "password": BLOCKED}
        )
        assert_policy_denial(denied, BLOCKED, raw_proof)
        assert await user_state(db_session, uid) == before_user
        assert await grant_state(db_session, raw_proof) == before_grant
        assert (await client.get("/api/v1/auth/me")).status_code == 200  # no partial revocation
        proof = await client.post(
            "/api/v1/auth/local/recent-auth",
            json={"password": PASSWORD, "target_user_id": uid, "operation": "password_change",
                  "intended_password": ALLOWED},
        )
        assert proof.status_code == 200, proof.text
        changed = await client.post(
            "/api/v1/auth/local/password/change",
            json={"recent_auth_proof": proof.json()["proof"], "password": ALLOWED},
        )
        assert changed.status_code == 200, changed.text
    hashed, *_ = await user_state(db_session, uid)
    assert verify_password(ALLOWED, hashed)


@pytest.mark.asyncio
async def test_legacy_rehash_seam_refuses_operator_blocklisted_password_with_generic_login(
    operator_blocklist, client_factory, db_session, test_user_employee
):
    user = test_user_employee
    user.local_enrollment_state, user.local_email_verified_at = "enrolled", utc_now()
    user.hashed_password = BcryptHasher(rounds=12).hash(BLOCKED)
    uid, email, before = user.id, user.email, (user.hashed_password, user.token_version)
    await db_session.commit()
    async with client_factory(settings=operator_blocklist, headers={"Origin": "http://test"}) as client:
        await csrf(client)
        denied = await client.post("/api/v1/auth/login", json={"email": email, "password": BLOCKED})
        # Login stays generic: no field-level policy feedback, no session, no blessing by rehash.
        assert denied.status_code == 401, denied.text
        assert "PASSWORD_POLICY" not in denied.text and "blocklist" not in denied.text
        assert not client.cookies.get("riskhub_refresh_token")
    persisted = await db_session.get(User, uid, populate_existing=True)
    assert (persisted.hashed_password, persisted.token_version) == before
    assert not (await db_session.execute(select(RefreshToken).where(RefreshToken.user_id == uid))).scalars().all()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stored",
    [
        None,
        "plaintext-not-a-hash",
        "$argon2id$v=19$m=999999999,t=3,p=1$aaaaaaaaaaaaaaaaaaaaaa$bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "$argon2i$v=19$m=65536,t=3,p=1$aaaaaaaaaaaaaaaaaaaaaa$bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "$2b$31$" + "a" * 53,
        "$5$rounds=5000$unsupported$sha256cryptvalue",
    ],
    ids=["missing", "plaintext", "argon2-unbounded-memory", "argon2i", "bcrypt-cost-31", "sha256crypt"],
)
async def test_native_login_with_missing_or_malformed_stored_hash_is_generic_denial(
    native_context, client_factory, db_session, test_user_employee, monkeypatch, stored
):
    from app.core import security

    native_context.local_mfa_policy = "optional"
    user = test_user_employee
    user.local_enrollment_state, user.local_email_verified_at = "enrolled", utc_now()
    user.hashed_password = stored
    email, uid = user.email, user.id
    await db_session.commit()
    verified_against = []
    real_verify = security.verify_password

    def recording_verify(plain, encoded):
        verified_against.append(encoded)
        return real_verify(plain, encoded)

    monkeypatch.setattr(security, "verify_password", recording_verify)
    async with client_factory(settings=native_context, headers={"Origin": "http://test"}) as client:
        await csrf(client)
        unknown = await client.post(
            "/api/v1/auth/login", json={"email": "absent-account@example.com", "password": PASSWORD}
        )
        denied = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    # Same generic body as an unknown account: no 500, no algorithm or existence disclosure.
    assert denied.status_code == unknown.status_code == 401, denied.text
    assert denied.json() == unknown.json()
    assert not client.cookies.get("riskhub_refresh_token")
    # Unsupported data is never handed to the KDF; comparable current-cost dummy work is.
    assert verified_against == [security.DUMMY_PASSWORD_HASH, security.DUMMY_PASSWORD_HASH]
    persisted = await db_session.get(User, uid, populate_existing=True)
    assert persisted.hashed_password == stored
    assert not (await db_session.execute(select(RefreshToken).where(RefreshToken.user_id == uid))).scalars().all()


@pytest.mark.parametrize("stored", [None, "", "unsupported"])
def test_dummy_verification_can_never_authenticate(monkeypatch, stored):
    from app.core import security

    seen = []

    def positive_dummy_match(_plain, encoded):
        seen.append(encoded)
        return True

    monkeypatch.setattr(security, "verify_password", positive_dummy_match)
    assert security.verify_password_or_dummy(PASSWORD, stored) is False
    assert seen == [security.DUMMY_PASSWORD_HASH]


@pytest.mark.asyncio
async def test_saturated_kdf_admission_is_503_without_lockout_or_session_side_effects(
    native_context, client_factory, db_session, test_user_employee
):
    from app.core.password_policy import KDF_SLOTS_PER_PROCESS, run_password_work

    native_context.local_mfa_policy = "optional"
    user = test_user_employee
    user.local_enrollment_state, user.local_email_verified_at = "enrolled", utc_now()
    user.hashed_password = get_password_hash(PASSWORD)
    email, uid = user.email, user.id
    await db_session.commit()
    release = threading.Event()
    entered = [threading.Event() for _ in range(KDF_SLOTS_PER_PROCESS)]

    def hold(index):
        entered[index].set()
        assert release.wait(10)

    holders = [asyncio.create_task(run_password_work(lambda i=i: hold(i))) for i in range(KDF_SLOTS_PER_PROCESS)]
    try:
        for event in entered:
            assert await asyncio.to_thread(event.wait, 5)
        async with client_factory(settings=native_context, headers={"Origin": "http://test"}) as client:
            await csrf(client)
            # More saturated attempts than the five-failure lockout threshold.
            for _ in range(6):
                result = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
                assert result.status_code == 503, result.text
                assert result.json()["detail"]["code"] == "AUTH_CAPACITY"
                assert "access_token" not in result.text
                assert not client.cookies.get("riskhub_refresh_token")
    finally:
        release.set()
        await asyncio.gather(*holders)
    assert not (await db_session.execute(select(RefreshToken).where(RefreshToken.user_id == uid))).scalars().all()
    async with client_factory(settings=native_context, headers={"Origin": "http://test"}) as client:
        # Overload was not counted as password failure: the same account is not locked.
        await login_password_only(client, email, PASSWORD)
        assert (await client.get("/api/v1/auth/me")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "workers,budget_mib,admitted",
    [("8", 1024, True), ("9", 1024, False), ("9", 1152, True), ("2", 128, False)],
)
async def test_kdf_memory_envelope_gates_native_admission_before_any_kdf_work(
    native_context, client_factory, db_session, test_user_employee, monkeypatch, workers, budget_mib, admitted
):
    from app.core import password_policy

    native_context.local_mfa_policy = "optional"
    native_context.local_kdf_memory_budget_mib = budget_mib
    for name in ("UVICORN_WORKERS", "WEB_CONCURRENCY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("API_WORKERS", workers)
    user = test_user_employee
    user.local_enrollment_state, user.local_email_verified_at = "enrolled", utc_now()
    user.hashed_password = get_password_hash(PASSWORD)
    email = user.email
    await db_session.commit()
    calls = []
    real_work = password_policy.run_password_work

    async def counted(operation):
        calls.append(operation)
        return await real_work(operation)

    from app.services._local_auth import factors

    monkeypatch.setattr(factors, "run_password_work", counted)
    async with client_factory(settings=native_context, headers={"Origin": "http://test"}) as client:
        await csrf(client)
        result = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    if admitted:
        assert result.status_code == 200, result.text
        assert len(calls) == 1
    else:
        # workers x 2 slots x 64 MiB exceeds the allowance: unavailable before hashing.
        assert result.status_code == 503, result.text
        assert result.json()["detail"]["code"] == "LOCAL_SECURITY_UNAVAILABLE"
        assert "access_token" not in result.text and calls == []


NATIVE_ROUTES = [
    ("/api/v1/users/invitations", {"email": "entra-invite@example.com", "name": "Entra invite"}, True),
    ("/api/v1/auth/local/enrollment/start", {"grant": "a" * 32 + "." + "b" * 43, "password": PASSWORD}, False),
    ("/api/v1/auth/local/mfa/setup", {"challenge": "a" * 32 + "." + "b" * 43}, False),
    ("/api/v1/auth/local/mfa/verify", {"challenge": "a" * 32 + "." + "b" * 43, "code": "123456"}, False),
    ("/api/v1/auth/local/password/reset/request", {"email": "victim@example.com"}, False),
    ("/api/v1/auth/local/password/reset/complete", {"grant": "a" * 32 + "." + "b" * 43, "password": PASSWORD},
     False),
    ("/api/v1/auth/local/recent-auth", {"password": PASSWORD, "target_user_id": 1, "operation": "password_change",
                                        "intended_password": ALLOWED}, True),
    ("/api/v1/auth/local/password/change", {"recent_auth_proof": "a" * 32 + "." + "b" * 43, "password": ALLOWED},
     True),
    ("/api/v1/auth/local/email/change", {"recent_auth_proof": "a" * 32 + "." + "b" * 43,
                                         "new_email": "moved@example.com"}, True),
    ("/api/v1/auth/local/email/confirm", {"recent_auth_proof": "a" * 32 + "." + "b" * 43,
                                          "grant": "a" * 32 + "." + "b" * 43}, True),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,directory", [("microsoft_sso", "graph"), ("hybrid_dev", "graph")])
@pytest.mark.parametrize("path,body,authenticated", NATIVE_ROUTES, ids=[route[0] for route in NATIVE_ROUTES])
async def test_non_native_profiles_reject_native_credential_routes_without_side_effects(
    client_factory, db_session, test_user, mode, directory, path, body, authenticated
):
    from app.core.config import Settings

    settings = Settings(
        debug=True,
        mock_auth_enabled=False,
        auth_mode=mode,
        directory_provider=directory,
        cors_origins=["http://test"],
        public_url="http://test",
    )
    before_users = await db_session.scalar(select(func.count(User.id)))
    before_user = (test_user.hashed_password, test_user.token_version, test_user.email)
    async with client_factory(
        settings=settings, current_user=test_user if authenticated else None, headers={"Origin": "http://test"}
    ) as client:
        await csrf(client)
        result = await client.post(path, json=body)
    assert result.status_code == 403, result.text
    assert result.json()["detail"]["code"] == "AUTH_METHOD_DISABLED"
    assert "access_token" not in result.text
    assert await db_session.scalar(select(func.count(User.id))) == before_users
    assert await db_session.scalar(select(func.count(LocalAuthGrant.id))) == 0
    assert await db_session.scalar(select(func.count(LocalAuthDelivery.id))) == 0
    refreshed = await db_session.get(User, test_user.id, populate_existing=True)
    assert (refreshed.hashed_password, refreshed.token_version, refreshed.email) == before_user


@pytest.mark.asyncio
async def test_entra_profile_keeps_password_login_disabled(client_factory, test_user):
    from app.core.config import Settings

    settings = Settings(auth_mode="microsoft_sso", directory_provider="graph", cors_origins=["http://test"])
    async with client_factory(settings=settings, headers={"Origin": "http://test"}) as client:
        result = await client.post("/api/v1/auth/login", json={"email": test_user.email, "password": PASSWORD})
    assert result.status_code == 403, result.text
    assert "access_token" not in result.text
    assert "riskhub_refresh_token=" not in result.headers.get("set-cookie", "")
