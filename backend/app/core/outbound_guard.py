from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
from collections.abc import Iterable
from contextvars import ContextVar
from urllib.parse import urljoin, urlparse

import httpcore
import httpx

from app.core.config import Settings

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

DEFAULT_MAX_RESPONSE_BYTES = 5 * 1024 * 1024
DEFAULT_OUTBOUND_LIMITS = httpx.Limits(
    max_connections=100,
    max_keepalive_connections=20,
    keepalive_expiry=5.0,
)
_STREAM_CHUNK_SIZE = 65_536
_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_PINNED_TARGET_IPS: ContextVar[dict[tuple[str, int], IPAddress] | None] = ContextVar(
    "_outbound_pinned_target_ips",
    default=None,
)
_ALLOW_PRIVATE_OVERRIDE: ContextVar[bool | None] = ContextVar(
    "_outbound_allow_private_override",
    default=None,
)


class OutboundRequestError(RuntimeError):
    """Raised when an outbound request violates security guardrails."""


def _normalize_host(host: str | None) -> str | None:
    if not host:
        return None
    normalized = host.strip().lower().rstrip(".")
    return normalized or None


def _host_matches_allowlist(host: str, allowlist: set[str]) -> bool:
    if host in allowlist:
        return True
    return any(host.endswith(f".{entry}") for entry in allowlist)


def _is_disallowed_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_disallowed_ip(ip.ipv4_mapped)
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK:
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


def _is_private_or_local_host(host: str) -> bool:
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return _is_disallowed_ip(ip)


def _select_pinned_ip(resolved_ips: set[IPAddress]) -> IPAddress:
    return min(resolved_ips, key=lambda ip: (ip.version, str(ip)))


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
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise OutboundRequestError("Outbound URL must use http/https.")

    host = _normalize_host(parsed.hostname)
    if not host:
        raise OutboundRequestError("Outbound URL host is missing.")

    allow_private_effective = bool(allow_private or outbound_settings.allow_private_destinations)
    if not allow_private_effective and _is_private_or_local_host(host):
        raise OutboundRequestError(f"Private/local outbound destination is blocked: {host}")

    merged_allowlist = {
        normalized
        for candidate in (list(outbound_settings.allowed_hosts) + list(allowed_hosts or []))
        if (normalized := _normalize_host(candidate))
    }
    if not merged_allowlist:
        raise OutboundRequestError("Outbound host allowlist is empty; explicit allowed_hosts are required.")
    if not _host_matches_allowlist(host, merged_allowlist):
        raise OutboundRequestError(f"Outbound host is not allowlisted: {host}")


async def resolve_outbound_ips(host: str) -> set[IPAddress]:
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
        resolved_ips.add(ipaddress.ip_address(str(sockaddr[0])))
    if not resolved_ips:
        raise OutboundRequestError(f"Failed to resolve outbound host: {host}")
    return resolved_ips


async def _resolve_and_guard_outbound_url(
    *,
    url: str,
    settings: Settings,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool = False,
) -> set[IPAddress] | None:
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
        return None

    resolved_ips = await resolve_outbound_ips(host)
    for resolved_ip in resolved_ips:
        if _is_disallowed_ip(resolved_ip):
            raise OutboundRequestError(f"Outbound destination resolves to blocked IP: {resolved_ip}")
    return resolved_ips


async def guard_resolved_outbound_url(
    *,
    url: str,
    settings: Settings,
    allowed_hosts: Iterable[str] | None = None,
    allow_private: bool = False,
) -> None:
    await _resolve_and_guard_outbound_url(
        url=url,
        settings=settings,
        allowed_hosts=allowed_hosts,
        allow_private=allow_private,
    )


async def _read_bounded_response(response: httpx.Response, *, max_bytes: int) -> httpx.Response:
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length.strip()) > max_bytes:
                await response.aclose()
                raise OutboundRequestError(
                    f"Outbound response exceeds maximum allowed size ({max_bytes} bytes)."
                )
        except ValueError:
            pass

    chunks: list[bytes] = []
    total_bytes = 0
    try:
        async for chunk in response.aiter_bytes(chunk_size=_STREAM_CHUNK_SIZE):
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise OutboundRequestError(
                    f"Outbound response exceeds maximum allowed size ({max_bytes} bytes)."
                )
            chunks.append(chunk)
    finally:
        await response.aclose()

    body = b"".join(chunks)
    had_content_encoding = "content-encoding" in response.headers
    headers = httpx.Headers(
        [
            (key, value)
            for key, value in response.headers.multi_items()
            if not (had_content_encoding and key.lower() in {"content-encoding", "content-length"})
        ]
    )
    return httpx.Response(
        status_code=response.status_code,
        headers=headers,
        content=body,
        request=response.request,
        extensions=response.extensions,
    )


class _GuardedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Network backend that validates and pins destination IPs at TCP connect time."""

    def __init__(self, *, allow_private: bool = False) -> None:
        self._allow_private = allow_private
        self._backend = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        allow_private_override = _ALLOW_PRIVATE_OVERRIDE.get()
        effective_allow_private = (
            allow_private_override if allow_private_override is not None else self._allow_private
        )
        stripped = host.strip("[]")
        normalized_host = _normalize_host(stripped)
        pinned_ips = _PINNED_TARGET_IPS.get()
        pinned_ip = pinned_ips.get((normalized_host, port)) if (pinned_ips and normalized_host) else None
        if pinned_ip is not None:
            if not effective_allow_private and _is_disallowed_ip(pinned_ip):
                raise OutboundRequestError(f"Outbound destination resolves to blocked IP: {pinned_ip}")
            target_host = str(pinned_ip)
        else:
            try:
                literal_ip = ipaddress.ip_address(stripped)
            except ValueError:
                resolved_ips = await resolve_outbound_ips(host)
                if not effective_allow_private:
                    for resolved_ip in resolved_ips:
                        if _is_disallowed_ip(resolved_ip):
                            raise OutboundRequestError(
                                f"Outbound destination resolves to blocked IP: {resolved_ip}"
                            )
                target_host = str(_select_pinned_ip(resolved_ips))
            else:
                if not effective_allow_private and _is_disallowed_ip(literal_ip):
                    raise OutboundRequestError(f"Outbound destination resolves to blocked IP: {literal_ip}")
                target_host = str(literal_ip)

        return await self._backend.connect_tcp(
            target_host,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise OutboundRequestError("Unix domain socket outbound connections are not allowed.")

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class _GuardedAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    """HTTP transport backed by _GuardedNetworkBackend to prevent DNS rebinding."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        verify: ssl.SSLContext | str | bool = True,
        limits: httpx.Limits = DEFAULT_OUTBOUND_LIMITS,
    ) -> None:
        ssl_context = httpx.create_ssl_context(verify=verify, trust_env=False)
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=_GuardedNetworkBackend(allow_private=allow_private),
        )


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
    max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
) -> httpx.Response:
    if max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")

    outbound_settings = settings.outbound
    allow_private_effective = bool(allow_private or outbound_settings.allow_private_destinations)
    current_url = url
    current_params = params
    is_real_client = isinstance(client, httpx.AsyncClient)

    for redirect_count in range(max_redirects + 1):
        resolved_ips = await _resolve_and_guard_outbound_url(
            url=current_url,
            settings=settings,
            allowed_hosts=allowed_hosts,
            allow_private=allow_private,
        )
        if is_real_client:
            request = client.build_request(
                "GET",
                current_url,
                params=current_params,
                headers=headers,
            )
            parsed_url = request.url
            normalized_host = _normalize_host(parsed_url.host.strip("[]"))
            effective_port = (
                parsed_url.port if parsed_url.port is not None else (443 if parsed_url.scheme == "https" else 80)
            )
            pinned_targets: dict[tuple[str, int], IPAddress] | None = (
                {(normalized_host, effective_port): _select_pinned_ip(resolved_ips)}
                if (resolved_ips and normalized_host is not None)
                else None
            )
            pinned_token = _PINNED_TARGET_IPS.set(pinned_targets)
            allow_private_token = _ALLOW_PRIVATE_OVERRIDE.set(allow_private_effective)
            try:
                response = await client.send(request, follow_redirects=False, stream=True)
            finally:
                _PINNED_TARGET_IPS.reset(pinned_token)
                _ALLOW_PRIVATE_OVERRIDE.reset(allow_private_token)
        else:
            response = await client.get(
                current_url,
                params=current_params,
                headers=headers,
                follow_redirects=False,
            )

        is_redirect = response.status_code in (301, 302, 303, 307, 308)
        location = response.headers.get("location") if is_redirect else None
        if not is_redirect or outbound_settings.block_redirects or not location:
            if is_real_client:
                return await _read_bounded_response(response, max_bytes=max_bytes)
            content = getattr(response, "content", None)
            if isinstance(content, (bytes, bytearray)) and len(content) > max_bytes:
                raise OutboundRequestError(
                    f"Outbound response exceeds maximum allowed size ({max_bytes} bytes)."
                )
            return response

        if is_real_client:
            await response.aclose()

        try:
            redirect_url = urljoin(current_url, location)
            source = httpx.URL(current_url)
            target = httpx.URL(redirect_url)
        except (ValueError, httpx.InvalidURL) as exc:
            raise OutboundRequestError("Outbound redirect URL is invalid.") from exc
        if (source.scheme, source.host, source.port) != (target.scheme, target.host, target.port):
            # Allowlisting does not authorize another origin to receive caller
            # headers, client-default authentication or custom directory keys.
            raise OutboundRequestError("Outbound redirects must retain the original origin.")
        current_url = redirect_url
        current_params = None
        if redirect_count == max_redirects:
            raise OutboundRequestError("Outbound redirect chain exceeded the maximum allowed hops.")
    raise OutboundRequestError("Outbound redirect chain could not be resolved.")


def build_outbound_client(
    *,
    settings: Settings,
    timeout_seconds: float,
    allow_private: bool | None = None,
) -> httpx.AsyncClient:
    effective_allow_private = (
        bool(settings.outbound.allow_private_destinations)
        if allow_private is None
        else bool(allow_private)
    )
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_seconds),
        trust_env=False,
        follow_redirects=False,
        transport=_GuardedAsyncHTTPTransport(
            allow_private=effective_allow_private,
            limits=DEFAULT_OUTBOUND_LIMITS,
        ),
    )
