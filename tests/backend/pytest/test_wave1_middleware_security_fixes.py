"""Regression tests for Wave 1 Track C security and middleware audit fixes."""

from __future__ import annotations

import asyncio
import datetime
import gzip
import ipaddress
import ssl
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, HTTPException, Request, Response
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints._collection import MAX_COLLECTION_QUERY_JSON_LENGTH, parse_collection_query
from app.api.v1.endpoints.reports._streaming import _stream_binary
from app.core.activity_logger import audit_logger, log_activity
from app.core.config import EntraConfidentialCredential, Settings
from app.core.exceptions import DomainError
from app.core.outbound_guard import (
    _ALLOW_PRIVATE_OVERRIDE,
    _PINNED_TARGET_IPS,
    DEFAULT_OUTBOUND_LIMITS,
    OutboundRequestError,
    _GuardedAsyncHTTPTransport,
    _GuardedNetworkBackend,
    build_outbound_client,
    guard_outbound_url,
    guard_resolved_outbound_url,
    guarded_get,
)
from app.core.proxy_policy import find_broad_trusted_proxy_entries
from app.i18n import get_locale_from_header
from app.main import create_app
from app.middleware.auth_body_limit import AuthBodyLimitMiddleware
from app.middleware.logging_context import LoggingContextMiddleware
from app.middleware.rate_limit import middleware as rate_limit_module
from app.middleware.rate_limit.middleware import RateLimitMiddleware
from app.middleware.rate_limit.policy import (
    PRINCIPAL_IP_RATE_LIMIT_PREFIXES,
    get_bucket_for_path,
    get_limit_for_path,
    resolve_rate_limit_rules,
)
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.models import Asset, Department, Process, Risk, Threat, User, Vendor
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.services._collection_contracts import (
    CollectionListingDefinition,
    CollectionQuery,
    execute_collection_export_with_definition,
    load_collection_export_models_with_definition,
)
from app.services._register_listings import (
    AssetListCriteria,
    ProcessListCriteria,
    ThreatListCriteria,
    build_asset_listing,
    build_process_listing,
    build_threat_listing,
)
from app.services._reporting.tabular import _sanitize_csv_cell, generate_tabular_csv
from app.services.report_export_limits import MAX_SYNC_EXPORT_ROWS
from app.services.vendor_reporting_service import VendorReportingService

PRODUCTION_SECRET = "test-secret-for-wave1-track-c-123456"
PRODUCTION_DATABASE_URL = "postgresql+asyncpg://riskhub:tests@prod-db:5432/riskhub"


def _production_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "debug": False,
        "secret_key": PRODUCTION_SECRET,
        "mock_auth_enabled": False,
        "auth_mode": "microsoft_sso",
        "entra_tenant_id": "00000000-0000-0000-0000-000000000000",
        "entra_client_id": "11111111-1111-1111-1111-111111111111",
        "entra_client_secret": "production-entra-client-secret",
        "directory_provider": "graph",
        "entra_jit_provisioning_enabled": False,
        "auth_sso_allow_email_link": False,
        "refresh_token_migration_grace": False,
        "access_token_expire_minutes": 30,
        "platform_admin_access_token_expire_minutes": 15,
        "cors_origins": ["http://testserver"],
        "allowed_hosts": ["testserver"],
        "database_url": PRODUCTION_DATABASE_URL,
    }
    values.update(overrides)
    return Settings(**values)


# ---------------------------------------------------------------------------
# C-A1-15: /api/v1/users/{user_id}/recovery body cap & Referrer-Policy
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a1_15_recovery_path_has_16kib_body_cap_and_no_referrer_headers() -> None:
    app = FastAPI()
    app.state.settings = Settings(debug=True, secret_key=PRODUCTION_SECRET)
    app.add_middleware(AuthBodyLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, enable_hsts=False)

    @app.post("/api/v1/users/{user_id}/recovery")
    async def _recovery(user_id: int) -> dict[str, int]:
        return {"user_id": user_id}

    @app.get("/api/v1/custom-no-referrer")
    async def _custom_no_referrer() -> Response:
        return Response(content="ok", headers={"Referrer-Policy": "no-referrer"})

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        ok = await client.post("/api/v1/users/42/recovery", json={"reason": "reset"})
        assert ok.status_code == 200
        assert ok.headers["referrer-policy"] == "no-referrer"
        assert ok.headers["cache-control"] == "no-store"

        oversized = await client.post(
            "/api/v1/users/42/recovery",
            content=b"x" * 16_385,
            headers={"Content-Type": "application/json"},
        )
        assert oversized.status_code == 413
        assert oversized.headers["referrer-policy"] == "no-referrer"
        assert oversized.headers["cache-control"] == "no-store"

        async def _chunked():
            yield b"a" * 10_000
            yield b"b" * 7_000

        oversized_chunked = await client.post(
            "/api/v1/users/42/recovery",
            content=_chunked(),
            headers={"Content-Type": "application/json"},
        )
        assert oversized_chunked.status_code == 413
        assert oversized_chunked.headers["referrer-policy"] == "no-referrer"

        preserved = await client.get("/api/v1/custom-no-referrer")
        assert preserved.status_code == 200
        assert preserved.headers["referrer-policy"] == "no-referrer"


# ---------------------------------------------------------------------------
# C-A5-01: RateLimitMiddleware must not catch downstream call_next exceptions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("exc_type", [RuntimeError, OSError, TimeoutError])
@pytest.mark.parametrize("fail_closed", [True, False])
async def test_c_a5_01_downstream_errors_propagate_and_never_rerun_call_next(
    exc_type: type[Exception],
    fail_closed: bool,
) -> None:
    class _AllowingRedis:
        async def eval(self, *_args, **_kwargs):
            return 1, 0

    settings = Settings(
        debug=False,
        secret_key=PRODUCTION_SECRET,
        rate_limit_fail_closed_on_backend_error=fail_closed,
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_AllowingRedis(), settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True, limits={"default": (10, 60)})

    calls = 0

    async def failing_downstream(_request: Request) -> Response:
        nonlocal calls
        calls += 1
        raise exc_type("downstream failure")

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/risks",
        "raw_path": b"/api/v1/risks",
        "query_string": b"",
        "headers": [],
        "client": ("198.51.100.10", 12345),
        "server": ("testserver", 80),
        "app": app,
    }
    request = Request(scope)

    with pytest.raises(exc_type, match="downstream failure"):
        await middleware.dispatch(request, failing_downstream)

    assert calls == 1


# ---------------------------------------------------------------------------
# C-A5-03: Outbound guard IP pinning, CGNAT/non-global, fail-closed allowlist, max_bytes
# ---------------------------------------------------------------------------


def test_c_a5_03_empty_allowlist_fails_closed() -> None:
    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET, outbound_allowed_hosts=[])
    with pytest.raises(OutboundRequestError, match="allowlist is empty"):
        guard_outbound_url(url="https://example.com/resource", settings=settings)


@pytest.mark.parametrize(
    "blocked_ip",
    [
        "100.64.0.1",
        "100.127.255.254",
        "192.0.2.1",
        "224.0.0.1",
        "::ffff:100.64.0.1",
        "::ffff:10.0.0.1",
        "fc00::1",
    ],
)
@pytest.mark.asyncio
async def test_c_a5_03_blocks_cgnat_and_non_global_ips(
    monkeypatch: pytest.MonkeyPatch,
    blocked_ip: str,
) -> None:
    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET)
    literal_host = f"[{blocked_ip}]" if ":" in blocked_ip else blocked_ip

    with pytest.raises(OutboundRequestError, match="Private/local outbound destination is blocked"):
        guard_outbound_url(
            url=f"http://{literal_host}/probe",
            settings=settings,
            allowed_hosts=[blocked_ip],
        )

    async def _resolve(_host: str) -> set[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return {ipaddress.ip_address(blocked_ip)}

    monkeypatch.setattr("app.core.outbound_guard.resolve_outbound_ips", _resolve)
    with pytest.raises(OutboundRequestError, match="resolves to blocked IP"):
        await guard_resolved_outbound_url(
            url="https://graph.microsoft.com/v1.0/users",
            settings=settings,
            allowed_hosts=["graph.microsoft.com"],
        )


@pytest.mark.parametrize("localhost_variant", ["localhost", "sub.localhost", "api.sub.localhost", "SUB.LOCALHOST."])
def test_c_a5_03_blocks_localhost_subdomains(localhost_variant: str) -> None:
    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET)
    with pytest.raises(OutboundRequestError, match="Private/local outbound destination is blocked"):
        guard_outbound_url(
            url=f"http://{localhost_variant}/probe",
            settings=settings,
            allowed_hosts=["localhost", localhost_variant],
        )


def _write_transient_self_signed_cert(tmp_path: Path, *, dns_name: str) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(dns_name)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / f"{dns_name}.crt"
    key_path = tmp_path / f"{dns_name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


@pytest.mark.asyncio
async def test_c_a5_03_guarded_get_preserves_logical_hostname_and_pins_ip_via_contextvar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET)
    resolutions = 0

    async def _resolve(host: str) -> set[ipaddress.IPv4Address]:
        nonlocal resolutions
        resolutions += 1
        assert host == "graph.microsoft.com"
        return {ipaddress.IPv4Address("8.8.8.8")}

    monkeypatch.setattr("app.core.outbound_guard.resolve_outbound_ips", _resolve)

    captured: list[
        tuple[httpx.Request, dict[tuple[str, int], ipaddress.IPv4Address | ipaddress.IPv6Address] | None]
    ] = []

    class _CapturingHTTPTransport(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            captured.append((request, _PINNED_TARGET_IPS.get()))
            return httpx.Response(200, json={"ok": True}, request=request)

    async with httpx.AsyncClient(transport=_CapturingHTTPTransport()) as client:
        response = await guarded_get(
            client,
            url="https://graph.microsoft.com/v1.0/users",
            settings=settings,
            allowed_hosts=["graph.microsoft.com"],
        )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert str(response.url) == "https://graph.microsoft.com/v1.0/users"
    assert resolutions == 1
    assert len(captured) == 1
    assert str(captured[0][0].url) == "https://graph.microsoft.com/v1.0/users"
    assert captured[0][1] == {("graph.microsoft.com", 443): ipaddress.IPv4Address("8.8.8.8")}
    assert _PINNED_TARGET_IPS.get() is None
    assert _ALLOW_PRIVATE_OVERRIDE.get() is None


@pytest.mark.asyncio
async def test_c_a5_03_keepalive_tls_pool_isolates_different_hostnames_sharing_pinned_ip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cert_path, key_path = _write_transient_self_signed_cert(tmp_path, dns_name="graph.microsoft.com")
    server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ssl.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    observed_sni: list[str | None] = []

    def _on_sni(_sock: ssl.SSLSocket, server_name: str | None, _ctx: ssl.SSLContext) -> None:
        observed_sni.append(server_name)

    server_ssl.sni_callback = _on_sni

    accepted_connections = 0
    served_paths: list[str] = []

    async def _handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal accepted_connections
        accepted_connections += 1
        try:
            while True:
                request_line = await reader.readline()
                if not request_line:
                    break
                parts = request_line.decode("ascii", errors="replace").split()
                path = parts[1] if len(parts) >= 2 else "/"
                served_paths.append(path)
                while True:
                    header_line = await reader.readline()
                    if header_line in (b"\r\n", b"\n", b""):
                        break
                body = f"ok:{path}".encode("utf-8")
                writer.write(
                    b"HTTP/1.1 200 OK\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode("ascii")
                    + b"Connection: keep-alive\r\n\r\n"
                    + body
                )
                await writer.drain()
        except (ConnectionError, OSError, ssl.SSLError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(_handle_client, host="127.0.0.1", port=0, ssl=server_ssl)
    port = server.sockets[0].getsockname()[1]

    resolutions: list[str] = []

    async def _resolve(host: str) -> set[ipaddress.IPv4Address]:
        resolutions.append(host)
        return {ipaddress.IPv4Address("8.8.8.8")}

    monkeypatch.setattr("app.core.outbound_guard.resolve_outbound_ips", _resolve)

    client_ssl = ssl.create_default_context(cafile=str(cert_path))
    transport = _GuardedAsyncHTTPTransport(allow_private=False, verify=client_ssl)
    network_backend = transport._pool._network_backend
    assert isinstance(network_backend, _GuardedNetworkBackend)
    real_connect_tcp = network_backend._backend.connect_tcp
    dialed_targets: list[tuple[str, int]] = []

    async def _redirect_pinned_public_ip_to_loopback(host: str, target_port: int, **kwargs: object):
        dialed_targets.append((host, target_port))
        assert host == "8.8.8.8"
        return await real_connect_tcp("127.0.0.1", target_port, **kwargs)

    monkeypatch.setattr(network_backend._backend, "connect_tcp", _redirect_pinned_public_ip_to_loopback)

    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET, outbound_allow_private_destinations=False)
    try:
        async with httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(5.0),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            first = await guarded_get(
                client,
                url=f"https://graph.microsoft.com:{port}/first",
                settings=settings,
                allowed_hosts=["graph.microsoft.com", "other.example.com"],
            )
            assert first.status_code == 200
            assert first.text == "ok:/first"
            assert str(first.url) == f"https://graph.microsoft.com:{port}/first"
            assert resolutions == ["graph.microsoft.com"]
            assert dialed_targets == [("8.8.8.8", port)]

            second_same_host = await guarded_get(
                client,
                url=f"https://graph.microsoft.com:{port}/second",
                settings=settings,
                allowed_hosts=["graph.microsoft.com", "other.example.com"],
            )
            assert second_same_host.status_code == 200
            assert second_same_host.text == "ok:/second"
            assert accepted_connections == 1

            with pytest.raises(httpx.ConnectError) as exc_info:
                await guarded_get(
                    client,
                    url=f"https://other.example.com:{port}/other",
                    settings=settings,
                    allowed_hosts=["graph.microsoft.com", "other.example.com"],
                )
            assert isinstance(exc_info.value.__cause__, ssl.SSLCertVerificationError) or "certificate" in str(
                exc_info.value
            ).lower()
    finally:
        server.close()
        await server.wait_closed()

    assert observed_sni == ["graph.microsoft.com", "other.example.com"]
    assert dialed_targets == [("8.8.8.8", port), ("8.8.8.8", port)]
    assert "/other" not in served_paths


@pytest.mark.asyncio
async def test_c_a5_03_build_outbound_client_preserves_limits_and_honors_allow_private_override() -> None:
    async def _handle_http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readline()
            while True:
                line = await reader.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
            body = b'{"ok":true}'
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n".encode("ascii")
                + b"Connection: close\r\n\r\n"
                + body
            )
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(_handle_http, host="127.0.0.1", port=0)
    port = server.sockets[0].getsockname()[1]
    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET, outbound_allow_private_destinations=False)

    try:
        async with build_outbound_client(settings=settings, timeout_seconds=5.0) as client:
            assert isinstance(client._transport, _GuardedAsyncHTTPTransport)
            pool = client._transport._pool
            assert pool._max_connections == DEFAULT_OUTBOUND_LIMITS.max_connections == 100
            assert pool._max_keepalive_connections == DEFAULT_OUTBOUND_LIMITS.max_keepalive_connections == 20
            assert pool._keepalive_expiry == DEFAULT_OUTBOUND_LIMITS.keepalive_expiry == 5.0

            ok = await guarded_get(
                client,
                url=f"http://127.0.0.1:{port}/health",
                settings=settings,
                allowed_hosts=["127.0.0.1"],
                allow_private=True,
            )
            assert ok.status_code == 200
            assert ok.json() == {"ok": True}
            assert _ALLOW_PRIVATE_OVERRIDE.get() is None

            with pytest.raises(OutboundRequestError, match="Private/local outbound destination is blocked"):
                await guarded_get(
                    client,
                    url=f"http://127.0.0.1:{port}/health",
                    settings=settings,
                    allowed_hosts=["127.0.0.1"],
                    allow_private=False,
                )

        async with build_outbound_client(settings=settings, timeout_seconds=5.0, allow_private=True) as private_client:
            assert isinstance(private_client._transport, _GuardedAsyncHTTPTransport)
            backend = private_client._transport._pool._network_backend
            assert isinstance(backend, _GuardedNetworkBackend)
            assert backend._allow_private is True
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_c_a5_03_guarded_network_backend_blocks_cgnat_and_unix_sockets() -> None:
    backend = _GuardedNetworkBackend(allow_private=False)
    with pytest.raises(OutboundRequestError, match="blocked IP"):
        await backend.connect_tcp("100.64.0.5", 443)
    with pytest.raises(OutboundRequestError, match="Unix domain socket"):
        await backend.connect_unix_socket("/var/run/docker.sock")

    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET)
    async with build_outbound_client(settings=settings, timeout_seconds=5.0) as client:
        assert isinstance(client._transport, httpx.AsyncHTTPTransport)


@pytest.mark.asyncio
async def test_c_a5_03_guarded_get_enforces_streaming_response_max_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(debug=False, secret_key=PRODUCTION_SECRET)

    async def _resolve(_host: str) -> set[ipaddress.IPv4Address]:
        return {ipaddress.IPv4Address("8.8.8.8")}

    monkeypatch.setattr("app.core.outbound_guard.resolve_outbound_ips", _resolve)

    # 1. Oversized Content-Length rejected immediately
    def _large_header(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "4096"}, content=b"x" * 16)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_large_header)) as client:
        with pytest.raises(OutboundRequestError, match="maximum allowed size"):
            await guarded_get(
                client,
                url="https://graph.microsoft.com/v1.0/users",
                settings=settings,
                allowed_hosts=["graph.microsoft.com"],
                max_bytes=128,
            )

    # 2. Oversized chunked stream without Content-Length rejected during streaming
    class _ChunkedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(10):
                yield b"a" * 64

    def _chunked_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_ChunkedStream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(_chunked_handler)) as client:
        with pytest.raises(OutboundRequestError, match="maximum allowed size"):
            await guarded_get(
                client,
                url="https://graph.microsoft.com/v1.0/users",
                settings=settings,
                allowed_hosts=["graph.microsoft.com"],
                max_bytes=128,
            )

    # 3. Gzip bomb rejected once decompressed bytes exceed max_bytes
    bomb = gzip.compress(b"z" * 1024)

    def _gzip_bomb(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=bomb)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_gzip_bomb)) as client:
        with pytest.raises(OutboundRequestError, match="maximum allowed size"):
            await guarded_get(
                client,
                url="https://graph.microsoft.com/v1.0/users",
                settings=settings,
                allowed_hosts=["graph.microsoft.com"],
                max_bytes=128,
            )

    # 4. Small gzip response decodes cleanly
    small_gzip = gzip.compress(b'{"items": [1, 2, 3]}')

    def _small_gzip(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-encoding": "gzip", "content-type": "application/json"},
            content=small_gzip,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_small_gzip)) as client:
        ok = await guarded_get(
            client,
            url="https://graph.microsoft.com/v1.0/users",
            settings=settings,
            allowed_hosts=["graph.microsoft.com"],
            max_bytes=512,
        )
    assert ok.json() == {"items": [1, 2, 3]}


# ---------------------------------------------------------------------------
# C-A5-04: Deferred SIEM emission bound to SQLAlchemy transaction commit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_04_siem_emission_deferred_until_commit_and_discarded_on_rollback(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emitted: list[tuple[str, dict[str, object]]] = []

    def _capture(event: str, **kwargs: object) -> None:
        emitted.append((event, dict(kwargs)))

    monkeypatch.setattr(audit_logger, "info", _capture)

    # 1. Rolled-back transaction emits nothing
    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=1001,
        entity_name="Phantom Risk",
        action=ActivityAction.CREATE,
    )
    assert emitted == []
    await db_session.rollback()
    assert emitted == []

    # 2. Outer + rolled-back savepoint + outer -> only outer events emit on commit
    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=1002,
        entity_name="Outer Before",
        action=ActivityAction.CREATE,
    )
    try:
        async with db_session.begin_nested():
            await log_activity(
                db_session,
                entity_type=ActivityEntityType.RISK,
                entity_id=1003,
                entity_name="Savepoint Aborted",
                action=ActivityAction.DELETE,
            )
            raise RuntimeError("abort savepoint")
    except RuntimeError:
        pass

    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=1004,
        entity_name="Outer After",
        action=ActivityAction.UPDATE,
    )
    assert emitted == []
    await db_session.commit()
    assert [payload["entity_id"] for _, payload in emitted] == [1002, 1004]
    emitted.clear()

    # 3. Committed savepoint inside rolled-back outer transaction emits nothing
    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=1005,
        entity_name="Outer Rollback",
        action=ActivityAction.CREATE,
    )
    async with db_session.begin_nested():
        await log_activity(
            db_session,
            entity_type=ActivityEntityType.RISK,
            entity_id=1006,
            entity_name="Committed Savepoint",
            action=ActivityAction.UPDATE,
        )
    assert emitted == []
    await db_session.rollback()
    assert emitted == []


@pytest.mark.asyncio
async def test_c_a5_04_session_close_without_rollback_discards_pending_siem_events(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emitted: list[tuple[str, dict[str, object]]] = []

    def _capture(event: str, **kwargs: object) -> None:
        emitted.append((event, dict(kwargs)))

    monkeypatch.setattr(audit_logger, "info", _capture)

    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=501,
        entity_name="Closed Without Rollback",
        action=ActivityAction.CREATE,
    )
    await db_session.close()
    assert emitted == []

    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=502,
        entity_name="Committed After Close",
        action=ActivityAction.CREATE,
    )
    await db_session.commit()

    assert [payload["entity_id"] for _, payload in emitted] == [502]


# ---------------------------------------------------------------------------
# C-A5-05: Export rate limits, Cache-Control/Pragma headers, bounded ORM fetch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/risks/export",
        "/api/v1/controls/export",
        "/api/v1/kris/export",
        "/api/v1/issues/export",
        "/api/v1/vendors/export",
        "/api/v1/processes/export",
        "/api/v1/assets/export",
        "/api/v1/threats/export",
        "/api/v1/vendor-reports/annual",
        "/api/v1/vendor-reports/dora-register",
    ],
)
def test_c_a5_05_csv_export_endpoints_have_strict_rate_limit_buckets(path: str) -> None:
    rules = resolve_rate_limit_rules(_production_settings())
    assert get_limit_for_path(rules, path) == (5, 60)
    assert get_bucket_for_path(rules, path) != "default"
    assert any(path.startswith(prefix) for prefix in PRINCIPAL_IP_RATE_LIMIT_PREFIXES)


def test_c_a5_05_vendor_reports_capabilities_is_not_throttled_to_export_bucket() -> None:
    rules = resolve_rate_limit_rules(_production_settings())
    path = "/api/v1/vendor-reports/capabilities"
    assert get_limit_for_path(rules, path) == (200, 60)
    assert get_bucket_for_path(rules, path) == "default"
    assert not any(path.startswith(prefix) for prefix in PRINCIPAL_IP_RATE_LIMIT_PREFIXES)


def test_c_a5_05_stream_binary_sets_no_store_cache_headers() -> None:
    response = _stream_binary(
        filename_base="vendor-dora-register",
        export_format="csv",
        content_bytes=b"col\r\nval\r\n",
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


@pytest.mark.asyncio
async def test_c_a5_05_vendor_report_http_response_includes_cache_control_and_pragma(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    db_session.add(
        Vendor(
            name="Cache Header Vendor",
            process="IT",
            subprocess=None,
            department_id=test_department.id,
            outsourcing_owner_user_id=test_user_cro.id,
            vendor_type="ict",
            risk_score_1_5=3,
            supports_important_core_insurance_function=False,
            dora_relevant=True,
            is_significant_vendor=False,
            has_alternative_providers=False,
            status="active",
        )
    )
    await db_session.commit()

    response = await client_cro.get("/api/v1/vendor-reports/annual?year=2026&format=csv")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


@pytest.mark.asyncio
async def test_c_a5_05_collection_and_vendor_exports_bound_sql_fetch() -> None:
    class _ScalarResult:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def scalars(self) -> _ScalarResult:
            return self

        def unique(self) -> _ScalarResult:
            return self

        def all(self) -> list[object]:
            return self._rows

    oversized = [object()] * (MAX_SYNC_EXPORT_ROWS + 1)

    async def _serialize(models: list[object]) -> list[object]:
        return models

    definition = CollectionListingDefinition(
        capabilities=None,
        serialize_items=_serialize,
    )

    db_exec = AsyncMock()
    db_exec.execute.return_value = _ScalarResult(oversized)
    with pytest.raises(DomainError) as exc_exec:
        await execute_collection_export_with_definition(
            db=db_exec,
            query=CollectionQuery(),
            ordered_query=select(Risk),
            definition=definition,
        )
    assert exc_exec.value.status_code == 413
    assert db_exec.execute.await_args.args[0]._limit_clause.value == MAX_SYNC_EXPORT_ROWS + 1

    db_load = AsyncMock()
    db_load.execute.return_value = _ScalarResult(oversized)
    with pytest.raises(DomainError) as exc_load:
        await load_collection_export_models_with_definition(
            db=db_load,
            query=CollectionQuery(),
            ordered_query=select(Risk),
            definition=definition,
        )
    assert exc_load.value.status_code == 413
    assert db_load.execute.await_args.args[0]._limit_clause.value == MAX_SYNC_EXPORT_ROWS + 1

    fake_user = SimpleNamespace(
        id=1,
        department_id=1,
        role=SimpleNamespace(
            name="cro",
            is_active=True,
            permissions=[
                SimpleNamespace(permission=SimpleNamespace(resource="vendors", action="read")),
            ],
        ),
        access_scope=SimpleNamespace(value="all"),
    )

    db_annual = AsyncMock()
    db_annual.execute.return_value = _ScalarResult(oversized)
    with pytest.raises(DomainError) as exc_annual:
        await VendorReportingService.build_annual_report(db_annual, year=2026, current_user=fake_user)
    assert exc_annual.value.status_code == 413
    assert db_annual.execute.await_args.args[0]._limit_clause.value == MAX_SYNC_EXPORT_ROWS + 1

    db_dora = AsyncMock()
    db_dora.execute.return_value = _ScalarResult(oversized)
    with pytest.raises(DomainError) as exc_dora:
        await VendorReportingService.build_dora_register(db_dora, current_user=fake_user)
    assert exc_dora.value.status_code == 413
    assert db_dora.execute.await_args.args[0]._limit_clause.value == MAX_SYNC_EXPORT_ROWS + 1


@pytest.mark.asyncio
async def test_c_a5_05_ict_register_exports_preflight_bound_sql_before_hydration(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ScalarIdsResult:
        def __init__(self, ids: list[int]) -> None:
            self._ids = ids

        def scalars(self) -> _ScalarIdsResult:
            return self

        def all(self) -> list[int]:
            return self._ids

    oversized_ids = list(range(1, MAX_SYNC_EXPORT_ROWS + 2))
    cro_user = SimpleNamespace(
        id=1,
        department_id=1,
        role=SimpleNamespace(
            name="cro",
            is_active=True,
            permissions=[
                SimpleNamespace(permission=SimpleNamespace(resource="assets", action="read")),
                SimpleNamespace(permission=SimpleNamespace(resource="processes", action="read")),
                SimpleNamespace(permission=SimpleNamespace(resource="threats", action="read")),
            ],
        ),
        access_scope=SimpleNamespace(value="all"),
    )

    for listing_fn, criteria in (
        (build_asset_listing, AssetListCriteria()),
        (build_process_listing, ProcessListCriteria()),
        (build_threat_listing, ThreatListCriteria()),
    ):
        db_mock = AsyncMock()
        db_mock.execute.return_value = _ScalarIdsResult(oversized_ids)
        with pytest.raises(DomainError) as exc_info:
            await listing_fn(
                db_mock,
                current_user=cro_user,
                criteria=criteria,
                max_rows=MAX_SYNC_EXPORT_ROWS,
            )
        assert exc_info.value.status_code == 413
        assert db_mock.execute.await_count == 1
        assert db_mock.execute.await_args.args[0]._limit_clause.value == MAX_SYNC_EXPORT_ROWS + 1

    # End-to-end HTTP 413 enforcement on /assets/export, /processes/export, /threats/export
    db_session.add_all(
        [
            Asset(
                name="Bounded Asset 1",
                owning_department_id=test_department.id,
                business_owner_user_id=test_user_cro.id,
                ict_owner_user_id=test_user_cro.id,
            ),
            Asset(
                name="Bounded Asset 2",
                owning_department_id=test_department.id,
                business_owner_user_id=test_user_cro.id,
                ict_owner_user_id=test_user_cro.id,
            ),
            Process(
                f_code="F9901",
                l0_area="Core",
                l1_process="Bounded Process 1",
                owning_department_id=test_department.id,
                process_owner_user_id=test_user_cro.id,
            ),
            Process(
                f_code="F9902",
                l0_area="Core",
                l1_process="Bounded Process 2",
                owning_department_id=test_department.id,
                process_owner_user_id=test_user_cro.id,
            ),
            Threat(name="Bounded Threat 1", category="availability", threat_steward_user_id=test_user_cro.id),
            Threat(name="Bounded Threat 2", category="physical", threat_steward_user_id=test_user_cro.id),
        ]
    )
    await db_session.commit()

    monkeypatch.setattr("app.api.v1.endpoints.assets.crud.MAX_SYNC_EXPORT_ROWS", 1)
    monkeypatch.setattr("app.api.v1.endpoints.processes.crud.MAX_SYNC_EXPORT_ROWS", 1)
    monkeypatch.setattr("app.api.v1.endpoints.threats.crud.MAX_SYNC_EXPORT_ROWS", 1)

    for export_path in ("/api/v1/assets/export", "/api/v1/processes/export", "/api/v1/threats/export"):
        too_many = await client_cro.get(export_path)
        assert too_many.status_code == 413, f"Expected 413 for {export_path}, got {too_many.status_code}"

    # Narrowing a direct SQL filter below the cap succeeds with 200 CSV
    narrowed_threat = await client_cro.get("/api/v1/threats/export", params={"categories": ["availability"]})
    assert narrowed_threat.status_code == 200
    assert "Bounded Threat 1" in narrowed_threat.text


# ---------------------------------------------------------------------------
# C-A5-08: create_app honors custom rate_limit_limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_08_create_app_honors_custom_rate_limit_limits() -> None:
    app = create_app(
        _production_settings(
            rate_limit_limits={"/api/v1/livez": (2, 60)},
        )
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.get("/api/v1/livez")
        second = await client.get("/api/v1/livez")
        third = await client.get("/api/v1/livez")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429


# ---------------------------------------------------------------------------
# C-A5-09: Global request body cap & JSON query length/recursion guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_09_global_request_body_cap_enforced_for_general_routes() -> None:
    app = FastAPI()
    app.add_middleware(AuthBodyLimitMiddleware, auth_max_bytes=16_384, default_max_bytes=2 * 1024 * 1024)

    @app.post("/api/v1/items")
    async def _create_item(request: Request) -> dict[str, int]:
        body = await request.body()
        return {"size": len(body)}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        small = await client.post("/api/v1/items", content=b"x" * 1024)
        assert small.status_code == 200
        assert small.json() == {"size": 1024}

        too_large = await client.post("/api/v1/items", content=b"x" * (2 * 1024 * 1024 + 1))
        assert too_large.status_code == 413
        assert too_large.json()["detail"] == "Request payload too large"

        async def _chunked_over_2mib():
            chunk = b"y" * (512 * 1024)
            for _ in range(5):
                yield chunk

        chunked_too_large = await client.post("/api/v1/items", content=_chunked_over_2mib())
        assert chunked_too_large.status_code == 413


@pytest.mark.asyncio
async def test_c_a5_09_mid_body_http_disconnect_returns_499_under_base_http_middleware() -> None:
    app = FastAPI()
    app.state.settings = Settings(debug=True, secret_key=PRODUCTION_SECRET)
    app.add_middleware(AuthBodyLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, enable_hsts=False)

    @app.post("/api/v1/items")
    async def _create_item(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    messages = iter(
        [
            {"type": "http.request", "body": b"partial-chunk", "more_body": True},
            {"type": "http.disconnect"},
        ]
    )

    async def _receive() -> dict[str, object]:
        return next(messages, {"type": "http.disconnect"})

    sent: list[dict[str, object]] = []

    async def _send(message: dict[str, object]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/items",
        "raw_path": b"/api/v1/items",
        "query_string": b"",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 55555),
        "server": ("testserver", 80),
    }

    await app(scope, _receive, _send)

    start_messages = [msg for msg in sent if msg["type"] == "http.response.start"]
    assert len(start_messages) == 1
    assert start_messages[0]["status"] == 499


def test_c_a5_09_parse_collection_query_bounds_length_and_catches_recursion_error() -> None:
    oversized_filters = '{"k":"' + ("a" * MAX_COLLECTION_QUERY_JSON_LENGTH) + '"}'
    with pytest.raises(HTTPException) as exc_len:
        parse_collection_query(filters=oversized_filters)
    assert exc_len.value.status_code == 422

    oversized_sort = '{"field":"' + ("a" * MAX_COLLECTION_QUERY_JSON_LENGTH) + '"}'
    with pytest.raises(HTTPException) as exc_sort_len:
        parse_collection_query(sort=oversized_sort)
    assert exc_sort_len.value.status_code == 422

    # Deeply nested JSON under the length cap triggers RecursionError in json.loads
    deeply_nested = "[" * 2000 + "]" * 2000
    assert len(deeply_nested) <= MAX_COLLECTION_QUERY_JSON_LENGTH
    with pytest.raises(HTTPException) as exc_rec:
        parse_collection_query(filters=deeply_nested)
    assert exc_rec.value.status_code == 422

    with pytest.raises(HTTPException) as exc_sort_rec:
        parse_collection_query(sort=deeply_nested)
    assert exc_sort_rec.value.status_code == 422


# ---------------------------------------------------------------------------
# C-A5-11: CIDR overlap & prefix-length broad trusted proxy detection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "broad_entry",
    [
        "0.0.0.0/0",
        "0.0.0.0/1",
        "128.0.0.0/1",
        "::/0",
        "::/1",
        "8000::/1",
        "10.0.0.0/8",
        "10.0.0.0/9",
        "10.0.0.0/16",
        "100.64.0.0/10",
        "172.16.0.0/12",
        "172.16.0.0/13",
        "192.168.0.0/16",
        "192.168.0.0/17",
        "fc00::/7",
        "fd00::/8",
        "fd00::/9",
        "8.0.0.0/8",
        "2001:db8::/32",
        "::ffff:0.0.0.0/96",
        "::ffff:10.0.0.0/104",
        "::ffff:172.16.0.0/108",
        "::ffff:192.168.0.0/112",
        "::ffff:100.64.0.0/106",
        "::ffff:0:0/80",
        "::/64",
    ],
)
def test_c_a5_11_broad_trusted_proxy_entries_flagged(broad_entry: str) -> None:
    assert find_broad_trusted_proxy_entries([broad_entry]) == [broad_entry]


@pytest.mark.parametrize(
    "narrow_entry",
    [
        "127.0.0.1",
        "127.0.0.1/32",
        "::1",
        "::1/128",
        "::ffff:127.0.0.1/128",
        "::ffff:127.0.0.1",
        "::ffff:192.168.10.0/120",
        "10.0.1.5/32",
        "172.31.255.10/32",
        "172.31.255.0/24",
        "172.31.254.0/24",
        "192.168.10.0/24",
        "fd00:1234:5678:1::/64",
    ],
)
def test_c_a5_11_narrow_trusted_proxy_entries_allowed(narrow_entry: str) -> None:
    assert find_broad_trusted_proxy_entries([narrow_entry]) == []


# ---------------------------------------------------------------------------
# C-A5-12: Middleware ordering, strict MIME parsing, X-Request-ID sanitization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_12_invalid_host_and_cors_preflight_include_security_headers_and_request_id() -> None:
    app = create_app(_production_settings())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        invalid_host = await client.get("/api/v1/livez", headers={"Host": "evil.example"})
        assert invalid_host.status_code == 400
        assert invalid_host.headers["x-frame-options"] == "DENY"
        assert invalid_host.headers["x-content-type-options"] == "nosniff"
        assert "content-security-policy" in invalid_host.headers
        assert invalid_host.headers["x-request-id"]

        preflight = await client.options(
            "/api/v1/livez",
            headers={
                "Origin": "http://testserver",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "http://testserver"
        assert preflight.headers["x-frame-options"] == "DENY"
        assert preflight.headers["x-content-type-options"] == "nosniff"
        assert "content-security-policy" in preflight.headers
        assert preflight.headers["x-request-id"]


@pytest.mark.asyncio
async def test_c_a5_12_protocol_guard_rejects_media_type_parameter_spoofing() -> None:
    app = create_app(_production_settings())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        spoofed = await client.post(
            "/api/v1/auth/login",
            content=b"{}",
            headers={"Content-Type": "text/plain; x=application/json"},
        )
        assert spoofed.status_code == 415
        assert spoofed.json()["code"] == "unsupported_content_type"

        spoofed_multipart = await client.post(
            "/api/v1/auth/login",
            content=b"{}",
            headers={"Content-Type": "multipart/form-data; boundary=application/json"},
        )
        assert spoofed_multipart.status_code == 415


@pytest.mark.asyncio
async def test_c_a5_12_logging_context_sanitizes_and_bounds_request_id() -> None:
    app = FastAPI()
    app.state.settings = Settings(debug=True, secret_key=PRODUCTION_SECRET)
    app.add_middleware(LoggingContextMiddleware)

    @app.get("/ping")
    async def _ping() -> dict[str, bool]:
        return {"ok": True}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        valid_id = "req_123.abc-456"
        ok = await client.get("/ping", headers={"X-Request-ID": valid_id})
        assert ok.headers["x-request-id"] == valid_id

        oversized = await client.get("/ping", headers={"X-Request-ID": "a" * 129})
        assert oversized.headers["x-request-id"] != "a" * 129
        assert uuid.UUID(oversized.headers["x-request-id"]).version == 4

        injected = await client.get("/ping", headers={"X-Request-ID": "bad id <script>"})
        assert injected.headers["x-request-id"] != "bad id <script>"
        assert uuid.UUID(injected.headers["x-request-id"]).version == 4


# ---------------------------------------------------------------------------
# C-A5-14: CSV formula injection hardening
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=1+1", "'=1+1"),
        ("+cmd", "'+cmd"),
        ("-1+1", "'-1+1"),
        ("@SUM(A1:A2)", "'@SUM(A1:A2)"),
        ("\t=1+1", "'\t=1+1"),
        ("\r=1+1", "'\r'=1+1"),
        ("\n=1+1", "'\n'=1+1"),
        ("   =CMD|' /C calc'!A0", "'   =CMD|' /C calc'!A0"),
        ("  +1+1", "'  +1+1"),
        ("  -1+1", "'  -1+1"),
        ("  @SUM(1,2)", "'  @SUM(1,2)"),
        ("Safe line\n=HYPERLINK(\"http://evil\")", "Safe line\n'=HYPERLINK(\"http://evil\")"),
        ("Safe line\r\n  +1+1", "Safe line\r\n'  +1+1"),
        ("Safe line\r@SUM(A1)", "Safe line\r'@SUM(A1)"),
        ("\u00a0=1+1", "'\u00a0=1+1"),
        ("\u3000+cmd", "'\u3000+cmd"),
        ("\ufeff=1+1", "'\ufeff=1+1"),
        ("\u200b=1+1", "'\u200b=1+1"),
        ("\u200c+1", "'\u200c+1"),
        ("\u200d-1", "'\u200d-1"),
        ("\u2060@SUM(A1)", "'\u2060@SUM(A1)"),
        ("\ufeff\u00a0\u200b=1+1", "'\ufeff\u00a0\u200b=1+1"),
        ("\x0b=1+1", "'\x0b'=1+1"),
        ("\x0c=1+1", "'\x0c'=1+1"),
        ("\x0bSafe", "'\x0bSafe"),
        ("\x0cSafe", "'\x0cSafe"),
        ("\x00=1+1", "'\x00=1+1"),
        ("Safe\x0b=1+1", "Safe\x0b'=1+1"),
        ("Safe\x0c+1+1", "Safe\x0c'+1+1"),
        ("Safe\x85-1+1", "Safe\x85'-1+1"),
        ("Safe\u2028=CMD()", "Safe\u2028'=CMD()"),
        ("Safe\u2029\u00a0\ufeff@SUM(A1)", "Safe\u2029'\u00a0\ufeff@SUM(A1)"),
        ("\x7f=1+1", "'\x7f=1+1"),
        ("\x90+cmd", "'\x90+cmd"),
        ("\u00ad=1+1", "'\u00ad=1+1"),
        ("\u200e=CMD()", "'\u200e=CMD()"),
        ("\u200f+1+1", "'\u200f+1+1"),
        ("\u202e-1+1", "'\u202e-1+1"),
        ("\u2061@SUM(A1)", "'\u2061@SUM(A1)"),
        ("Safe\n\u200e=1+1", "Safe\n'\u200e=1+1"),
        ("Safe\r\n\x7f+cmd", "Safe\r\n'\x7f+cmd"),
        ("\u00adSafe", "\u00adSafe"),
        ("Normal text", "Normal text"),
        ("Line 1\nLine 2", "Line 1\nLine 2"),
        ("", ""),
    ],
)
def test_c_a5_14_sanitize_csv_cell_hardening(raw: str, expected: str) -> None:
    assert _sanitize_csv_cell(raw) == expected


def test_c_a5_14_generate_tabular_csv_applies_hardened_sanitization() -> None:
    csv_bytes = generate_tabular_csv(["Col"], [["   =1+1"], ["Safe\n=2+2"]])
    text = csv_bytes.decode("utf-8")
    assert "'   =1+1" in text
    assert "Safe\n'=2+2" in text


# ---------------------------------------------------------------------------
# C-A5-15: Settings secrets hidden from repr() and model_dump()
# ---------------------------------------------------------------------------


def test_c_a5_15_settings_secrets_excluded_from_repr_and_model_dump() -> None:
    secret_values = {
        "secret_key": "super-secret-signing-key-value-1234567890",
        "entra_client_secret": "super-secret-entra-client-secret-value",
        "entra_client_certificate_private_key": "SUPER-SECRET-PRIVATE-KEY-MATERIAL",
        "ad_emulator_api_key": "super-secret-ad-emulator-api-key",
        "database_url": "postgresql+asyncpg://user:super-secret-db-pass@db:5432/riskhub",
        "redis_url": "redis://:super-secret-redis-pass@redis:6379/0",
    }
    settings = Settings(_env_file=None, **secret_values)

    # Direct attribute access remains intact
    for field_name, expected in secret_values.items():
        assert getattr(settings, field_name) == expected

    rendered_repr = repr(settings)
    dumped = settings.model_dump()
    dumped_json = settings.model_dump_json()

    for field_name, secret in secret_values.items():
        assert secret not in rendered_repr
        assert field_name not in dumped
        assert secret not in dumped_json

    # RedisSettingsSection and EntraConfidentialCredential must also redact secrets
    redis_section = settings.redis
    assert redis_section.redis_url == secret_values["redis_url"]
    assert secret_values["redis_url"] not in repr(redis_section)
    assert "redis_url" not in redis_section.model_dump()
    assert secret_values["redis_url"] not in redis_section.model_dump_json()

    secret_cred = EntraConfidentialCredential(
        mode="secret",
        client_secret="super-secret-entra-client-secret-value",
    )
    assert secret_cred.client_secret == "super-secret-entra-client-secret-value"
    assert "super-secret-entra-client-secret-value" not in repr(secret_cred)

    cert_cred = EntraConfidentialCredential(
        mode="certificate",
        client_certificate_private_key="SUPER-SECRET-PRIVATE-KEY-MATERIAL",
        client_certificate_thumbprint="THUMBPRINT123",
    )
    assert cert_cred.client_certificate_private_key == "SUPER-SECRET-PRIVATE-KEY-MATERIAL"
    assert "SUPER-SECRET-PRIVATE-KEY-MATERIAL" not in repr(cert_cred)
    assert "THUMBPRINT123" in repr(cert_cred)


# ---------------------------------------------------------------------------
# C-A5-18: Client IP resolved once and cached on request.state.client_ip
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a5_18_client_ip_resolved_once_across_logging_and_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.client_ip import resolve_request_client_ip as real_resolve

    resolve_calls = 0

    def _counting_resolve(request: Request, trusted_proxies=None) -> str:
        nonlocal resolve_calls
        resolve_calls += 1
        return real_resolve(request, trusted_proxies)

    monkeypatch.setattr("app.middleware.logging_context.resolve_request_client_ip", _counting_resolve)
    monkeypatch.setattr(rate_limit_module, "resolve_request_client_ip", _counting_resolve)

    trusted = ["127.0.0.1", "10.0.1.5/32"]
    app = FastAPI()
    app.state.settings = Settings(debug=True, secret_key=PRODUCTION_SECRET, trusted_proxies=trusted)
    app.state.redis = None
    app.add_middleware(RateLimitMiddleware, enabled=True, trusted_proxies=trusted, limits={"default": (10, 60)})
    app.add_middleware(LoggingContextMiddleware, trusted_proxies=trusted)

    @app.get("/whoami")
    async def _whoami(request: Request) -> dict[str, str]:
        return {"client_ip": request.state.client_ip}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/whoami",
            headers={"X-Forwarded-For": "203.0.113.42"},
        )

    assert response.status_code == 200
    assert response.json() == {"client_ip": "203.0.113.42"}
    assert resolve_calls == 1


# ---------------------------------------------------------------------------
# C-A5-19: Accept-Language q-value negotiation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "en"),
        ("", "en"),
        ("en;q=0.5, cs;q=0.9", "cs"),
        ("en-US;q=0.5, cs-CZ;q=0.9", "cs"),
        ("en-US;q=0.9, cs", "cs"),
        ("cs;q=0, en;q=0.5", "en"),
        ("cs;q=0", "en"),
        ("cs;q=0.8, en;q=0.8", "cs"),
        ("en;q=0.8, cs;q=0.8", "en"),
        ("fr-FR;q=1.0, cs-CZ;q=0.6, en;q=0.4", "cs"),
        ("cs;q=invalid, en;q=0.5", "en"),
        ("cs;q=1.5, en;q=0.5", "en"),
        ("cs;q=NaN, en;q=0.5", "en"),
        ("cs;q=-0.1, en;q=0.5", "en"),
    ],
)
def test_c_a5_19_accept_language_q_values(header: str | None, expected: str) -> None:
    assert get_locale_from_header(header) == expected
