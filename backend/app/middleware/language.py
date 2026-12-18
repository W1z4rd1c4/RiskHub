"""
Language Detection Middleware

Detects the user's preferred language from:
1. Accept-Language HTTP header
2. User preference stored in database (if authenticated)
3. Default to English

Adds the detected locale to request.state.locale for use in endpoints.
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.i18n import get_locale_from_header
from app.middleware._request_context import get_scope_header, get_scope_state


class LanguageMiddleware:
    """
    Middleware to detect and set the request language.

    The detected locale is stored in request.state.locale and can be
    accessed by endpoints to return translated responses.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Get Accept-Language header
        accept_language = get_scope_header(scope, b"accept-language") or ""

        # Detect locale from header
        locale = get_locale_from_header(accept_language)

        # Keep middleware locale detection header-based only.
        # User-level language preference is applied in authenticated flows where
        # user context is guaranteed, while middleware must also handle
        # unauthenticated requests safely.

        # Store locale in request state for endpoint access
        get_scope_state(scope)["locale"] = locale

        # Process request and add Content-Language header to response
        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Language"] = locale
            await send(message)

        await self.app(scope, receive, send_wrapper)
