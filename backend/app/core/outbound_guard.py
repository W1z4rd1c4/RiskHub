from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Iterable
from urllib.parse import urljoin, urlparse

import httpcore
import httpx

from app.core.config import Settings

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class OutboundRequestError(RuntimeError):
    """Raised when an outbound request violates security guardrails."""


def _has_control_or_whitespace(value: str) -> bool:
    return any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in value)


def _normalize_host(host: str | None) -> str | None:
    if not host:
        return None
    normalized = host.strip().lower().rstrip(".")
    if not normalized or _has_control_or_whitespace(normalized) or "%" in normalized:
        return None
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if not normalized:
        return None
    try:
        ip = ipaddress.ip_address(normalized)
        return str(ip)
    except ValueError:
        pass
    if ".." in normalized or normalized.startswith("."):
        return None
    try:
        return normalized.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None


def _host_matches_allowlist(host: str, allowlist: set[str]) -> bool:
    if host in allowlist:
        return True
    return any(host.endswith(f".{entry}") for entry in allowlist)


def _is_disallowed_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_disallowed_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and _is_disallowed_ip(ip.sixtofour):
            return True
        if ip.teredo is not None:
            server_ip, client_ip = ip.teredo
            if _is_disallowed_ip(server_ip) or _is_disallowed_ip(client_ip):
                return True
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _parse_ip_literal(host: str) -> IPAddress | None:
    candidate = host.split("%", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        pass
    # Catch non-canonical IPv4 forms (decimal, octal, hex, shorthand e.g. 127.1 or 0x7f000001).
    try:
        packed = socket.inet_aton(candidate)
    except OSError:
        return None
    return ipaddress.IPv4Address(packed)


def _is_private_or_local_host(host: str) -> bool:
    if (
        host in {"localhost", "localhost.localdomain"}
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    ):
        return True
    ip = _parse_ip_literal(host)
    if ip is None:
        return False
    return _is_disallowed_ip(ip)


def _effective_port(url: httpx.URL) -> int | None:
    if url.port is not None:
        return url.port
    scheme = url.scheme.lower()
    if scheme == "https":
        return 443
    if scheme == "http":
        return 80
    return None


def extract_host(url: str) -> str | None:
    return _normalize_host(urlparse(url).hostname)


def guard_outbound_url(
    *,
    url: str,
    settings: Settings,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool = False,
) -> None:
    outbound_settings = settings.outbound
    if not url or _has_control_or_whitespace(url):
        raise OutboundRequestError("Outbound URL contains invalid characters.")
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise OutboundRequestError("Outbound URL must use http/https.")
    if parsed.username is not None or parsed.password is not None:
        raise OutboundRequestError("Outbound URL must not include embedded credentials.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise OutboundRequestError("Outbound URL port is invalid.") from exc

    host = _normalize_host(parsed.hostname)
    if not host:
        raise OutboundRequestError("Outbound URL host is missing.")

    merged_allowlist = {
        normalized
        for candidate in (list(outbound_settings.allowed_hosts) + list(allowed_hosts or []))
        if (normalized := _normalize_host(candidate))
    }
    if merged_allowlist and not _host_matches_allowlist(host, merged_allowlist):
        raise OutboundRequestError(f"Outbound host is not allowlisted: {host}")

    allow_private_effective = bool(allow_private or outbound_settings.allow_private_destinations)
    if not allow_private_effective and _is_private_or_local_host(host):
        raise OutboundRequestError(f"Private/local outbound destination is blocked: {host}")


async def resolve_outbound_ips(host: str) -> set[IPAddress]:
    literal_ip = _parse_ip_literal(host)
    if literal_ip is not None:
        return {literal_ip}
    try:
        addr_info = await asyncio.get_running_loop().getaddrinfo(
            host,
            None,
            type=socket.SOCK_STREAM,
            proto=socket.IPPROTO_TCP,
        )
    except socket.gaierror as exc:
        raise OutboundRequestError(f"Failed to resolve outbound host: {host}") from exc

    resolved_ips: set[IPAddress] = set()
    for _family, _socktype, _proto, _canonname, sockaddr in addr_info:
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        resolved_ips.add(ipaddress.ip_address(raw_ip))
    if not resolved_ips:
        raise OutboundRequestError(f"Failed to resolve outbound host: {host}")
    return resolved_ips


async def guard_resolved_outbound_url(
    *,
    url: str,
    settings: Settings,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool = False,
) -> None:
    outbound_settings = settings.outbound
    guard_outbound_url(
        url=url,
        settings=settings,
        allowed_hosts=allowed_hosts,
        allow_private=allow_private,
    )
    host = extract_host(url)
    if host is None:
        raise OutboundRequestError("Outbound URL host is missing.")

    allow_private_effective = bool(allow_private or outbound_settings.allow_private_destinations)
    if allow_private_effective:
        return

    for resolved_ip in await resolve_outbound_ips(host):
        if _is_disallowed_ip(resolved_ip):
            raise OutboundRequestError(f"Outbound destination resolves to blocked IP: {resolved_ip}")


async def guarded_get(
    client: httpx.AsyncClient,
    *,
    url: str,
    settings: Settings,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool = False,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    max_redirects: int = 5,
) -> httpx.Response:
    outbound_settings = settings.outbound
    current_url = url
    current_params = params
    for redirect_count in range(max_redirects + 1):
        await guard_resolved_outbound_url(
            url=current_url,
            settings=settings,
            allowed_hosts=allowed_hosts,
            allow_private=allow_private,
        )
        response = await client.get(
            current_url,
            params=current_params,
            headers=headers,
            follow_redirects=False,
        )
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        if outbound_settings.block_redirects:
            return response
        location = response.headers.get("location")
        if not location:
            return response
        try:
            redirect_url = urljoin(current_url, location)
            source = httpx.URL(current_url)
            target = httpx.URL(redirect_url)
        except (ValueError, httpx.InvalidURL) as exc:
            raise OutboundRequestError("Outbound redirect URL is invalid.") from exc
        if target.username or target.password:
            raise OutboundRequestError("Outbound redirect URL must not include embedded credentials.")
        source_origin = (source.scheme.lower(), _normalize_host(source.host), _effective_port(source))
        target_origin = (target.scheme.lower(), _normalize_host(target.host), _effective_port(target))
        if source_origin != target_origin or target_origin[1] is None:
            # Allowlisting does not authorize another origin to receive caller
            # headers, client-default authentication or custom directory keys.
            raise OutboundRequestError("Outbound redirects must retain the original origin.")
        current_url = redirect_url
        current_params = None
        if redirect_count == max_redirects:
            raise OutboundRequestError("Outbound redirect chain exceeded the maximum allowed hops.")
    raise OutboundRequestError("Outbound redirect chain could not be resolved.")


_SocketOption = tuple[int, int, int] | tuple[int, int, bytes | bytearray] | tuple[int, int, None, int]


class _GuardedAsyncNetworkBackend(httpcore.AsyncNetworkBackend):
    """Resolve and validate outbound IPs right at TCP connect time to prevent DNS rebinding."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[_SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        normalized_host = _normalize_host(host)
        if not normalized_host or _is_private_or_local_host(normalized_host):
            raise OutboundRequestError(f"Private/local outbound destination is blocked: {host}")
        resolved_ips = await resolve_outbound_ips(normalized_host)
        for resolved_ip in resolved_ips:
            if _is_disallowed_ip(resolved_ip):
                raise OutboundRequestError(f"Outbound destination resolves to blocked IP: {resolved_ip}")
        ordered_ips = sorted(resolved_ips, key=lambda ip: (ip.version, str(ip)))
        deadline: float | None = None
        if timeout is not None:
            deadline = asyncio.get_running_loop().time() + max(timeout, 0.0)
        last_error: Exception | None = None
        for idx, target_ip in enumerate(ordered_ips):
            attempt_timeout: float | None = timeout
            if deadline is not None:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0 and idx > 0:
                    break
                remaining_attempts = len(ordered_ips) - idx
                attempt_timeout = max(remaining, 0.0) / remaining_attempts
            try:
                return await self._inner.connect_tcp(
                    str(target_ip),
                    port,
                    timeout=attempt_timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise OutboundRequestError(f"Failed to connect to outbound host: {host}")

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[_SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise OutboundRequestError("Unix domain socket outbound connections are blocked.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def build_outbound_client(
    *,
    settings: Settings,
    timeout_seconds: float,
    allow_private: bool = False,
) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport(trust_env=False)
    if not (allow_private or settings.outbound.allow_private_destinations):
        pool = getattr(transport, "_pool", None)
        inner_backend = getattr(pool, "_network_backend", None)
        if pool is None or not isinstance(inner_backend, httpcore.AsyncNetworkBackend):
            raise OutboundRequestError("Unable to wrap outbound HTTP transport network backend.")
        pool._network_backend = _GuardedAsyncNetworkBackend(inner_backend)
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_seconds),
        trust_env=False,
        follow_redirects=False,
        transport=transport,
    )
