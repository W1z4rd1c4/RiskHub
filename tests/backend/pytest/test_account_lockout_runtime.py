from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.core.config import Settings
from app.main import bootstrap_runtime_services
from app.services.account_lockout_service import AccountLockoutService, InMemoryAccountLockoutBackend


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "debug": True,
        "secret_key": "test-secret-key-32-chars-minimum-value",
        "app_name": "RiskHub",
        "app_version": "1.0.0-test",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _app_with_settings(settings: Settings) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.redis = None
    return app


@pytest.mark.asyncio
async def test_debug_false_requires_redis_lockout_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_start_scheduler_async() -> None:
        raise AssertionError("scheduler must not start when production Redis is missing")

    monkeypatch.setattr("app.main.start_scheduler_async", fake_start_scheduler_async)
    app = _app_with_settings(_settings(debug=False, redis_url=None))

    with pytest.raises(RuntimeError, match="REDIS_URL is required"):
        await bootstrap_runtime_services(app)


@pytest.mark.asyncio
async def test_in_memory_lockout_rejected_for_multi_worker_production_like_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_start_scheduler_async() -> None:
        raise AssertionError("scheduler must not start when runtime is rejected")

    monkeypatch.setattr("app.main.start_scheduler_async", fake_start_scheduler_async)
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    app = _app_with_settings(_settings(debug=True, redis_url=None))

    with pytest.raises(RuntimeError, match="in-memory account lockout.*multi-worker"):
        await bootstrap_runtime_services(app)


@pytest.mark.asyncio
async def test_debug_demo_single_worker_can_use_in_memory_lockout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_start_scheduler_async() -> None:
        return None

    monkeypatch.delenv("API_WORKERS", raising=False)
    monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.setattr("app.main.start_scheduler_async", fake_start_scheduler_async)
    app = _app_with_settings(_settings(debug=True, redis_url=None))

    await bootstrap_runtime_services(app)

    assert app.state.redis is None
    assert isinstance(app.state.account_lockout, AccountLockoutService)
    assert isinstance(app.state.account_lockout.backend, InMemoryAccountLockoutBackend)
    assert app.state.sso_challenge_store is not None


@pytest.mark.asyncio
async def test_native_debug_startup_requires_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    start = AsyncMock()
    monkeypatch.setattr("app.main.start_scheduler_async", start)
    app = _app_with_settings(_settings(debug=True, auth_mode="password", directory_provider="none", redis_url=None))
    with pytest.raises(RuntimeError, match="REDIS_URL is required"):
        await bootstrap_runtime_services(app)
    start.assert_not_awaited()


@pytest.mark.asyncio
async def test_redis_lockout_records_failed_attempt_in_one_registered_script_rtt() -> None:
    from app.services.account_lockout_service import RedisAccountLockoutBackend

    class _FakeRegisteredScriptRedis:
        def __init__(self) -> None:
            self.registered_sources: list[str] = []
            self.script_calls: list[tuple[list[str], list[object]]] = []
            self.ttl_calls = 0
            self.deleted: list[tuple[str, ...]] = []
            self._counts: dict[str, int] = {}
            self._locks: dict[str, int] = {}

        def register_script(self, script: str):
            self.registered_sources.append(script)

            async def _run(*, keys: list[str], args: list[object]) -> tuple[int, int]:
                self.script_calls.append((list(keys), list(args)))
                fail_key, lock_key = keys
                _window, max_failed, lockout = int(args[0]), int(args[1]), int(args[2])
                if lock_key in self._locks and self._locks[lock_key] > 0:
                    return 1, self._locks[lock_key]
                count = self._counts.get(fail_key, 0) + 1
                self._counts[fail_key] = count
                if count >= max_failed:
                    self._locks[lock_key] = lockout
                    return 1, lockout
                return 0, max_failed - count

            return _run

        async def ttl(self, key: str) -> int:
            self.ttl_calls += 1
            return self._locks.get(key, -2)

        async def delete(self, *keys: str) -> int:
            self.deleted.append(keys)
            for key in keys:
                self._counts.pop(key, None)
                self._locks.pop(key, None)
            return len(keys)

    redis = _FakeRegisteredScriptRedis()
    backend = RedisAccountLockoutBackend(
        redis,
        max_failed_attempts=3,
        lockout_duration_seconds=900,
        attempt_window_seconds=600,
    )
    assert len(redis.registered_sources) == 1
    assert "redis.call('TTL', lock_key)" in redis.registered_sources[0]

    assert await backend.record_failed_attempt("user@example.com") == (False, 2)
    assert await backend.record_failed_attempt("user@example.com") == (False, 1)
    assert await backend.record_failed_attempt("user@example.com") == (True, 900)
    # Subsequent failed attempt while already locked still hits the single registered script (0 separate ttl RTTs).
    assert await backend.record_failed_attempt("user@example.com") == (True, 900)
    assert redis.ttl_calls == 0
    assert len(redis.script_calls) == 4

    assert await backend.is_locked("user@example.com") == (True, 900)
    assert redis.ttl_calls == 1

    await backend.record_successful_login("user@example.com")
    assert await backend.is_locked("user@example.com") == (False, 0)
