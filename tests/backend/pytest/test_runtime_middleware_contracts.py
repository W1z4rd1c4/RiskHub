from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

PRODUCTION_SETTINGS = dict(
    debug=False,
    secret_key="test-secret-for-production-mode-123456",
    mock_auth_enabled=False,
    auth_mode="microsoft_sso",
    entra_tenant_id="00000000-0000-0000-0000-000000000000",
    entra_client_id="11111111-1111-1111-1111-111111111111",
    entra_client_secret="production-entra-client-secret",
    directory_provider="graph",
    entra_jit_provisioning_enabled=False,
    auth_sso_allow_email_link=False,
    refresh_token_migration_grace=False,
    access_token_expire_minutes=30,
    platform_admin_access_token_expire_minutes=15,
    cors_origins=["http://testserver"],
    allowed_hosts=["testserver"],
    database_url="postgresql+asyncpg://riskhub:tests@prod-db:5432/riskhub",
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "headers", "expected_status"),
    [
        ("GET", "/api/v1/activity-log?limit=1&limit=2", {}, 400),
        ("POST", "/api/v1/auth/login", {"Content-Type": "text/plain", "Content-Length": "1"}, 415),
    ],
)
async def test_protocol_guard_short_circuits_keep_runtime_headers(
    method: str,
    path: str,
    headers: dict[str, str],
    expected_status: int,
):
    app = create_app(Settings(**PRODUCTION_SETTINGS))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.request(
            method,
            path,
            headers={"Origin": "http://testserver", **headers},
            content=b"x" if method == "POST" else None,
        )

    assert response.status_code == expected_status
    assert response.headers["x-request-id"]
    assert response.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in response.headers
    assert response.headers["access-control-allow-credentials"] == "true"


def test_custom_middlewares_are_pure_asgi_not_base_http_middleware() -> None:
    from starlette.middleware.base import BaseHTTPMiddleware

    from app.middleware.auth_body_limit import AuthBodyLimitMiddleware
    from app.middleware.language import LanguageMiddleware
    from app.middleware.logging_context import LoggingContextMiddleware
    from app.middleware.rate_limit import RateLimitMiddleware
    from app.middleware.security_headers import SecurityHeadersMiddleware
    from app.middleware.security_protocol import ProtocolGuardMiddleware

    for middleware_cls in (
        AuthBodyLimitMiddleware,
        ProtocolGuardMiddleware,
        RateLimitMiddleware,
        LanguageMiddleware,
        SecurityHeadersMiddleware,
        LoggingContextMiddleware,
    ):
        assert not issubclass(middleware_cls, BaseHTTPMiddleware)


@pytest.mark.asyncio
async def test_request_decodes_jwt_and_resolves_client_ip_only_once(
    monkeypatch: pytest.MonkeyPatch,
    db_session,
    test_user_employee,
) -> None:
    from contextlib import asynccontextmanager

    from app.api import deps
    from app.core import security
    from app.core.client_ip import ClientIPResolver
    from app.middleware import logging_context as logging_mw
    from app.middleware.rate_limit import middleware as rate_limit_mw

    settings = Settings(**PRODUCTION_SETTINGS, trusted_proxies=["127.0.0.1"])
    app = create_app(settings)

    @asynccontextmanager
    async def shared_test_session():
        yield db_session

    app.state.db_sessionmaker = shared_test_session
    observed_state: dict[str, object] = {}

    @app.get("/api/v1/reports/_wave3b_probe")
    async def _probe(request_user=deps.Depends(deps.get_current_user), request=deps.Depends(deps._get_request)):
        observed_state["resolved_client_ip"] = getattr(request.state, "resolved_client_ip", None)
        observed_state["locale"] = getattr(request.state, "locale", None)
        return {"user_id": request_user.id}

    token = security.create_access_token(
        {
            "sub": test_user_employee.email,
            "user_id": test_user_employee.id,
            "token_version": test_user_employee.token_version,
        },
        settings=settings,
    )

    decode_calls = 0
    real_decode = security.decode_access_token

    def counting_decode(raw_token: str, *, settings: Settings | None = None):
        nonlocal decode_calls
        decode_calls += 1
        return real_decode(raw_token, settings=settings)

    resolve_calls = 0
    real_resolve = ClientIPResolver.resolve

    def counting_resolve(self, *, peer_ip: str | None, forwarded_for: str | None) -> str:
        nonlocal resolve_calls
        resolve_calls += 1
        return real_resolve(self, peer_ip=peer_ip, forwarded_for=forwarded_for)

    monkeypatch.setattr(security, "decode_access_token", counting_decode)
    monkeypatch.setattr(logging_mw, "decode_access_token", counting_decode)
    monkeypatch.setattr(rate_limit_mw, "decode_access_token", counting_decode)
    monkeypatch.setattr(deps, "decode_access_token", counting_decode)
    monkeypatch.setattr(ClientIPResolver, "resolve", counting_resolve)

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get(
                "/api/v1/reports/_wave3b_probe",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Forwarded-For": "198.51.100.77",
                    "Accept-Language": "cs-CZ,cs;q=0.9",
                },
            )
    finally:
        await app.state.db_engine.dispose()

    assert response.status_code == 200, response.text
    assert response.json() == {"user_id": test_user_employee.id}
    assert decode_calls == 1
    assert resolve_calls == 1
    assert observed_state["resolved_client_ip"] == "198.51.100.77"
    assert observed_state["locale"] == "cs"
    assert response.headers["content-language"] == "cs"
    assert response.headers["x-request-id"]
    assert response.headers["x-frame-options"] == "DENY"


def test_request_context_joins_multiple_x_forwarded_for_headers_per_rfc_9110() -> None:
    from app.core.client_ip import ClientIPResolver
    from app.middleware._request_context import get_or_resolve_client_ip_from_scope

    resolver = ClientIPResolver(["127.0.0.1"])
    scope = {
        "type": "http",
        "client": ("127.0.0.1", 44321),
        "headers": [
            (b"x-forwarded-for", b"203.0.113.5"),
            (b"x-forwarded-for", b"198.51.100.77"),
        ],
    }

    resolved = get_or_resolve_client_ip_from_scope(
        scope,
        resolver=resolver,
        trusted_proxies=("127.0.0.1",),
    )
    assert resolved == "198.51.100.77"


def test_decode_access_token_cached_returns_defensive_copy() -> None:
    from app.core import security
    from app.middleware._request_context import decode_access_token_cached

    settings = Settings(**PRODUCTION_SETTINGS)
    token = security.create_access_token({"sub": "user@example.com", "user_id": 42}, settings=settings)
    scope: dict[str, object] = {"type": "http"}

    first = decode_access_token_cached(scope, token, settings=settings)
    first["sub"] = "mutated@example.com"
    first["injected"] = True

    second = decode_access_token_cached(scope, token, settings=settings)
    assert second["sub"] == "user@example.com"
    assert "injected" not in second
    second["sub"] = "mutated-again@example.com"

    third = decode_access_token_cached(scope, token, settings=settings)
    assert third["sub"] == "user@example.com"
