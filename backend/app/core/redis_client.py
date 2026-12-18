"""The API process's shared Redis client.

redis-py 8 caps a default pool at 100 connections and raises ``MaxConnectionsError``
as soon as every connection is busy, so a request burst would surface as a Redis
outage (fail-closed ``503`` from the rate limiter, lockout backend errors). A
blocking pool queues the burst instead and only fails, with a ``ConnectionError``
that callers already treat as a backend outage, once the bounded wait expires.
"""

from __future__ import annotations

from redis.asyncio import BlockingConnectionPool, Redis

from app.core.config import Settings


def create_redis_client(settings: Settings) -> Redis:
    """Build the client that owns a blocking pool sized by the Redis settings.

    Standard redis-py query parameters in the URL (``max_connections``, ``timeout``)
    still take precedence over the settings, as for any redis-py URL.
    """
    section = settings.redis
    if not section.redis_url:
        raise ValueError("REDIS_URL is required to create the Redis client")
    pool = BlockingConnectionPool.from_url(
        section.redis_url,
        max_connections=section.max_connections,
        timeout=section.pool_timeout_seconds,
        socket_connect_timeout=section.pool_timeout_seconds,
        socket_timeout=section.pool_timeout_seconds,
        health_check_interval=30,
        retry_on_timeout=False,
        decode_responses=True,
    )
    return Redis.from_pool(pool)
