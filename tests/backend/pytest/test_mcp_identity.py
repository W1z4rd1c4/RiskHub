"""Public Streamable HTTP tests. A fixture signature is never managed-host verification."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.datetime_utils import utc_now
from app.models import LocalAuthFactor
from app.models.plugin import PluginConnection, PluginEvent
from app.services._auth_session_workflow.authority import invalidate_user_authority
from tests.backend.pytest import mcp_support
from tests.backend.pytest.mcp_support import (
    Authorization,
    enrolled,
    invocation,
    invoke,
)

deployment = mcp_support.deployment
flow = mcp_support.flow
pytestmark = pytest.mark.asyncio


async def test_mcp_off_until_approved_and_discovery_is_metadata_only(client_factory, db_session, deployment):
    async with client_factory(settings=deployment.settings) as client:
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        assert (await client.post("/mcp", json=request)).status_code == 404
        await deployment.approve(db_session)
        init = await client.post(
            "/mcp",
            json={
                **request,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            },
        )
        assert init.json()["result"]["protocolVersion"] == "2025-11-25"
        catalog = await client.post("/mcp", json=request)
        assert any(t["name"] == "riskhub_identity" for t in catalog.json()["result"]["tools"])
        assert "Synthetic" not in catalog.text and deployment.data["client_secret_sha256"] not in catalog.text
        assert (
            await client.post("/mcp", json=request, headers={"Origin": "https://other.example.test"})
        ).status_code == 403
        assert (await client.post("/mcp", json=[request])).status_code == 400
        assert (await client.get("/mcp")).status_code == 405


async def test_signed_interactive_calls_are_bound_to_this_user_and_request(
    client_factory, db_session, deployment, flow
):
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        for surface in ("chatgpt", "codex"):
            packet = invocation(flow, tokens, surface=surface)
            response = await client.post("/mcp", **packet)
            assert response.status_code == 200 and not response.json()["result"]["isError"]
            data = response.json()["result"]["structuredContent"]
            assert data["name"] == flow.user.name and data["profile"] == "native"
            assert "user_id" not in data and "hashed_password" not in data
            assert (await client.post("/mcp", **packet)).status_code == 401
        listing = (await client.get(flow.root, headers=flow.headers)).json()["connections"]
        assert listing[0]["surface"] == "codex" and listing[0]["last_used"]
        audits = (
            await db_session.scalars(select(PluginEvent).where(PluginEvent.operation == "auth.get_current_user_info"))
        ).all()
        assert {a.surface for a in audits} == {"chatgpt", "codex"}
        assert all(a.user_id == flow.user.id and a.connection == listing[0]["connection"] for a in audits)
        bad = await invoke(client, flow, tokens, arguments={"user": 3})
        assert bad.json()["result"]["isError"] and flow.user.name not in bad.text


async def test_refuse_untrusted_interaction_missing_proof_and_bad_bearer(client_factory, deployment, flow):
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        for change in (
            {"interactive": False},
            {"announced": False},
            {"iss": "unapproved"},
            {"surface": "cron"},
            {"client_id": "unregistered"},
            {"exp": 1},
            {"iat": 1},
            {"purpose": "other"},
            {"access_sha256": "wrong"},
            {"aud": "https://other.example.test"},
        ):
            result = await invoke(client, flow, tokens, claims=change)
            assert result.status_code == 401 and not result.content
        forged = invocation(flow, tokens)
        forged["content"] += b" "
        assert (await client.post("/mcp", **forged)).status_code == 401
        del forged["headers"]["X-RiskHub-Interaction"]
        assert (await client.post("/mcp", **forged)).status_code == 401
        browser_only = await invoke(client, flow, {"access_token": flow.bearer})
        assert browser_only.status_code == 401
        spoofed = await invoke(client, flow, tokens, params={"workspace": deployment.data["workspace"]})
        assert spoofed.json()["error"]["code"] == -32602
        assert (await invoke(client, flow, {"access_token": tokens["access_token"] + "x"})).status_code == 401


async def test_disconnect_is_local_and_bound_to_signed_in_account(
    client_factory, db_session, deployment, flow, test_user_employee
):
    second_actor = Authorization(deployment, await enrolled(db_session, test_user_employee))
    async with client_factory(settings=deployment.settings) as client:
        first = await flow.link(client)
        second = await flow.link(client)
        from app.core.tokens import CSRF_TOKEN_COOKIE

        listing = await client.get(flow.root, headers=flow.headers)
        foreign = await client.get(flow.root, headers=second_actor.headers)
        assert foreign.json()["connections"] == []
        key = listing.json()["connections"][-1]["connection"]
        target = flow.root + "/" + key + "/disconnect"
        client.cookies.set(CSRF_TOKEN_COOKIE, second_actor.csrf)
        assert (await client.post(target, headers=second_actor.headers)).status_code == 404
        assert (await client.post(target, headers=flow.headers)).status_code == 403
        client.cookies.set(CSRF_TOKEN_COOKIE, flow.csrf)
        assert (await client.post(target, headers=flow.headers)).status_code == 204
        assert (await invoke(client, flow, first)).status_code == 401
        assert (await flow.token(client, refresh=first["refresh_token"])).status_code == 400
        assert (await invoke(client, flow, second)).status_code == 200
        assert (await client.get(flow.root, headers=flow.headers)).status_code == 200


async def test_ordinary_logout_preserves_link_but_logout_everywhere_ends_it(client_factory, deployment, flow):
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        assert (await client.post(flow.origin + "/api/v1/auth/logout", headers=flow.headers)).status_code == 200
        assert (await client.get(flow.root, headers=flow.headers)).status_code == 401
        assert (await invoke(client, flow, tokens)).status_code == 200
        next_browser = Authorization(deployment, flow.user)
        assert (
            await client.post(flow.origin + "/api/v1/auth/logout-all", headers=next_browser.headers)
        ).status_code == 200
        assert (await invoke(client, flow, tokens)).status_code == 401
        assert (await flow.token(client, refresh=tokens["refresh_token"])).status_code == 400


@pytest.mark.parametrize(
    "reason",
    [
        "local_recovery_completed",
        "local_password_reset",
        "replay_detected",
        "admin_revoke:42",
        "identity_access_changed",
    ],
)
async def test_account_security_cutoff_survives_reactivation(reason, client_factory, db_session, deployment, flow):
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        if reason == "identity_access_changed":
            flow.user.local_suspended = True
        await invalidate_user_authority(db=db_session, user=flow.user, reason=reason)
        await db_session.commit()
        flow.user.local_suspended = False
        await db_session.commit()
        assert (await invoke(client, flow, tokens)).status_code == 401
        assert (await flow.token(client, refresh=tokens["refresh_token"])).status_code == 400


@pytest.mark.parametrize("policy", ["required", "optional"])
async def test_enrolled_factor_is_always_required(policy, db_session, deployment, flow, client_factory):
    factor = LocalAuthFactor(
        user_id=flow.user.id,
        key_id="test",
        encrypted_seed="synthetic",
        confirmed_at=utc_now(),
    )
    db_session.add(factor)
    await db_session.commit()
    deployment.settings = deployment.settings.model_copy(update={"local_mfa_policy": policy})
    async with client_factory(settings=deployment.settings) as client:
        denied = await flow.begin(client)
        assert denied.status_code == 401
        assert await db_session.scalar(select(PluginConnection)) is None
        complete = Authorization(deployment, flow.user, factor=factor.generation)
        tokens = await complete.link(client)
        assert (await invoke(client, complete, tokens)).status_code == 200
        factor.generation = uuid4().hex
        await db_session.commit()
        assert (await invoke(client, complete, tokens)).status_code == 401


async def test_entra_link_requires_verified_exchange_and_installed_tenant(
    deployment, db_session, test_user, client_factory, monkeypatch
):
    import secrets

    from app.core.config import Settings
    from app.services.sso_token_service import VerifiedIdentity

    user = test_user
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
        cors_origins=[origin],
    )
    await deployment.approve(db_session)
    flow = Authorization(deployment, user, claims={})
    async with client_factory(settings=deployment.settings) as client:
        assert (await flow.decision(client)).status_code == 403
        await db_session.refresh(user)  # The refused transaction expired the simulated provider fixture.
        assert await db_session.scalar(select(PluginConnection)) is None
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
        tokens = await flow.link(client)
        result = await invoke(client, flow, tokens)
        assert result.json()["result"]["structuredContent"]["profile"] == "entra"
        deployment.identity.tenant_id = str(uuid4())
        await db_session.commit()
        assert (await invoke(client, flow, tokens)).status_code == 404
        assert (await flow.token(client, refresh=tokens["refresh_token"])).status_code == 400
        deployment.identity.tenant_id = tenant
        user.directory_sync_status = "directory_disabled"
        await db_session.commit()
        assert (await invoke(client, flow, tokens)).status_code == 401


async def test_eight_hour_web_limit_and_revocation_epoch(client_factory, db_session, deployment, flow):
    from datetime import timedelta

    from freezegun import freeze_time

    from app.integrations.mcp.policy import PolicyChange, change_policy
    from app.models.plugin import PluginPolicy

    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        with freeze_time(utc_now() + timedelta(hours=9), real_asyncio=True):
            assert (await client.get(flow.root, headers=flow.headers)).status_code == 401
            renewed = await flow.token(client, refresh=tokens["refresh_token"])
            assert renewed.status_code == 200
            assert (await invoke(client, flow, renewed.json())).status_code == 200
            policy = await db_session.get(PluginPolicy, 1)
            disabled = await change_policy(
                db_session,
                deployment.settings,
                flow.user,
                PolicyChange(action="disable", revision=policy.revision),
            )
            assert (await invoke(client, flow, renewed.json())).status_code == 404
            await change_policy(
                db_session,
                deployment.settings,
                flow.user,
                PolicyChange(action="enable", revision=disabled.revision),
            )
            assert (await invoke(client, flow, renewed.json())).status_code == 401
            assert (await flow.token(client, refresh=renewed.json()["refresh_token"])).status_code == 400


async def test_concurrent_refresh_is_single_use_and_replay_stops_family(async_engine, client_factory, deployment, flow):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker

    if async_engine.dialect.name != "postgresql":
        pytest.skip("Concurrent lock ordering requires the PostgreSQL lane")
    maker = async_sessionmaker(async_engine, expire_on_commit=False)

    async def independent_db():
        async with maker() as db:
            yield db

    async with client_factory(settings=deployment.settings, db_override=independent_db) as client:
        tokens = await flow.link(client)
        responses = await asyncio.wait_for(
            asyncio.gather(
                flow.token(client, refresh=tokens["refresh_token"]),
                flow.token(client, refresh=tokens["refresh_token"]),
            ),
            timeout=12,
        )
        assert sorted(response.status_code for response in responses) == [200, 400]
        issued = next(response.json() for response in responses if response.status_code == 200)
        assert (await invoke(client, flow, issued)).status_code == 401
        assert (await flow.token(client, refresh=issued["refresh_token"])).status_code == 400


async def test_discovery_and_call_reject_ambiguous_envelopes(client_factory, deployment, flow):
    version = "2026-07-28"
    meta = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientInfo": {"name": "synthetic", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    packet = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "server/discover",
        "params": {"_meta": meta},
    }
    headers = {"MCP-Protocol-Version": version, "Mcp-Method": "server/discover"}
    async with client_factory(settings=deployment.settings) as client:
        info = await client.post("/mcp", headers=headers, json=packet)
        assert version in info.json()["result"]["supportedVersions"]
        tokens = await flow.link(client)
        call = invocation(flow, tokens, params={"_meta": meta})
        call["headers"].update({**headers, "Mcp-Method": "tools/call", "Mcp-Name": "other"})
        assert (await client.post("/mcp", **call)).status_code == 400
        call["headers"]["Mcp-Name"] = "riskhub_identity"
        assert not (await client.post("/mcp", **call)).json()["result"]["isError"]
        for raw in [
            rb'{"jsonrpc":"2.0","method":"ping","id":"\ud800"}',
            b'{"jsonrpc":"2.0","method":"ping","id":1,"id":2}',
            b'{"jsonrpc":"2.0","method":"ping","id":1,"params":{"x":1e3000}}',
            b'{"jsonrpc":"2.0","method":"ping","id":1,"params":{"x":NaN}}',
            b"\xff",
        ]:
            response = await client.post("/mcp", content=raw, headers={"Content-Type": "application/json"})
            assert response.status_code == 400
        assert (
            await client.post("/mcp", json=packet, headers=[("Content-Type", "application/json")] * 2)
        ).status_code == 400
