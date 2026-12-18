"""Bound HTTP request bodies before parsing, including chunked requests."""

from __future__ import annotations

from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

AUTH_MAX_BODY_BYTES = 16_384
DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024
SENSITIVE_USER_PATH_MARKERS: tuple[str, ...] = (
    "invitations",
    "password-reset",
    "local-auth",
    "recovery",
)
_BODY_ENFORCED_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})


def is_sensitive_auth_path(path: str) -> bool:
    return path.startswith("/api/v1/auth/") or (
        path.startswith("/api/v1/users/")
        and any(word in path for word in SENSITIVE_USER_PATH_MARKERS)
    )


def _extract_content_length(scope: Scope) -> int | None:
    for name, raw_value in scope.get("headers", ()):
        if name.lower() == b"content-length":
            try:
                parsed = int(raw_value.decode("ascii").strip())
            except (UnicodeDecodeError, ValueError):
                return None
            return parsed if parsed >= 0 else None
    return None


def _build_too_large_response(*, sensitive_auth: bool) -> JSONResponse:
    if sensitive_auth:
        return JSONResponse(
            {"detail": "Authentication request too large"},
            status_code=413,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
    return JSONResponse(
        {"detail": "Request payload too large"},
        status_code=413,
    )


class AuthBodyLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        auth_max_bytes: int = AUTH_MAX_BODY_BYTES,
        default_max_bytes: int = DEFAULT_MAX_BODY_BYTES,
    ) -> None:
        self.app = app
        self.auth_max_bytes = auth_max_bytes
        self.default_max_bytes = default_max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in _BODY_ENFORCED_METHODS:
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        sensitive_auth = is_sensitive_auth_path(path)
        max_bytes = self.auth_max_bytes if sensitive_auth else self.default_max_bytes

        content_length = _extract_content_length(scope)
        if content_length is not None and content_length > max_bytes:
            await _build_too_large_response(sensitive_auth=sensitive_auth)(scope, receive, send)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                await Response(status_code=499)(scope, receive, send)
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > max_bytes:
                await _build_too_large_response(sensitive_auth=sensitive_auth)(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
