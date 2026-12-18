from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping

from jwt import InvalidTokenError
from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.client_ip import DEFAULT_TRUSTED_PROXIES, ClientIPResolver, resolve_request_client_ip
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import decode_access_token
from app.middleware.rate_limit.backend import InMemoryRateLimitBackend, RateLimitState, RedisRateLimitBackend
from app.middleware.rate_limit.policy import (
    AGGREGATE_RATE_LIMIT_BUCKET,
    PRINCIPAL_IP_RATE_LIMIT_PREFIXES,
    RateLimitRule,
    get_bucket_for_path,
    get_default_limit,
    get_limit_for_path,
    resolve_rate_limit_rules,
)
from app.middleware.rate_limit.responses import (
    build_rate_limit_backend_unavailable_response,
    build_rate_limit_response,
)

logger = get_logger("middleware.security")

try:
    from prometheus_client import Counter
except ModuleNotFoundError:  # pragma: no cover - metrics dependency is optional in tests
    Counter = None


class _NoopCounter:
    def inc(self, _amount: int = 1) -> None:
        return None


RATE_LIMIT_BACKEND_UNAVAILABLE_TOTAL = (
    Counter(
        "riskhub_rate_limit_backend_unavailable_total",
        "Number of requests rejected or degraded because the rate-limit backend was unavailable.",
    )
    if Counter is not None
    else _NoopCounter()
)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Thin middleware wrapper around the rate-limit policy/backends."""

    TRUSTED_PROXIES = set(DEFAULT_TRUSTED_PROXIES)

    def __init__(
        self,
        app,
        limits: Mapping[str, tuple[int, int]] | None = None,
        enabled: bool = True,
        trusted_proxies: list[str] | set[str] | tuple[str, ...] | None = None,
        redis_key_prefix: str = "riskhub:rl",
    ):
        super().__init__(app)
        self.enabled = enabled
        self.redis_key_prefix = redis_key_prefix
        self.trusted_proxies = list(trusted_proxies) if trusted_proxies is not None else list(self.TRUSTED_PROXIES)
        self._client_ip_resolver = ClientIPResolver(self.trusted_proxies)
        self._trusted_proxies_key = frozenset(self._client_ip_resolver.trusted_proxies)
        self._default_settings = get_settings()
        self._explicit_limits = dict(limits) if limits is not None else None
        self._memory_backend = InMemoryRateLimitBackend()
        self._redis_backend = RedisRateLimitBackend()
        configured_settings = getattr(getattr(app, "state", None), "settings", self._default_settings)
        self._configured_settings = configured_settings
        self.limits: dict[str, RateLimitRule] = resolve_rate_limit_rules(
            configured_settings,
            explicit_limits=self._explicit_limits,
        )
        self._cached_request_settings_id: int | None = id(configured_settings)
        self._cached_request_limits: dict[str, RateLimitRule] = self.limits

    @property
    def state(self) -> dict[str, RateLimitState]:
        return self._memory_backend.state

    def _is_trusted_proxy(self, ip_str: str) -> bool:
        return self._client_ip_resolver.is_trusted_proxy(ip_str)

    def _get_client_ip(self, request: Request) -> str:
        cached_ip = getattr(request.state, "client_ip", None)
        if isinstance(cached_ip, str) and cached_ip:
            cached_key = getattr(request.state, "_client_ip_trusted_proxies", None)
            if cached_key is None or cached_key == self._trusted_proxies_key:
                return cached_ip

        client_ip = resolve_request_client_ip(request, self._client_ip_resolver.trusted_proxies)
        request.state.client_ip = client_ip
        request.state._client_ip_trusted_proxies = self._trusted_proxies_key
        return client_ip

    def _resolve_limits_for_request(self, request: Request) -> dict[str, RateLimitRule]:
        request_settings = getattr(request.app.state, "settings", self._default_settings)
        settings_id = id(request_settings)
        if settings_id == self._cached_request_settings_id:
            return self._cached_request_limits
        resolved = resolve_rate_limit_rules(
            request_settings,
            explicit_limits=self._explicit_limits,
        )
        self._cached_request_settings_id = settings_id
        self._cached_request_limits = resolved
        return resolved

    def _get_limit_for_path(self, path: str) -> RateLimitRule:
        return get_limit_for_path(self.limits, path)

    def _get_rate_limit_identity(self, request: Request, client_ip: str) -> str:
        """Bind a sensitive authenticated reader to its IP without retaining the raw user id."""
        settings = getattr(request.app.state, "settings", self._default_settings)
        principal: str | None = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            try:
                payload = decode_access_token(auth_header[7:], settings=settings)
                subject = payload.get("sub")
                if subject is not None:
                    principal = str(subject)
            except InvalidTokenError:
                principal = None
        elif settings.mock_auth_enabled:
            mock_user_id = request.headers.get("X-Mock-User-Id")
            if mock_user_id and mock_user_id.isdigit():
                principal = mock_user_id

        if principal is None:
            return client_ip
        digest = hashlib.sha256(principal.encode("utf-8")).hexdigest()[:24]
        return f"{client_ip}:principal:{digest}"

    def _is_fail_closed_path(self, *, request: Request, path: str) -> bool:
        settings = getattr(request.app.state, "settings", self._default_settings)
        prefixes = settings.redis.rate_limit_fail_closed_prefixes
        for prefix in prefixes:
            if isinstance(prefix, str) and prefix and path.startswith(prefix):
                return True
        return False

    def _should_fail_closed_on_backend_error(self, *, request: Request, path: str) -> bool:
        settings = getattr(request.app.state, "settings", self._default_settings)
        if getattr(settings, "debug", False):
            return False
        if settings.redis.rate_limit_fail_closed_on_backend_error:
            return True
        return self._is_fail_closed_path(request=request, path=path)

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        if not self.enabled:
            return await call_next(request)
        if request.method == "OPTIONS":
            return await call_next(request)

        now = time.time()
        client_ip = self._get_client_ip(request)
        path = request.url.path
        active_limits = self._resolve_limits_for_request(request)
        is_principal_ip_family = any(path.startswith(prefix) for prefix in PRINCIPAL_IP_RATE_LIMIT_PREFIXES)
        rate_limit_identity = (
            self._get_rate_limit_identity(request, client_ip)
            if is_principal_ip_family
            else client_ip
        )
        bucket = get_bucket_for_path(active_limits, path)
        max_requests, window = get_limit_for_path(active_limits, path)
        aggregate_max_requests, aggregate_window = get_default_limit(active_limits)
        checks = (
            (
                client_ip,
                AGGREGATE_RATE_LIMIT_BUCKET,
                aggregate_max_requests,
                aggregate_window,
            ),
            (rate_limit_identity, bucket, max_requests, window),
        )

        redis = getattr(request.app.state, "redis", None)
        checked_with_redis = False
        if redis is not None:
            try:
                for identity, check_bucket, check_max_requests, check_window in checks:
                    allowed, retry_after = await self._redis_backend.check(
                        redis=redis,
                        redis_key_prefix=self.redis_key_prefix,
                        client_ip=identity,
                        path=check_bucket,
                        max_requests=check_max_requests,
                        window_seconds=check_window,
                    )
                    if not allowed:
                        logger.warning(
                            "rate_limit_exceeded",
                            client_ip=client_ip,
                            path=path,
                            limit=check_max_requests,
                            window=check_window,
                        )
                        return build_rate_limit_response(retry_after=retry_after)
                checked_with_redis = True
            except (RedisError, TimeoutError, OSError, RuntimeError) as exc:
                logger.warning("rate_limit_redis_error", client_ip=client_ip, path=path, error=str(exc))
                RATE_LIMIT_BACKEND_UNAVAILABLE_TOTAL.inc()
                if self._should_fail_closed_on_backend_error(request=request, path=path):
                    return build_rate_limit_backend_unavailable_response()

        if checked_with_redis:
            return await call_next(request)

        for identity, check_bucket, check_max_requests, check_window in checks:
            allowed, retry_after = self._memory_backend.check(
                client_ip=identity,
                path=check_bucket,
                max_requests=check_max_requests,
                window=check_window,
                now=now,
            )
            if not allowed:
                logger.warning(
                    "rate_limit_exceeded",
                    client_ip=client_ip,
                    path=path,
                    limit=check_max_requests,
                    window=check_window,
                )
                return build_rate_limit_response(retry_after=retry_after)
        return await call_next(request)
