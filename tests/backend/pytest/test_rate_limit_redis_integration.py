from __future__ import annotations

import asyncio
import os
import subprocess
import time
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import Settings
from app.middleware.rate_limit import RateLimitMiddleware
from app.services.account_lockout_service import AccountLockoutBackendError


def _docker_available() -> bool:
    try:
        result = subprocess.run(
            ["docker", "info"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        return False
    return result.returncode == 0


def _build_request(*, app, path: str, peer_ip: str = "198.51.100.20") -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": [],
        "client": (peer_ip, 23456),
        "server": ("testserver", 80),
        "app": app,
    }
    return Request(scope)


def _redis_container_url(container) -> str:
    # testcontainers-python API differs by version; prefer helper when present.
    if hasattr(container, "get_connection_url"):
        return container.get_connection_url()
    host = container.get_container_host_ip()
    port = container.get_exposed_port(6379)
    return f"redis://{host}:{port}/0"


@pytest.mark.asyncio
@pytest.mark.redis_integration
async def test_rate_limit_redis_lua_enforces_limit_with_real_redis_container():
    if not _docker_available():
        pytest.skip("Docker unavailable for redis integration test")

    testcontainers_redis = pytest.importorskip("testcontainers.redis")
    RedisContainer = testcontainers_redis.RedisContainer

    with RedisContainer("redis:7-alpine") as container:
        redis_url = _redis_container_url(container)
        redis = Redis.from_url(redis_url, decode_responses=True)
        await redis.ping()

        settings = Settings(
            debug=False,
            secret_key="test-secret-key-32-chars-minimum-value",
        )
        app = SimpleNamespace(state=SimpleNamespace(redis=redis, settings=settings))
        middleware = RateLimitMiddleware(
            app,
            enabled=True,
            limits={"/api/v1/auth/config": (1, 60), "default": (100, 60)},
        )

        async def call_next(_request):
            return JSONResponse({"ok": True})

        first = await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/config"), call_next)
        second = await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/config"), call_next)

        await redis.aclose()

    assert first.status_code == 200
    assert second.status_code == 429


@pytest.fixture
def real_redis_url() -> Iterator[str]:
    """A real Redis: TEST_REDIS_URL when set, otherwise a throwaway container."""
    configured = os.environ.get("TEST_REDIS_URL")
    if configured:
        yield configured
        return
    if not _docker_available():
        pytest.skip("TEST_REDIS_URL unset and Docker unavailable for redis integration test")
    testcontainers_redis = pytest.importorskip("testcontainers.redis")
    with testcontainers_redis.RedisContainer("redis:7-alpine") as container:
        yield _redis_container_url(container)


async def _bootstrap_production_redis(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> FastAPI:
    from app import main

    async def no_scheduler() -> None:
        return None

    monkeypatch.setattr(main, "start_scheduler_async", no_scheduler)
    app = FastAPI()
    app.state.settings = settings
    await main.bootstrap_runtime_services(app)
    return app


def _production_settings(redis_url: str, **overrides: object) -> Settings:
    return Settings(
        _env_file=None,
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        redis_url=redis_url,
        **overrides,
    )


async def _call_next(_request):
    return JSONResponse({"ok": True})


@pytest.mark.asyncio
@pytest.mark.redis_integration
async def test_app_redis_client_absorbs_bursts_beyond_the_redis_py_default_pool_cap(
    real_redis_url: str, monkeypatch: pytest.MonkeyPatch
):
    # redis-py 8 caps a default pool at 100 connections and raises MaxConnectionsError
    # at once when they are all busy; the app client must queue a larger burst instead.
    app = await _bootstrap_production_redis(monkeypatch, _production_settings(real_redis_url))
    redis = app.state.redis
    burst = 250
    try:
        results = await asyncio.gather(*(redis.ping() for _ in range(burst)), return_exceptions=True)
        assert [r for r in results if r is not True] == []

        middleware = RateLimitMiddleware(
            app,
            enabled=True,
            limits={"/api/v1/auth/config": (10 * burst, 60), "default": (10 * burst, 60)},
            redis_key_prefix=f"riskhub:rl-burst:{time.monotonic_ns()}",
        )
        responses = await asyncio.gather(
            *(
                middleware.dispatch(
                    _build_request(app=app, path="/api/v1/auth/config", peer_ip=f"198.51.100.{i % 200 + 1}"),
                    _call_next,
                )
                for i in range(burst)
            )
        )
        assert sorted({response.status_code for response in responses}) == [200]

        lockouts = await asyncio.gather(
            *(app.state.account_lockout.is_locked(f"burst-{i}@example.com") for i in range(burst)),
            return_exceptions=True,
        )
        assert [r for r in lockouts if not isinstance(r, tuple)] == []
    finally:
        await redis.aclose()


@pytest.mark.asyncio
@pytest.mark.redis_integration
async def test_exhausted_app_redis_pool_fails_closed_after_a_bounded_wait(
    real_redis_url: str, monkeypatch: pytest.MonkeyPatch
):
    settings = _production_settings(real_redis_url, redis_max_connections=1, redis_pool_timeout_seconds=0.2)
    app = await _bootstrap_production_redis(monkeypatch, settings)
    redis = app.state.redis
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/auth/config": (100, 60), "default": (100, 60)},
        redis_key_prefix=f"riskhub:rl-exhausted:{time.monotonic_ns()}",
    )
    held = await redis.connection_pool.get_connection()
    try:
        started = time.monotonic()
        response = await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/config"), _call_next)
        waited = time.monotonic() - started
        assert response.status_code == 503
        assert 0.15 <= waited < 2.0
        with pytest.raises(AccountLockoutBackendError):
            await app.state.account_lockout.is_locked("exhausted@example.com")
    finally:
        await redis.connection_pool.release(held)

    try:
        recovered = await middleware.dispatch(_build_request(app=app, path="/api/v1/auth/config"), _call_next)
        assert recovered.status_code == 200
    finally:
        await redis.aclose()
