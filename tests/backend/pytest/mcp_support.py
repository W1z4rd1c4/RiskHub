"""Ephemeral test registration and synthetic operator evidence, never live verification."""

from __future__ import annotations

import hashlib
import json
import secrets
from uuid import uuid4

import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.integrations.mcp.qualification import PLUGIN_VERSION, Decision, Qualification
from app.integrations.mcp.registration import Evidence, Registration
from app.models import InstallationIdentity
from app.models.plugin import PluginPolicy

TEST_REVISION = "d" * 40


class Deployment:
    def __init__(self, path, identity):
        self.private_key = Ed25519PrivateKey.generate()
        self.release_key = Ed25519PrivateKey.generate()
        self.secret = secrets.token_urlsafe(48)
        self.file = path
        self.identity = identity
        self.settings = Settings(debug=True, mock_auth_enabled=True).model_copy(
            update={
                "auth_mode": identity.auth_mode,
                "mock_auth_enabled": False,
                "directory_provider": "none",
                "cors_origins": ["https://web.example.test"],
                "local_mfa_policy": "optional",
                "public_url": "https://web.example.test",
                "mcp_registration_file": str(path),
                "mcp_release_public_key": self.release_key.public_key().public_bytes_raw().hex(),
            }
        )
        checks = dict.fromkeys(Evidence.model_fields, "verified")
        self.data = {
            "schema_version": 1,
            "installation_id": identity.installation_id,
            "workspace": "Synthetic",
            "issuer": self.settings.public_url,
            "resource": "https://tunnel.example.test/mcp",
            "callback": "https://client.example.test/oauth/callback",
            "client_id": "test-client",
            "client_secret_sha256": hashlib.sha256(self.secret.encode()).hexdigest(),
            "interaction_key": self.private_key.public_key().public_bytes_raw().hex(),
            "chatgpt": dict(checks, version="test", reference="fixture-a"),
            "codex": dict(checks, version="test", reference="fixture-b"),
        }
        self.attest()

    def attest(self):
        # Synthetic release evidence exists only in this machine-local fixture.
        decision = Decision(
            plugin="riskhub",
            version=PLUGIN_VERSION,
            purpose="release",
            revision=TEST_REVISION,
            issued=int(utc_now().timestamp()),
            expires=0,
            registration=Registration.model_validate_json(json.dumps(self.data)).operator_fingerprint(),
            chatgpt="test",
            codex="test",
            evidence=hashlib.sha256(b"synthetic-dossier").hexdigest(),
        )
        self.data["qualification"] = Qualification(
            decision=decision, signature=self.release_key.sign(decision.payload()).hex()
        ).model_dump()
        self.save()

    def save(self):
        self.file.write_text(json.dumps(self.data), encoding="utf-8")

    @property
    def registration(self):
        return Registration.model_validate_json(self.file.read_bytes())

    async def approve(self, db):
        policy = PluginPolicy(approved_registration=self.registration.fingerprint())
        db.add(policy)
        await db.commit()
        return policy


@pytest_asyncio.fixture
async def deployment(tmp_path, db_session, monkeypatch):
    monkeypatch.setattr("app.integrations.mcp.qualification.installed_revision", lambda: TEST_REVISION)
    identity = InstallationIdentity(
        id=1,
        installation_id=str(uuid4()),
        auth_mode="password",
        establishment_source="test",
    )
    db_session.add(identity)
    await db_session.commit()
    return Deployment(tmp_path / "synthetic.json", identity)


class Authorization:
    """One PKCE request. Go through the browser and public HTTP endpoints without identity overrides."""

    def __init__(self, deployment, user, *, factor=None, claims=None):
        import base64

        from app.core.local_session import LocalSessionContext
        from app.core.security import create_access_token
        from app.integrations.mcp.registration import SCOPES

        self.deployment = deployment
        self.user = user
        self.origin = deployment.registration.issuer
        self.root = self.origin + "/api/v1/auth/connections"
        self.verifier = secrets.token_urlsafe(48)
        context = LocalSessionContext.completed(
            installation_id=deployment.identity.installation_id,
            factor_generation=factor,
        )
        self.bearer = create_access_token(
            {
                "sub": user.email,
                "user_id": user.id,
                "token_version": user.token_version,
                **(context.claims() if claims is None else claims),
            },
            settings=deployment.settings,
        )
        self.csrf = secrets.token_urlsafe()
        self.headers = {
            "authorization": f"Bearer {self.bearer}",
            "Origin": self.origin,
            "X-CSRF-Token": self.csrf,
        }
        self.authorization = {
            "client_id": deployment.registration.client_id,
            "state": secrets.token_urlsafe(32),
            "resource": deployment.registration.resource,
            "scope": " ".join(SCOPES),
            "redirect_uri": deployment.registration.callback,
            "response_type": "code",
            "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
            .decode()
            .rstrip("="),
            "code_challenge_method": "S256",
        }
        self.basic = (
            "Basic " + base64.b64encode(f"{deployment.registration.client_id}:{deployment.secret}".encode()).decode()
        )

    async def begin(self, client):
        from app.core.tokens import CSRF_TOKEN_COOKIE

        client.cookies.set(CSRF_TOKEN_COOKIE, self.csrf)
        start = await client.get(self.origin + "/api/oauth/authorize", params=self.authorization)
        assert start.status_code == 303
        assert start.headers["location"] == self.origin + "/settings?tab=connections"
        assert "HttpOnly" in start.headers["set-cookie"] and "Secure" in start.headers["set-cookie"]
        return await client.get(self.root, headers=self.headers)

    async def decision(self, client, *, approve=True):
        result = await self.begin(client)
        assert result.status_code == 200 and result.json()["pending"] is not None
        self.decision_body = {
            "approve": approve,
            "request_id": result.json()["pending"]["request_id"],
        }
        return await client.post(self.root + "/consent", json=self.decision_body, headers=self.headers)

    async def code(self, client):
        from urllib.parse import parse_qs, urlsplit

        response = await self.decision(client)
        assert response.status_code == 200
        redirect = response.json()["redirect_to"]
        assert redirect.startswith(self.deployment.registration.callback + "?")
        fields = parse_qs(urlsplit(redirect).query)
        assert fields["state"] == [self.authorization["state"]]
        assert fields["iss"] == [self.origin]
        return fields["code"][0]

    async def token(self, client, *, code=None, refresh=None, header=None, **changes):
        body = {"resource": self.deployment.registration.resource}
        if code:
            body.update(
                grant_type="authorization_code",
                code=code,
                code_verifier=self.verifier,
                redirect_uri=self.deployment.registration.callback,
            )
        elif refresh:
            body.update(grant_type="refresh_token", refresh_token=refresh)
        body.update(changes)
        return await client.post(
            self.origin + "/api/oauth/token",
            data=body,
            headers={"Authorization": header or self.basic},
        )

    async def link(self, client):
        response = await self.token(client, code=await self.code(client))
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        return response.json()


async def enrolled(db, user):
    from app.core.datetime_utils import utc_now

    user.local_enrollment_state = "enrolled"
    user.local_email_verified_at = utc_now()
    await db.commit()
    return user


@pytest_asyncio.fixture
async def flow(db_session, deployment, test_user):
    await enrolled(db_session, test_user)
    await deployment.approve(db_session)
    return Authorization(deployment, test_user)


def invocation(
    flow,
    tokens,
    *,
    name="riskhub_identity",
    arguments=None,
    surface="chatgpt",
    claims=None,
    params=None,
):
    import jwt

    from app.core.datetime_utils import utc_now

    deployment = flow.deployment
    registration = deployment.registration
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}, **(params or {})},
        }
    ).encode()
    stamp = int(utc_now().timestamp())
    token = tokens["access_token"]
    proof = jwt.encode(
        {
            "iss": registration.workspace,
            "aud": registration.resource,
            "purpose": "riskhub_interactive",
            "client_id": registration.client_id,
            "surface": surface,
            "iat": stamp,
            "exp": stamp + 30,
            "interactive": True,
            "announced": True,
            "host_allowed": True,
            "jti": secrets.token_hex(16),
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "access_sha256": hashlib.sha256(token.encode()).hexdigest(),
            **(claims or {}),
        },
        deployment.private_key,
        algorithm="EdDSA",
    )
    return {
        "content": body,
        "headers": {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + token,
            "X-RiskHub-Interaction": proof,
        },
    }


async def invoke(client, flow, tokens, **kwargs):
    return await client.post("/mcp", **invocation(flow, tokens, **kwargs))


async def setup_entra(deployment, db_session, user):
    import secrets

    from app.core.config import Settings

    user.external_id = str(uuid4())
    tenant = str(uuid4())
    origin = deployment.registration.issuer
    deployment.identity.auth_mode = "microsoft_sso"
    deployment.identity.tenant_id = tenant
    await db_session.commit()
    deployment.settings = Settings(
        debug=True,
        mock_auth_enabled=False,
        auth_mode="microsoft_sso",
        directory_provider="graph",
        entra_tenant_id=tenant,
        entra_client_id=str(uuid4()),
        entra_client_secret=secrets.token_urlsafe(),
        mcp_registration_file=str(deployment.file),
        mcp_release_public_key=deployment.settings.mcp_release_public_key,
        cors_origins=[origin],
    )
    await deployment.approve(db_session)
    return Authorization(deployment, user, claims={})


async def sign_in_entra(client, flow, monkeypatch):
    from app.services.sso_token_service import VerifiedIdentity

    user = flow.user
    origin = flow.origin
    tenant = flow.deployment.settings.entra_tenant_id
    start = await client.post(
        origin + "/api/v1/auth/sso/start",
        json={"return_to": "/settings?tab=connections"},
        headers={"Origin": origin},
    )
    assert start.status_code == 200
    challenge = start.json()

    async def verify(*, id_token, settings):
        return VerifiedIdentity(
            external_id=user.external_id,
            tenant_id=tenant,
            name=user.name,
            email=user.email,
            nonce=challenge["nonce"],
        )

    monkeypatch.setattr("app.api.v1.endpoints.auth.verify_entra_id_token", verify)
    login = await client.post(
        origin + "/api/v1/auth/sso/exchange",
        json={"id_token": "fixture", "state": challenge["state"]},
        headers={"Origin": origin},
    )
    assert login.status_code == 200
    flow.headers["authorization"] = "Bearer " + login.json()["access_token"]
    client.cookies.clear()  # The SSO exchange also rotated the browser CSRF cookie.
