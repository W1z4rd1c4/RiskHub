"""
Logging context middleware for request tracking.

This middleware:
1. Generates or extracts X-Request-ID header for request tracing
2. Binds request_id, client_ip to structlog context
3. Extracts user_id from JWT token if authenticated

All downstream loggers automatically include this context.
"""

from __future__ import annotations

import uuid
from collections.abc import MutableMapping
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.client_ip import DEFAULT_TRUSTED_PROXIES, ClientIPResolver
from app.core.logging import client_ip_ctx, get_logger, request_id_ctx, user_id_ctx
from app.core.security import TokenDecodeError, decode_access_token
from app.middleware._request_context import (
    decode_access_token_cached,
    get_or_resolve_client_ip_from_scope,
)
from app.services._config.lookup import (
    begin_config_cache_request_scope,
    end_config_cache_request_scope,
)

logger = get_logger("middleware.logging")


class LoggingContextMiddleware:
    """Middleware to inject request context into structlog."""

    TRUSTED_PROXIES = set(DEFAULT_TRUSTED_PROXIES)

    def __init__(
        self,
        app: ASGIApp,
        trusted_proxies: list[str] | set[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.app = app
        proxy_entries = list(trusted_proxies) if trusted_proxies is not None else list(self.TRUSTED_PROXIES)
        self._trusted_proxies_tuple = tuple(proxy_entries)
        self._client_ip_resolver = ClientIPResolver(proxy_entries)

    def _get_client_ip(self, request: Request) -> str:
        """Resolve effective client IP using trusted-proxy chain semantics."""
        return get_or_resolve_client_ip_from_scope(
            request.scope,
            resolver=self._client_ip_resolver,
            trusted_proxies=self._trusted_proxies_tuple,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id_header: str | None = None
        auth_header: str | None = None
        for raw_name, raw_value in scope.get("headers", ()):
            lower_name = raw_name if raw_name.islower() else raw_name.lower()
            if lower_name == b"x-request-id" and request_id_header is None:
                request_id_header = raw_value.decode("latin-1")
            elif lower_name == b"authorization" and auth_header is None:
                auth_header = raw_value.decode("latin-1")

        # Generate or extract request ID
        request_id = request_id_header or str(uuid.uuid4())

        # Extract client IP once per request using the same trusted proxy logic as rate limiting.
        client_ip = get_or_resolve_client_ip_from_scope(
            scope,
            resolver=self._client_ip_resolver,
            trusted_proxies=self._trusted_proxies_tuple,
        )

        method = scope.get("method", "")
        path = scope.get("path", "")
        query_bytes = scope.get("query_string", b"")
        query = (
            query_bytes.decode("latin-1")
            if query_bytes and not path.startswith(("/api/v1/auth/", "/api/v1/users/", "/api/oauth/", "/mcp"))
            else None
        )

        # Set context variables for the duration of this request
        request_id_token = request_id_ctx.set(request_id)
        client_ip_token = client_ip_ctx.set(client_ip)
        config_scope_token = begin_config_cache_request_scope()
        user_id_token = None

        try:
            # Try to extract user_id from JWT token (cached on scope state for downstream consumers)
            if auth_header:
                scheme, sep, raw_token = auth_header.partition(" ")
                token = raw_token.strip()
                if sep and scheme.lower() == "bearer" and token:
                    app_state = getattr(scope.get("app"), "state", None)
                    settings = getattr(app_state, "settings", None)
                    if settings is not None:
                        user_id = _extract_user_id_from_token(token, settings=settings, scope=scope)
                        if user_id:
                            user_id_token = user_id_ctx.set(user_id)

            # Log request start
            logger.info(
                "request_started",
                method=method,
                path=path,
                query=query,
            )

            status_code: int | None = None

            async def send_wrapper(message: Message) -> None:
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = int(message["status"])
                    headers = MutableHeaders(scope=message)
                    headers["X-Request-ID"] = request_id
                await send(message)

            # Process request
            await self.app(scope, receive, send_wrapper)

            # Log request completion
            logger.info(
                "request_completed",
                method=method,
                path=path,
                status_code=status_code,
            )

        except Exception as e:
            logger.error(
                "request_error",
                method=method,
                path=path,
                error=str(e),
                error_type=type(e).__name__,
            )
            raise
        finally:
            # Reset context variables
            end_config_cache_request_scope(config_scope_token)
            request_id_ctx.reset(request_id_token)
            client_ip_ctx.reset(client_ip_token)
            if user_id_token:
                user_id_ctx.reset(user_id_token)


def _extract_user_id_from_token(
    token: str,
    *,
    settings: Any,
    scope: MutableMapping[str, Any] | None = None,
) -> int | None:
    """
    Extract user_id from JWT token with signature verification.

    This validates the JWT before trusting the user_id for logging context.
    Invalid/expired tokens return None (no attribution).
    """
    try:
        payload = decode_access_token_cached(
            scope,
            token,
            settings=settings,
            decoder=decode_access_token,
        )
        # Token encodes user_id as dedicated claim, sub is email
        user_id = payload.get("user_id")
        if user_id is not None:
            return int(user_id)
        return None
    except (TokenDecodeError, ValueError, TypeError):
        # Invalid/expired token - no user attribution
        return None
    except Exception:
        return None
