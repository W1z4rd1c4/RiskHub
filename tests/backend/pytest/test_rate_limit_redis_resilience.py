from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import Settings
from app.core.security import create_access_token
from app.middleware.rate_limit import RateLimitMiddleware


class _FailingRedis:
    async def eval(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("redis unavailable")


class _RecordingRedis:
    def __init__(self) -> None:
        self.keys: list[str] = []

    async def eval(self, _script, key_count, *args):  # noqa: ANN001, ANN002
        self.keys.extend(args[:key_count])
        return 1, 0, 0


def _build_request(
    *,
    app,
    path: str,
    peer_ip: str = "198.51.100.10",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": headers or [],
        "client": (peer_ip, 12345),
        "server": ("testserver", 80),
        "app": app,
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_dq_family_shares_one_bucket_per_authenticated_principal_and_ip():
    settings = Settings(
        debug=True, secret_key="test-secret-key-32-chars-minimum-value"
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/ict-register/dq": (1, 60), "default": (100, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    def bearer(user_id: int) -> list[tuple[bytes, bytes]]:
        token = create_access_token({"sub": str(user_id)}, settings=settings)
        return [(b"authorization", f"Bearer {token}".encode("ascii"))]

    first = await middleware.dispatch(
        _build_request(
            app=app, path="/api/v1/ict-register/dq", headers=bearer(1)
        ),
        call_next,
    )
    same_principal_detail = await middleware.dispatch(
        _build_request(
            app=app,
            path="/api/v1/ict-register/dq/DQ-01/violations",
            headers=bearer(1),
        ),
        call_next,
    )
    other_principal = await middleware.dispatch(
        _build_request(
            app=app,
            path="/api/v1/ict-register/dq/DQ-01/violations",
            headers=bearer(2),
        ),
        call_next,
    )

    assert first.status_code == 200
    assert same_principal_detail.status_code == 429
    assert other_principal.status_code == 200


@pytest.mark.asyncio
async def test_distinct_route_families_share_the_per_client_aggregate_limit():
    settings = Settings(
        debug=True, secret_key="test-secret-key-32-chars-minimum-value"
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={
            "/api/v1/alpha": (10, 60),
            "/api/v1/beta": (10, 60),
            "default": (2, 60),
        },
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    first = await middleware.dispatch(_build_request(app=app, path="/api/v1/alpha/one"), call_next)
    second = await middleware.dispatch(_build_request(app=app, path="/api/v1/beta/two"), call_next)
    blocked = await middleware.dispatch(_build_request(app=app, path="/api/v1/alpha/three"), call_next)

    assert first.status_code == 200
    assert second.status_code == 200
    assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_rotating_unmatched_paths_cannot_bypass_the_default_limit():
    settings = Settings(
        debug=True, secret_key="test-secret-key-32-chars-minimum-value"
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"default": (2, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    responses = [
        await middleware.dispatch(
            _build_request(app=app, path=f"/api/v1/nonexistent/{suffix}"),
            call_next,
        )
        for suffix in ("one", "two", "three")
    ]

    assert [response.status_code for response in responses] == [200, 200, 429]
    assert set(middleware.state) == {"198.51.100.10:aggregate"}


@pytest.mark.asyncio
async def test_unmatched_paths_use_bounded_digested_redis_keys():
    settings = Settings(
        debug=False, secret_key="test-secret-key-32-chars-minimum-value"
    )
    redis = _RecordingRedis()
    app = SimpleNamespace(state=SimpleNamespace(redis=redis, settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True)

    async def call_next(_request):
        return JSONResponse({"ok": True})

    paths = [
        "/api/v1/nonexistent/attacker-controlled-one",
        "/api/v1/nonexistent/attacker-controlled-two",
    ]
    responses = [
        await middleware.dispatch(_build_request(app=app, path=path), call_next)
        for path in paths
    ]

    assert [response.status_code for response in responses] == [200, 200]
    assert len(set(redis.keys)) == 1
    assert all(path not in key for path in paths for key in redis.keys)
    assert all(len(key.rsplit(":", maxsplit=1)[-1]) == 64 for key in redis.keys)


@pytest.mark.asyncio
async def test_report_family_shares_one_bucket_per_authenticated_principal_and_ip():
    settings = Settings(
        debug=True, secret_key="test-secret-key-32-chars-minimum-value"
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/reports": (1, 60), "default": (100, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    def bearer(user_id: int) -> list[tuple[bytes, bytes]]:
        token = create_access_token({"sub": str(user_id)}, settings=settings)
        return [(b"authorization", f"Bearer {token}".encode("ascii"))]

    first = await middleware.dispatch(
        _build_request(app=app, path="/api/v1/reports/risks/export", headers=bearer(1)),
        call_next,
    )
    same_principal_other_export = await middleware.dispatch(
        _build_request(app=app, path="/api/v1/reports/vendors/export", headers=bearer(1)),
        call_next,
    )
    other_principal = await middleware.dispatch(
        _build_request(app=app, path="/api/v1/reports/vendors/export", headers=bearer(2)),
        call_next,
    )

    assert first.status_code == 200
    assert same_principal_other_export.status_code == 429
    assert other_principal.status_code == 200


@pytest.mark.asyncio
async def test_rate_limit_returns_503_on_sensitive_path_when_redis_fails():
    settings = Settings(
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        rate_limit_fail_closed_on_backend_error=True,
        rate_limit_fail_closed_prefixes=["/api/v1/auth", "/api/v1/admin", "/api/v1/approvals"],
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_FailingRedis(), settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True)

    request = _build_request(app=app, path="/api/v1/auth/login")

    async def call_next(_request):
        return JSONResponse({"ok": True})

    response = await middleware.dispatch(request, call_next)
    assert response.status_code == 503
    assert response.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_rate_limit_falls_back_to_memory_when_fail_closed_rollback_is_disabled():
    settings = Settings(
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        rate_limit_fail_closed_on_backend_error=False,
        rate_limit_fail_closed_prefixes=["/api/v1/auth", "/api/v1/admin", "/api/v1/approvals"],
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_FailingRedis(), settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/health": (1, 60), "default": (1, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    first = await middleware.dispatch(_build_request(app=app, path="/api/v1/health"), call_next)
    second = await middleware.dispatch(_build_request(app=app, path="/api/v1/health"), call_next)

    assert first.status_code == 200
    assert second.status_code == 429


@pytest.mark.asyncio
async def test_rate_limit_returns_503_for_any_path_when_fail_closed_is_enabled():
    settings = Settings(
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        rate_limit_fail_closed_on_backend_error=True,
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_FailingRedis(), settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True)

    request = _build_request(app=app, path="/api/v1/health")

    async def call_next(_request):
        return JSONResponse({"ok": True})

    response = await middleware.dispatch(request, call_next)
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_rate_limit_skips_options_preflight_requests():
    settings = Settings(
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        rate_limit_fail_closed_on_backend_error=True,
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_FailingRedis(), settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True, limits={"default": (1, 60)})

    async def call_next(_request):
        return JSONResponse({"ok": True})

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "OPTIONS",
        "scheme": "http",
        "path": "/api/v1/health",
        "raw_path": b"/api/v1/health",
        "query_string": b"",
        "headers": [],
        "client": ("198.51.100.10", 12345),
        "server": ("testserver", 80),
        "app": app,
    }
    request = Request(scope)

    response = await middleware.dispatch(request, call_next)
    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "expected_status"),
    [
        ("GET", "/api/v1/livez", 200),
        ("HEAD", "/api/v1/livez", 200),
        ("GET", "/api/v1/readyz", 200),
        ("HEAD", "/api/v1/readyz", 200),
        ("POST", "/api/v1/livez", 503),
        ("GET", "/api/v1/health", 503),
    ],
)
async def test_rate_limit_exempts_liveness_and_readiness_probes_during_redis_outage(
    method: str,
    path: str,
    expected_status: int,
) -> None:
    settings = Settings(
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        rate_limit_fail_closed_on_backend_error=True,
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_FailingRedis(), settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True)

    async def call_next(_request):
        return JSONResponse({"ok": True})

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "app": app,
    }
    response = await middleware.dispatch(Request(scope), call_next)
    assert response.status_code == expected_status


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "peer_ip", "headers", "expected_status"),
    [
        ("/api/v1/livez", "::1", [], 200),
        ("/api/v1/readyz", "::1", [], 200),
        ("/api/v1/readyz", "::ffff:127.0.0.1", [], 200),
        ("/api/v1/readyz", "127.0.0.1", [(b"x-forwarded-for", b"198.51.100.10")], 503),
        ("/api/v1/livez", "127.0.0.1", [(b"x-forwarded-for", b"198.51.100.10")], 503),
        ("/api/v1/readyz", "127.0.0.1", [(b"forwarded", b"for=198.51.100.10")], 503),
        ("/api/v1/livez", "127.0.0.1", [(b"Forwarded", b"for=198.51.100.10")], 503),
        ("/api/v1/readyz", "127.0.0.1", [(b"x-real-ip", b"198.51.100.10")], 503),
        ("/api/v1/livez", "127.0.0.1", [(b"X-Real-IP", b"198.51.100.10")], 503),
        ("/api/v1/readyz", "198.51.100.10", [], 503),
        ("/api/v1/livez", "198.51.100.10", [], 503),
    ],
)
async def test_rate_limit_probe_exemption_is_restricted_to_direct_loopback_peers(
    path: str,
    peer_ip: str,
    headers: list[tuple[bytes, bytes]],
    expected_status: int,
) -> None:
    settings = Settings(
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        rate_limit_fail_closed_on_backend_error=True,
    )
    app = SimpleNamespace(state=SimpleNamespace(redis=_FailingRedis(), settings=settings))
    middleware = RateLimitMiddleware(app, enabled=True, trusted_proxies=["127.0.0.1"])

    async def call_next(_request):
        return JSONResponse({"ok": True})

    response = await middleware.dispatch(
        _build_request(app=app, path=path, peer_ip=peer_ip, headers=headers),
        call_next,
    )
    assert response.status_code == expected_status


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("peer_ip", "headers"),
    [
        ("127.0.0.1", [(b"x-forwarded-for", b"198.51.100.44")]),
        ("127.0.0.1", [(b"forwarded", b"for=198.51.100.44")]),
        ("127.0.0.1", [(b"x-real-ip", b"198.51.100.44")]),
        ("198.51.100.44", []),
    ],
)
async def test_proxied_or_external_readyz_requests_are_rate_limited(
    peer_ip: str,
    headers: list[tuple[bytes, bytes]],
) -> None:
    settings = Settings(debug=True, secret_key="test-secret-key-32-chars-minimum-value")
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        trusted_proxies=["127.0.0.1"],
        limits={"default": (1, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    first = await middleware.dispatch(
        _build_request(app=app, path="/api/v1/readyz", peer_ip=peer_ip, headers=headers),
        call_next,
    )
    second = await middleware.dispatch(
        _build_request(app=app, path="/api/v1/readyz", peer_ip=peer_ip, headers=headers),
        call_next,
    )
    assert first.status_code == 200
    assert second.status_code == 429


class _FakeEvalShaRateLimitRedis:
    """In-memory stand-in mirroring Redis EVALSHA + SCRIPT LOAD + atomic multi-bucket Lua."""

    def __init__(self) -> None:
        self.loaded: dict[str, str] = {}
        self.calls: list[tuple[list[str], list[object]]] = []
        self.zsets: dict[str, list[tuple[int, str]]] = {}

    async def script_load(self, script: str) -> str:
        import hashlib

        sha = hashlib.sha1(script.encode("utf-8"), usedforsecurity=False).hexdigest()
        self.loaded[sha] = script
        return sha

    async def evalsha(self, sha: str, key_count: int, *keys_and_args: object) -> tuple[int, ...]:
        from redis.exceptions import NoScriptError

        if sha not in self.loaded:
            raise NoScriptError("NOSCRIPT No matching script.")

        keys = [str(item) for item in keys_and_args[:key_count]]
        args = list(keys_and_args[key_count:])
        self.calls.append((list(keys), list(args)))
        now_ms = int(args[0])
        member = str(args[1])

        if len(keys) == 1:
            window_ms = int(args[2])
            limit = int(args[3])
            entries = [item for item in self.zsets.get(keys[0], []) if item[0] > now_ms - window_ms]
            self.zsets[keys[0]] = entries
            if len(entries) >= limit:
                retry = max(0, -((-(entries[0][0] + window_ms - now_ms)) // 1000)) if entries else 0
                return (0, retry)
            entries.append((now_ms, member))
            return (1, 0)

        for index, key in enumerate(keys, start=1):
            base = 2 + (index - 1) * 3
            window_ms = int(args[base])
            limit = int(args[base + 1])
            entries = [item for item in self.zsets.get(key, []) if item[0] > now_ms - window_ms]
            self.zsets[key] = entries
            if len(entries) >= limit:
                retry = max(0, -((-(entries[0][0] + window_ms - now_ms)) // 1000)) if entries else 0
                return (0, retry, index)

        for key in keys:
            self.zsets.setdefault(key, []).append((now_ms, member))
        return (1, 0, 0)


@pytest.mark.asyncio
async def test_dual_bucket_rate_limit_uses_one_evalsha_rtt_and_preserves_aggregate_on_endpoint_429() -> None:
    settings = Settings(debug=False, secret_key="test-secret-key-32-chars-minimum-value")
    redis = _FakeEvalShaRateLimitRedis()
    app = SimpleNamespace(state=SimpleNamespace(redis=redis, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/auth/login": (1, 60), "default": (2, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    first_login = await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)
    second_login = await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)
    other_route = await middleware.dispatch(_build_request(app=app, path="/api/v1/unmatched"), call_next)
    aggregate_hit = await middleware.dispatch(_build_request(app=app, path="/api/v1/unmatched"), call_next)

    assert first_login.status_code == 200
    assert second_login.status_code == 429
    # If second_login had burned aggregate quota, other_route would have failed with 429 instead of 200.
    assert other_route.status_code == 200
    assert aggregate_hit.status_code == 429
    # 4 requests total -> exactly 4 successful EVALSHA executions, with each script loaded once.
    assert len(redis.calls) == 4
    assert len(redis.calls[0][0]) == 2
    assert len(redis.calls[1][0]) == 2
    assert len(redis.calls[2][0]) == 1
    assert len(redis.loaded) == 2


@pytest.mark.asyncio
async def test_in_memory_dual_bucket_rate_limit_preserves_aggregate_on_endpoint_429() -> None:
    settings = Settings(debug=True, secret_key="test-secret-key-32-chars-minimum-value")
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/auth/login": (1, 60), "default": (2, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    assert (await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)).status_code == 200
    assert (await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)).status_code == 429
    assert (await middleware.dispatch(_build_request(app=app, path="/api/v1/unmatched"), call_next)).status_code == 200
    assert (await middleware.dispatch(_build_request(app=app, path="/api/v1/unmatched"), call_next)).status_code == 429


@pytest.mark.asyncio
async def test_redis_rate_limit_script_cache_is_keyed_per_redis_client() -> None:
    settings = Settings(debug=False, secret_key="test-secret-key-32-chars-minimum-value")
    redis_a = _FakeEvalShaRateLimitRedis()
    redis_b = _FakeEvalShaRateLimitRedis()
    app = SimpleNamespace(state=SimpleNamespace(redis=redis_a, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/auth/login": (5, 60), "default": (20, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)
    await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)
    app.state.redis = redis_b
    await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/login"), call_next)

    assert len(redis_a.loaded) == 1
    assert len(redis_a.calls) == 2
    assert len(redis_b.loaded) == 1
    assert len(redis_b.calls) == 1


@pytest.mark.asyncio
async def test_redis_rate_limit_backend_does_not_hold_strong_ref_cycle_to_client() -> None:
    import gc
    import weakref

    from app.middleware.rate_limit.backend import RedisRateLimitBackend

    backend = RedisRateLimitBackend()
    redis_client = _FakeEvalShaRateLimitRedis()
    client_ref = weakref.ref(redis_client)

    allowed_single, _ = await backend.check(
        redis=redis_client,
        redis_key_prefix="riskhub:rl",
        client_ip="198.51.100.1",
        path="default",
        max_requests=5,
        window_seconds=60,
    )
    allowed_multi, _, _ = await backend.check_rate_limits_multi(
        redis=redis_client,
        redis_key_prefix="riskhub:rl",
        checks=(
            ("198.51.100.1", "aggregate", 5, 60),
            ("198.51.100.1", "/api/v1/auth/login", 5, 60),
        ),
    )
    assert allowed_single is True
    assert allowed_multi is True
    assert len(backend._single_script_shas) == 1
    assert len(backend._multi_script_shas) == 1

    # With cyclic GC disabled, refcount must reach 0 immediately if no strong-ref cycle exists.
    was_gc_enabled = gc.isenabled()
    gc.disable()
    try:
        del redis_client
        assert client_ref() is None
        assert len(backend._single_script_shas) == 0
        assert len(backend._multi_script_shas) == 0
    finally:
        if was_gc_enabled:
            gc.enable()
