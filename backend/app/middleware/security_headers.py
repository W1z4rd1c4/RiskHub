from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings

_DEBUG_CSP_DIRECTIVES = (
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "img-src 'self'",
    "connect-src 'self' http://localhost:* https://*",
    "frame-ancestors 'none'",
    "form-action 'self'",
    "base-uri 'self'",
    "object-src 'none'",
)
_PROD_CSP_DIRECTIVES = (
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "font-src 'self'",
    "img-src 'self'",
    "connect-src 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "upgrade-insecure-requests",
)
_PERMISSIONS_POLICY = "geolocation=(), microphone=(), camera=(), payment=(), usb=()"
_HSTS_VALUE = "max-age=31536000; includeSubDomains; preload"


class SecurityHeadersMiddleware:
    """
    Middleware to add security headers to all responses.

    Headers added:
    - X-Frame-Options: Prevents clickjacking
    - X-Content-Type-Options: Prevents MIME type sniffing
    - Strict-Transport-Security: Forces HTTPS
    - Referrer-Policy: Controls referrer information
    - Content-Security-Policy: Restricts resource loading
    - Permissions-Policy: Controls browser features
    """

    def __init__(self, app: ASGIApp, enable_hsts: bool = True, csp_report_uri: str | None = None) -> None:
        self.app = app
        self.enable_hsts = enable_hsts
        self.csp_report_uri = csp_report_uri
        self._default_settings = get_settings()
        report_suffix = f"; report-uri {csp_report_uri}" if csp_report_uri else ""
        self._debug_csp = "; ".join(_DEBUG_CSP_DIRECTIVES) + report_suffix
        self._prod_csp = "; ".join(_PROD_CSP_DIRECTIVES) + report_suffix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        sensitive_auth = (
            (path == "/mcp" or path.startswith("/mcp/"))
            or path.startswith(
                ("/api/v1/auth/", "/api/v1/admin/ai-integration", "/api/oauth/", "/.well-known/oauth-")
            )
            or (
                path.startswith("/api/v1/users/")
                and any(part in path for part in ("invitations", "password-reset", "local-auth"))
            )
        )

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                app_state = getattr(scope.get("app"), "state", None)
                settings = getattr(app_state, "settings", self._default_settings)
                headers = MutableHeaders(scope=message)
                headers["X-Frame-Options"] = "DENY"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer" if sensitive_auth else "strict-origin-when-cross-origin"
                if sensitive_auth:
                    headers["Cache-Control"] = "no-store"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                headers["Permissions-Policy"] = _PERMISSIONS_POLICY
                if self.enable_hsts and not settings.debug:
                    headers["Strict-Transport-Security"] = _HSTS_VALUE
                headers["Content-Security-Policy"] = self._debug_csp if settings.debug else self._prod_csp
            await send(message)

        await self.app(scope, receive, send_wrapper)
