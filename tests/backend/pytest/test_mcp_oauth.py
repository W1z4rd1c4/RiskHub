"""Private OAuth HTTP contract, both consent decisions and both grant types."""

import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.integrations.mcp.oauth import decode_access
from app.models.plugin import PluginConnection, PluginCredential, PluginEvent
from tests.backend.pytest import mcp_support

deployment = mcp_support.deployment
flow = mcp_support.flow
pytestmark = pytest.mark.asyncio


async def test_unconfigured_has_no_discovery_or_authorization(client_factory):
    async with client_factory() as client:
        for path in (
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            assert (await client.get(path)).status_code == 404
        assert (await client.get("/api/oauth/authorize")).status_code == 400
        assert (await client.post("/api/oauth/token")).status_code == 400


async def test_native_link_uses_browser_session_and_private_grant(client_factory, db_session, flow, deployment):
    async with client_factory(settings=deployment.settings) as client:
        metadata = (await client.get("/.well-known/oauth-authorization-server")).json()
        assert metadata["code_challenge_methods_supported"] == ["S256"]
        assert metadata["issuer"] == flow.origin
        assert metadata["authorization_response_iss_parameter_supported"] is True
        protected = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()
        assert protected["authorization_servers"] == [metadata["issuer"]]
        tokens = await flow.link(client)
        assert 0 < tokens["expires_in"] <= 300 and tokens["refresh_token"]
        claims = decode_access(deployment.settings, deployment.registration, tokens["access_token"])
        assert claims["aud"] == deployment.registration.resource
        data = await client.get(flow.root, headers=flow.headers)
        assert data.json()["pending"] is None
        assert data.json()["connections"][0]["connection"] == claims["sub"]
        assert tokens["access_token"] not in data.text
        assert tokens["refresh_token"] not in data.text
        credentials = (await db_session.scalars(select(PluginCredential))).all()
        assert len(credentials) == 2 and all(len(c.digest) == 64 for c in credentials)
        assert all(c.digest not in tokens.values() for c in credentials)
        events = (await db_session.scalars(select(PluginEvent))).all()
        assert [e.outcome for e in events] == ["approved", "linked"]
        assert all(e.user_id == flow.user.id and e.connection == claims["sub"] for e in events)
        web = await client.get(flow.root, headers={"authorization": "Bearer " + tokens["access_token"]})
        assert web.status_code == 401


async def test_refusal_and_stale_request_never_create_connection(client_factory, db_session, flow, deployment):
    async with client_factory(settings=deployment.settings) as client:
        cancelled = await flow.decision(client, approve=False)
        assert cancelled.status_code == 200
        fields = parse_qs(urlsplit(cancelled.json()["redirect_to"]).query)
        assert fields == {"error": ["access_denied"], "state": [flow.authorization["state"]], "iss": [flow.origin]}
        await flow.begin(client)
        again = await client.post(
            flow.root + "/consent",
            json={**flow.decision_body, "approve": True},
            headers=flow.headers,
        )
        assert again.status_code == 403
        assert await db_session.scalar(select(PluginConnection)) is None


async def test_strict_request_and_callback_allowlist(client_factory, flow, deployment):
    async with client_factory(settings=deployment.settings) as client:
        for change in (
            {"client_id": "foreign"},
            {"redirect_uri": deployment.registration.callback + "/extra"},
            {"resource": flow.origin},
            {"code_challenge_method": "plain"},
            {"code_challenge": "short"},
            {"scope": "riskhub.read offline_access root"},
            {"response_type": "token"},
            {"state": ""},
            {"login_hint": flow.user.email},
            {"workspace": "Synthetic"},
        ):
            result = await client.get(
                flow.origin + "/api/oauth/authorize",
                params={**flow.authorization, **change},
            )
            assert result.status_code == 400 and "location" not in result.headers
        code = await flow.code(client)
        for override in (
            {"resource": flow.origin},
            {"header": "Basic wrong"},
            {"code_verifier": secrets.token_urlsafe(48)},
            {"redirect_uri": flow.origin},
        ):
            assert (await flow.token(client, code=code, **override)).status_code == 400
        assert (await flow.token(client, code=code)).status_code == 200
        assert (await flow.token(client, code=code)).status_code == 400


async def test_renewal_rotates_and_replay_stops_the_family(client_factory, flow, deployment):
    async with client_factory(settings=deployment.settings) as client:
        first = await flow.link(client)
        rotated = await flow.token(client, refresh=first["refresh_token"])
        assert rotated.status_code == 200
        current = rotated.json()
        assert current["refresh_token"] != first["refresh_token"]
        assert (await flow.token(client, refresh=first["refresh_token"])).status_code == 400
        assert (await flow.token(client, refresh=current["refresh_token"])).status_code == 400
        assert (await client.get(flow.root, headers=flow.headers)).json()["connections"][0]["active"] is False


async def test_state_and_browser_request_are_protected_at_rest(client_factory, db_session, flow, deployment):
    from app.models.plugin import PluginLinkRequest

    async with client_factory(settings=deployment.settings) as client:
        pending = (await flow.begin(client)).json()["pending"]
        row = await db_session.get(PluginLinkRequest, pending["request_id"])
        assert flow.authorization["state"] not in row.uri and flow.authorization["code_challenge"] not in row.uri
        row.uri = row.uri[:8] + "_" + row.uri[9:] + "invalid"
        await db_session.flush()
        body = {"request_id": pending["request_id"], "approve": True}
        assert (await client.post(flow.root + "/consent", json=body, headers=flow.headers)).status_code == 403
        assert await db_session.scalar(select(PluginConnection)) is None


async def test_credentials_cannot_reach_protocol_diagnostics():
    import logging

    from app.core.logging_handlers import PrivateRequestFilter

    audit = PrivateRequestFilter()
    for path in ["/api/oauth/authorize", "/mcp"]:
        log = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            "%s %s %s %s %s",
            ("local", "GET", path + "?state=private", "1.1", 200),
            None,
        )
        assert audit.filter(log)
        assert path in log.getMessage() and "private" not in log.getMessage()
    log = logging.LogRecord("oauthlib.oauth2", logging.DEBUG, "", 0, "private %s", ("sensitive",), None)
    assert audit.filter(log) and "private" not in log.getMessage() and not log.args


async def test_web_proxies_publish_only_oauth_metadata():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    for name in ("frontend/nginx.conf", "scripts/deploy/templates/linux/nginx-site.conf.tmpl"):
        template = (root / name).read_text()
        assert "location = /mcp { return 404; }" in template
        assert template.index("oauth-authorization-server|oauth-protected-resource") < template.index("location ~ /\\.")
        assert "limit_except GET { deny all; }" in template
        if "linux" in name:
            oauth = template.split("location ^~ /api/oauth/ {", 1)[1].split("}", 1)[0]
            assert "access_log off;" in oauth and "proxy_pass http://__BACKEND_UPSTREAM__;" in oauth
        else:
            assert '"$request_method $uri $server_protocol"' in template


async def test_consent_is_origin_bound_and_records_only_safe_denials(client_factory, db_session, flow, deployment):
    async with client_factory(settings=deployment.settings) as client:
        requester = flow.user.id
        pending = (await flow.begin(client)).json()["pending"]
        decision = {"approve": True, "request_id": pending["request_id"]}
        for change in ({"Origin": "https://another.example.test"}, {"X-CSRF-Token": "unknown"}):
            result = await client.post(flow.root + "/consent", json=decision, headers={**flow.headers, **change})
            assert result.status_code == 403
        assert await db_session.scalar(select(PluginConnection)) is None
        denied = list((await db_session.scalars(select(PluginEvent))).all())
        assert len(denied) == 2
        assert all(e.user_id == requester and e.outcome == "denied" and e.target is None for e in denied)
        assert (await client.post(flow.root + "/consent", json=decision, headers=flow.headers)).status_code == 200
