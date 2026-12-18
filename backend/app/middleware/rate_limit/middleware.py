from __future__ import annotations

import hashlib
import ipaddress
import time
from collections.abc import Awaitable, Callable, Mapping

from jwt import InvalidTokenError
from redis.exceptions import RedisError
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.client_ip import DEFAULT_TRUSTED_PROXIES, ClientIPResolver
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import decode_access_token
from app.middleware._request_context import (
    decode_access_token_cached,
    get_or_resolve_client_ip_from_scope,
    get_scope_header,
)
from app.middleware.rate_limit.backend import (
    InMemoryRateLimitBackend,
    RateLimitCheck,
    RateLimitState,
    RedisRateLimitBackend,
)
from app.middleware.rate_limit.policy import (
    AGGREGATE_RATE_LIMIT_BUCKET,
    DEFAULT_RATE_LIMIT_BUCKET,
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


class RateLimitMiddleware:
    """Thin pure-ASGI middleware wrapper around the rate-limit policy/backends."""

    TRUSTED_PROXIES = set(DEFAULT_TRUSTED_PROXIES)

    def __init__(
        self,
        app: ASGIApp,
        limits: Mapping[str, tuple[int, int]] | None = None,
        enabled: bool = True,
        trusted_proxies: list[str] | set[str] | tuple[str, ...] | None = None,
        redis_key_prefix: str = "riskhub:rl",
    ) -> None:
        self.app = app
        self.enabled = enabled
        self.redis_key_prefix = redis_key_prefix
        self.trusted_proxies = list(trusted_proxies) if trusted_proxies is not None else list(self.TRUSTED_PROXIES)
        self._trusted_proxies_tuple = tuple(self.trusted_proxies)
        self._client_ip_resolver = ClientIPResolver(self.trusted_proxies)
        self._default_settings = get_settings()
        self._memory_backend = InMemoryRateLimitBackend()
        self._redis_backend = RedisRateLimitBackend()
        configured_settings = getattr(getattr(app, "state", None), "settings", self._default_settings)
        self.limits: dict[str, RateLimitRule] = resolve_rate_limit_rules(
            configured_settings,
            explicit_limits=limits,
        )

    @property
    def state(self) -> dict[str, RateLimitState]:
        return self._memory_backend.state

    def _is_trusted_proxy(self, ip_str: str) -> bool:
        return self._client_ip_resolver.is_trusted_proxy(ip_str)

    def _get_client_ip(self, request: Request) -> str:
        return get_or_resolve_client_ip_from_scope(
            request.scope,
            resolver=self._client_ip_resolver,
            trusted_proxies=self._trusted_proxies_tuple,
        )

    def _get_limit_for_path(self, path: str) -> RateLimitRule:
        return get_limit_for_path(self.limits, path)

    def _get_scope_settings(self, scope: Scope):
        app_state = getattr(scope.get("app"), "state", None)
        return getattr(app_state, "settings", self._default_settings)

    def _get_rate_limit_identity_from_scope(self, scope: Scope, client_ip: str) -> str:
        """Bind a sensitive authenticated reader to its IP without retaining the raw user id."""
        settings = self._get_scope_settings(scope)
        principal: str | None = None
        auth_header = get_scope_header(scope, b"authorization") or ""
        scheme, sep, raw_token = auth_header.partition(" ")
        bearer_token = raw_token.strip() if sep and scheme.lower() == "bearer" else ""
        if bearer_token:
            try:
                payload = decode_access_token_cached(
                    scope,
                    bearer_token,
                    settings=settings,
                    decoder=decode_access_token,
                )
                subject = payload.get("sub")
                if subject is not None:
                    principal = str(subject)
            except InvalidTokenError:
                principal = None
        elif settings.mock_auth_enabled:
            mock_user_id = get_scope_header(scope, b"x-mock-user-id")
            if mock_user_id and mock_user_id.isdigit():
                principal = mock_user_id

        if principal is None:
            return client_ip
        digest = hashlib.sha256(principal.encode("utf-8")).hexdigest()[:24]
        return f"{client_ip}:principal:{digest}"

    def _get_rate_limit_identity(self, request: Request, client_ip: str) -> str:
        return self._get_rate_limit_identity_from_scope(request.scope, client_ip)

    def _is_fail_closed_path_from_scope(self, *, scope: Scope, path: str) -> bool:
        settings = self._get_scope_settings(scope)
        prefixes = settings.redis.rate_limit_fail_closed_prefixes
        for prefix in prefixes:
            if isinstance(prefix, str) and prefix and path.startswith(prefix):
                return True
        return False

    def _is_fail_closed_path(self, *, request: Request, path: str) -> bool:
        return self._is_fail_closed_path_from_scope(scope=request.scope, path=path)

    def _should_fail_closed_on_backend_error_from_scope(self, *, scope: Scope, path: str) -> bool:
        settings = self._get_scope_settings(scope)
        if getattr(settings, "debug", False):
            return False
        if settings.redis.rate_limit_fail_closed_on_backend_error:
            return True
        return self._is_fail_closed_path_from_scope(scope=scope, path=path)

    def _should_fail_closed_on_backend_error(self, *, request: Request, path: str) -> bool:
        return self._should_fail_closed_on_backend_error_from_scope(scope=request.scope, path=path)

    PROBE_EXEMPT_PATHS = frozenset({"/api/v1/livez", "/api/v1/readyz"})

    @staticmethod
    def _is_direct_loopback_probe(scope: Scope) -> bool:
        if any(
            get_scope_header(scope, header) is not None
            for header in (b"x-forwarded-for", b"forwarded", b"x-real-ip")
        ):
            return False
        client = scope.get("client")
        peer_ip = client[0] if client else None
        if not isinstance(peer_ip, str) or not peer_ip:
            return False
        try:
            addr = ipaddress.ip_address(peer_ip)
        except ValueError:
            return False
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        return addr.is_loopback

    def _build_checks(
        self,
        *,
        scope: Scope,
        client_ip: str,
        path: str,
    ) -> tuple[RateLimitCheck, ...]:
        is_principal_ip_family = any(path.startswith(prefix) for prefix in PRINCIPAL_IP_RATE_LIMIT_PREFIXES)
        rate_limit_identity = (
            self._get_rate_limit_identity_from_scope(scope, client_ip)
            if is_principal_ip_family
            else client_ip
        )
        bucket = get_bucket_for_path(self.limits, path)
        max_requests, window = self._get_limit_for_path(path)
        aggregate_max_requests, aggregate_window = get_default_limit(self.limits)
        aggregate_check: RateLimitCheck = (
            client_ip,
            AGGREGATE_RATE_LIMIT_BUCKET,
            aggregate_max_requests,
            aggregate_window,
        )
        if (
            bucket == DEFAULT_RATE_LIMIT_BUCKET
            and rate_limit_identity == client_ip
            and max_requests == aggregate_max_requests
            and window == aggregate_window
        ):
            return (aggregate_check,)
        return (
            aggregate_check,
            (rate_limit_identity, bucket, max_requests, window),
        )

    async def _evaluate_request(self, scope: Scope) -> Response | None:
        if not self.enabled:
            return None
        method = scope.get("method", "")
        if method == "OPTIONS":
            return None
        path = scope.get("path", "")
        if method in {"GET", "HEAD"} and path in self.PROBE_EXEMPT_PATHS and self._is_direct_loopback_probe(scope):
            return None

        client_ip = get_or_resolve_client_ip_from_scope(
            scope,
            resolver=self._client_ip_resolver,
            trusted_proxies=self._trusted_proxies_tuple,
        )
        checks = self._build_checks(scope=scope, client_ip=client_ip, path=path)

        app_state = getattr(scope.get("app"), "state", None)
        redis = getattr(app_state, "redis", None)
        if redis is not None:
            try:
                allowed, retry_after, denied_index = await self._redis_backend.check_rate_limits_multi(
                    redis=redis,
                    redis_key_prefix=self.redis_key_prefix,
                    checks=checks,
                )
                if not allowed:
                    _, _, check_max_requests, check_window = checks[denied_index]
                    logger.warning(
                        "rate_limit_exceeded",
                        client_ip=client_ip,
                        path=path,
                        limit=check_max_requests,
                        window=check_window,
                    )
                    return build_rate_limit_response(retry_after=retry_after)
                return None
            except (RedisError, TimeoutError, OSError, RuntimeError) as exc:
                logger.warning("rate_limit_redis_error", client_ip=client_ip, path=path, error=str(exc))
                RATE_LIMIT_BACKEND_UNAVAILABLE_TOTAL.inc()
                if self._should_fail_closed_on_backend_error_from_scope(scope=scope, path=path):
                    return build_rate_limit_backend_unavailable_response()

        now = time.time()
        allowed, retry_after, denied_index = self._memory_backend.check_multi(checks, now=now)
        if not allowed:
            _, _, check_max_requests, check_window = checks[denied_index]
            logger.warning(
                "rate_limit_exceeded",
                client_ip=client_ip,
                path=path,
                limit=check_max_requests,
                window=check_window,
            )
            return build_rate_limit_response(retry_after=retry_after)
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        blocked_response = await self._evaluate_request(scope)
        if blocked_response is not None:
            await blocked_response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        blocked_response = await self._evaluate_request(request.scope)
        if blocked_response is not None:
            return blocked_response
        return await call_next(request)
