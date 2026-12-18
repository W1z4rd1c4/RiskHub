"""Protocol-level API request hardening middleware."""

from __future__ import annotations

from urllib.parse import parse_qs

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings


class ProtocolGuardMiddleware:
    """
    Lightweight request protocol hardening.

    Guards currently implemented:
    - Reject method override headers for API routes.
    - Reject duplicate values for sensitive query keys.
    - Enforce JSON content type for security-sensitive POST/PUT/PATCH prefixes.
    """

    METHOD_OVERRIDE_HEADERS = (
        "x-http-method-override",
        "x-method-override",
        "x-http-method",
    )
    _METHOD_OVERRIDE_HEADER_BYTES = frozenset(h.encode("ascii") for h in METHOD_OVERRIDE_HEADERS)

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._default_settings = get_settings()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        app_state = getattr(scope.get("app"), "state", None)
        settings = getattr(app_state, "settings", self._default_settings)
        if not getattr(settings, "protocol_guard_enabled", True):
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not path.startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return

        block_method_override = getattr(settings, "protocol_guard_block_method_override", True)
        method = scope.get("method", "")
        check_json_body = False
        if method in {"POST", "PUT", "PATCH"}:
            guarded_prefixes = tuple(
                p for p in getattr(settings, "protocol_guard_json_prefixes", []) if isinstance(p, str) and p
            )
            check_json_body = bool(guarded_prefixes and any(path.startswith(prefix) for prefix in guarded_prefixes))

        content_length: str | None = None
        content_type: str | None = None
        if block_method_override or check_json_body:
            for raw_name, raw_value in scope.get("headers", ()):
                lower_name = raw_name if raw_name.islower() else raw_name.lower()
                if block_method_override and lower_name in self._METHOD_OVERRIDE_HEADER_BYTES and raw_value:
                    await JSONResponse(
                        status_code=400,
                        content={
                            "detail": "Method override headers are not allowed.",
                            "code": "method_override_not_allowed",
                        },
                    )(scope, receive, send)
                    return
                if check_json_body:
                    if lower_name == b"content-length" and content_length is None:
                        content_length = raw_value.decode("latin-1")
                    elif lower_name == b"content-type" and content_type is None:
                        content_type = raw_value.decode("latin-1")

        sensitive_keys = {
            key for key in getattr(settings, "protocol_guard_sensitive_query_keys", []) if isinstance(key, str) and key
        }
        query_bytes = scope.get("query_string", b"")
        if sensitive_keys and query_bytes:
            parsed = parse_qs(query_bytes.decode("latin-1"), keep_blank_values=True)
            for key in sensitive_keys:
                values = parsed.get(key)
                if values and len(values) > 1:
                    await JSONResponse(
                        status_code=400,
                        content={
                            "detail": f"Duplicate query parameter is not allowed: {key}",
                            "code": "duplicate_query_parameter",
                        },
                    )(scope, receive, send)
                    return

        if check_json_body:
            has_body = content_length is None or content_length.strip() != "0"
            if has_body and "application/json" not in (content_type or "").lower():
                await JSONResponse(
                    status_code=415,
                    content={
                        "detail": "Content-Type must be application/json.",
                        "code": "unsupported_content_type",
                    },
                )(scope, receive, send)
                return

        await self.app(scope, receive, send)
