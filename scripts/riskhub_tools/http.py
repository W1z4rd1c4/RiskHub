"""HTTP-only requests for operator tools, without implicit redirects."""

from __future__ import annotations

from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPHandler,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
)


def open_http(target: Request | str, *, timeout: float):
    """Use normal TLS verification and never automatically forward credentials to a redirect."""
    try:
        url = target if isinstance(target, str) else target.full_url
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.port == 0
            or "\\" in parts.netloc
            or any(character.isspace() or ord(character) < 32 for character in url)
        ):
            raise ValueError
        request = Request(url) if isinstance(target, str) else target
        if request.type != parts.scheme or request.host != parts.netloc:
            raise ValueError
    except ValueError as exc:
        raise URLError("Expected a valid HTTP(S) URL without embedded credentials") from exc

    # No file, data, FTP or redirect handlers. A redirect is surfaced to the
    # caller as an HTTPError, just like every other non-successful response.
    opener = OpenerDirector()
    for handler in (ProxyHandler(), HTTPHandler(), HTTPSHandler(), HTTPDefaultErrorHandler(), HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener.open(request, timeout=timeout)
