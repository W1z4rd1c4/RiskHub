"""Pool configuration of the API's shared Redis client (no Redis server needed)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from redis.asyncio import BlockingConnectionPool
from redis.backoff import NoBackoff

from app.core.config import Settings
from app.core.redis_client import create_redis_client


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"secret_key": "test-secret-key-32-chars-minimum-value"}
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.mark.asyncio
async def test_client_uses_a_bounded_blocking_pool_from_the_settings() -> None:
    client = create_redis_client(
        _settings(redis_url="redis://127.0.0.1:6379/0", redis_max_connections=7, redis_pool_timeout_seconds=0.5)
    )
    try:
        pool = client.connection_pool
        assert isinstance(pool, BlockingConnectionPool)
        assert pool.max_connections == 7
        assert pool.timeout == 0.5
        assert pool.connection_kwargs["decode_responses"] is True
        assert pool.connection_kwargs["socket_connect_timeout"] == 0.5
        assert pool.connection_kwargs["socket_timeout"] == 0.5
        assert pool.connection_kwargs["health_check_interval"] == 30
        assert pool.connection_kwargs["retry_on_timeout"] is False
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_default_pool_keeps_the_redis_py_size_and_waits_briefly() -> None:
    client = create_redis_client(_settings(redis_url="redis://127.0.0.1:6379/0"))
    try:
        pool = client.connection_pool
        assert isinstance(pool, BlockingConnectionPool)
        assert (pool.max_connections, pool.timeout) == (100, 2.0)
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_redis_url_query_parameters_override_the_pool_settings() -> None:
    client = create_redis_client(
        _settings(redis_url="redis://127.0.0.1:6379/0?max_connections=300&timeout=4", redis_max_connections=7)
    )
    try:
        assert (client.connection_pool.max_connections, client.connection_pool.timeout) == (300, 4.0)
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_url_built_connections_make_no_client_side_retries() -> None:
    # Unlike ``Redis(host=...)``, a URL-built pool does not get redis-py 8's ten
    # jittered retries; docs/deployment/reference.md states this policy.
    client = create_redis_client(_settings(redis_url="redis://127.0.0.1:6379/0"))
    try:
        retry = client.connection_pool.make_connection().retry
        assert retry.get_retries() == 0
        assert isinstance(retry._backoff, NoBackoff)
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "query",
    ["retry_on_error=ConnectionError,TimeoutError", "retry_on_timeout=true"],
)
@pytest.mark.asyncio
async def test_url_retry_options_allow_one_immediate_retry(query: str) -> None:
    client = create_redis_client(_settings(redis_url=f"redis://127.0.0.1:6379/0?{query}"))
    try:
        retry = client.connection_pool.make_connection().retry
        assert retry.get_retries() == 1
        assert isinstance(retry._backoff, NoBackoff)
    finally:
        await client.aclose()


def test_pool_settings_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_MAX_CONNECTIONS", "250")
    monkeypatch.setenv("REDIS_POOL_TIMEOUT_SECONDS", "1.5")

    section = _settings().redis

    assert (section.max_connections, section.pool_timeout_seconds) == (250, 1.5)


@pytest.mark.parametrize(
    "override",
    [
        {"redis_max_connections": 0},
        {"redis_pool_timeout_seconds": 0},
        {"redis_pool_timeout_seconds": 31},
    ],
)
def test_unbounded_or_empty_pool_settings_are_rejected(override: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _settings(**override)


def test_client_requires_a_redis_url() -> None:
    with pytest.raises(ValueError, match="REDIS_URL is required"):
        create_redis_client(_settings(redis_url=None))
