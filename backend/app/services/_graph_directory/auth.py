from __future__ import annotations

import asyncio
import hashlib
import importlib
import inspect
import ipaddress
import socket
from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter

from app.core.config import EntraConfidentialCredential, Settings
from app.core.datetime_utils import utc_now
from app.core.external_identity_policy import require_external_directory
from app.core.outbound_guard import OutboundRequestError, extract_host, guard_outbound_url, guard_resolved_outbound_url
from app.services._graph_directory.errors import (
    GraphCredentialError,
    GraphDependencyError,
    GraphProviderUnavailableError,
    GraphTokenAcquisitionError,
    GraphTransientError,
)

_GRAPH_SCOPE = "https://graph.microsoft.com/.default"
_MSAL_ALLOWED_HOSTS = ("login.microsoftonline.com",)
_MSAL_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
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


def _guard_resolved_host_sync(*, url: str, settings: Settings) -> None:
    if settings.outbound.allow_private_destinations:
        return
    host = extract_host(url)
    if host is None:
        raise OutboundRequestError("Outbound URL host is missing.")
    try:
        addr_info = socket.getaddrinfo(
            host,
            None,
            type=socket.SOCK_STREAM,
            proto=socket.IPPROTO_TCP,
        )
    except socket.gaierror as exc:
        raise OutboundRequestError(f"Failed to resolve outbound host: {host}") from exc

    resolved_ips: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for _family, _socktype, _proto, _canonname, sockaddr in addr_info:
        resolved_ips.add(ipaddress.ip_address(str(sockaddr[0])))
    if not resolved_ips:
        raise OutboundRequestError(f"Failed to resolve outbound host: {host}")
    for resolved_ip in resolved_ips:
        if _is_disallowed_ip(resolved_ip):
            raise OutboundRequestError(f"Outbound destination resolves to blocked IP: {resolved_ip}")


class _RejectHttpAdapter(HTTPAdapter):
    """Refuse plaintext HTTP requests from MSAL."""

    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: Any = None,
        verify: Any = True,
        cert: Any = None,
        proxies: Any = None,
    ) -> requests.Response:
        raise OutboundRequestError("MSAL requests must use HTTPS.")


class _HardenedMsalHTTPAdapter(HTTPAdapter):
    """Enforce HTTPS, host allowlist, DNS/IP guard, TLS verification, no redirects, and explicit timeouts."""

    def __init__(self, *, settings: Settings, default_timeout: tuple[float, float]) -> None:
        super().__init__()
        self._settings = settings
        self._default_timeout = default_timeout

    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: Any = None,
        verify: Any = True,
        cert: Any = None,
        proxies: Any = None,
    ) -> requests.Response:
        url = request.url or ""
        if urlparse(url).scheme.lower() != "https":
            raise OutboundRequestError("MSAL requests must use HTTPS.")
        guard_outbound_url(url=url, settings=self._settings, allowed_hosts=_MSAL_ALLOWED_HOSTS)
        _guard_resolved_host_sync(url=url, settings=self._settings)
        effective_timeout = self._default_timeout if timeout is None else timeout
        response = super().send(
            request,
            stream=stream,
            timeout=effective_timeout,
            verify=True,
            cert=cert,
            proxies=None,
        )
        if response.is_redirect or response.status_code in _MSAL_REDIRECT_STATUS_CODES:
            if getattr(response, "raw", None) is not None:
                response.close()
            raise OutboundRequestError("Outbound redirects are disabled for MSAL token requests.")
        return response


class _HardenedMsalSession(requests.Session):
    """Hardened requests.Session for MSAL with trust_env=False and redirects disabled."""

    def __init__(self, *, settings: Settings, timeout_seconds: float) -> None:
        super().__init__()
        self.trust_env = False
        self.max_redirects = 0
        self.verify = True
        connect_timeout = min(timeout_seconds, 5.0)
        self.default_timeout: tuple[float, float] = (connect_timeout, timeout_seconds)
        self.mount("https://", _HardenedMsalHTTPAdapter(settings=settings, default_timeout=self.default_timeout))
        self.mount("http://", _RejectHttpAdapter())

    def resolve_redirects(
        self,
        resp: requests.Response,
        req: requests.PreparedRequest,
        *args: Any,
        **kwargs: Any,
    ) -> Generator[requests.Response, None, None]:
        del req, args, kwargs
        if resp.is_redirect or self.get_redirect_target(resp):
            raise OutboundRequestError("Outbound redirects are disabled for MSAL token requests.")
        if False:
            yield resp


def _build_msal_http_client(settings: Settings) -> _HardenedMsalSession:
    timeout_seconds = max(float(settings.graph_timeout_seconds or 10.0), 1.0)
    return _HardenedMsalSession(settings=settings, timeout_seconds=timeout_seconds)


def _supports_kwarg(callable_obj: Any, name: str) -> bool:
    try:
        signature = inspect.signature(callable_obj)
    except (TypeError, ValueError):
        return False
    for parameter in signature.parameters.values():
        if parameter.kind is inspect.Parameter.VAR_KEYWORD or parameter.name == name:
            return True
    return False


@dataclass
class _GraphTokenCacheEntry:
    token: str | None = None
    expiry: datetime | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_GRAPH_TOKEN_CACHE: dict[str, _GraphTokenCacheEntry] = {}


class GraphAccessTokenProvider:
    """Acquire and cache Microsoft Graph client-credential access tokens."""

    def __init__(self, settings: Settings):
        require_external_directory(settings)
        self._settings = settings

    async def get_access_token(self) -> str:
        tenant_id = self._settings.entra_tenant_id
        client_id = self._settings.entra_client_id
        if not tenant_id or not client_id:
            raise GraphCredentialError(
                "Graph credentials are not configured "
                "(ENTRA_TENANT_ID, ENTRA_CLIENT_ID, and an Entra Graph credential)."
            )

        if self._settings.entra_certificate_credential_error:
            raise GraphCredentialError(self._settings.entra_certificate_credential_error)

        credential = self._settings.entra_confidential_credential
        if credential is None:
            raise GraphCredentialError(
                "Graph credentials are not configured "
                "(ENTRA_TENANT_ID, ENTRA_CLIENT_ID, and an Entra Graph credential)."
            )

        cache_key = self.build_token_cache_key(
            tenant_id=tenant_id,
            client_id=client_id,
            credential=credential,
            credential_fingerprint=self._settings.entra_credential_fingerprint,
        )
        cache_entry = _GRAPH_TOKEN_CACHE.setdefault(cache_key, _GraphTokenCacheEntry())
        now = utc_now()
        if cache_entry.token and cache_entry.expiry and now < cache_entry.expiry - timedelta(seconds=60):
            return cache_entry.token

        token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
        try:
            await guard_resolved_outbound_url(
                url=token_url,
                settings=self._settings,
                allowed_hosts=_MSAL_ALLOWED_HOSTS,
            )
        except OutboundRequestError as exc:
            raise GraphProviderUnavailableError(str(exc)) from exc

        async with cache_entry.lock:
            now = utc_now()
            if cache_entry.token and cache_entry.expiry and now < cache_entry.expiry - timedelta(seconds=60):
                return cache_entry.token

            payload = await self._acquire_graph_token_with_msal(
                tenant_id=tenant_id,
                client_id=client_id,
                credential=credential,
            )
            access_token = payload.get("access_token")
            expires_in = payload.get("expires_in")
            if not isinstance(access_token, str) or not access_token:
                raise GraphProviderUnavailableError("Graph token response missing access_token")

            lifetime = (
                int(expires_in) if isinstance(expires_in, (int, float, str)) and str(expires_in).isdigit() else 3600
            )
            expiry = now + timedelta(seconds=max(lifetime, 60))
            cache_entry.token = access_token
            cache_entry.expiry = expiry
            return access_token

    async def _acquire_graph_token_with_msal(
        self,
        *,
        tenant_id: str,
        client_id: str,
        credential: EntraConfidentialCredential,
    ) -> dict[str, Any]:
        try:
            msal = importlib.import_module("msal")
        except ModuleNotFoundError as exc:
            raise GraphDependencyError("MSAL Python is not installed; cannot acquire Graph token.") from exc

        authority = f"https://login.microsoftonline.com/{tenant_id}"
        client_credential: str | dict[str, str]
        if credential.mode == "certificate":
            if not credential.client_certificate_private_key or not credential.client_certificate_thumbprint:
                raise GraphCredentialError("Graph certificate credential is incomplete")
            client_credential = {
                "private_key": credential.client_certificate_private_key,
                "thumbprint": credential.client_certificate_thumbprint,
            }
        else:
            if not credential.client_secret:
                raise GraphCredentialError("Graph client secret credential is missing")
            client_credential = credential.client_secret

        confidential_client_application = getattr(msal, "ConfidentialClientApplication")
        timeout_seconds = max(float(self._settings.graph_timeout_seconds or 10.0), 1.0)
        overall_timeout = max(timeout_seconds * 2.0, timeout_seconds + 5.0)
        http_client = _build_msal_http_client(self._settings)
        app_kwargs: dict[str, Any] = {
            "client_id": client_id,
            "authority": authority,
            "client_credential": client_credential,
        }
        if _supports_kwarg(confidential_client_application, "http_client"):
            app_kwargs["http_client"] = http_client
        if _supports_kwarg(confidential_client_application, "timeout"):
            app_kwargs["timeout"] = http_client.default_timeout

        def _acquire_sync() -> Any:
            try:
                try:
                    app = confidential_client_application(**app_kwargs)
                except (TypeError, ValueError) as exc:
                    raise GraphCredentialError(f"Failed to configure Graph credentials: {exc}") from exc
                return app.acquire_token_for_client(scopes=[_GRAPH_SCOPE])
            finally:
                http_client.close()

        try:
            result = await asyncio.wait_for(self._run_in_thread(_acquire_sync), timeout=overall_timeout)
        except GraphCredentialError:
            raise
        except TimeoutError as exc:
            raise GraphTransientError("Timed out acquiring Graph token") from exc
        except OutboundRequestError as exc:
            raise GraphProviderUnavailableError(str(exc)) from exc
        except OSError as exc:
            raise GraphTransientError(f"Transient Graph token acquisition failure: {exc}") from exc
        except Exception as exc:  # pragma: no cover - explicit third-party dependency boundary
            raise GraphTokenAcquisitionError(f"Failed to acquire Graph token: {exc}") from exc

        if not isinstance(result, dict):
            raise GraphTokenAcquisitionError("Graph token response is invalid")
        if "access_token" in result:
            return result

        detail = result.get("error_description") or result.get("error") or "unknown error"
        raise GraphTokenAcquisitionError(f"Failed to acquire Graph token: {detail}")

    async def _run_in_thread(self, fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    @staticmethod
    def build_token_cache_key(
        *,
        tenant_id: str,
        client_id: str,
        credential: EntraConfidentialCredential,
        credential_fingerprint: str | None = None,
    ) -> str:
        fingerprint = hashlib.sha256()
        fingerprint.update(tenant_id.encode("utf-8"))
        fingerprint.update(b"\0")
        fingerprint.update(client_id.encode("utf-8"))
        fingerprint.update(b"\0")
        fingerprint.update(credential.mode.encode("utf-8"))
        fingerprint.update(b"\0")
        fingerprint.update((credential_fingerprint or "").encode("utf-8"))
        if credential.client_certificate_thumbprint:
            fingerprint.update(b"\0")
            fingerprint.update(credential.client_certificate_thumbprint.encode("utf-8"))
        return fingerprint.hexdigest()


def reset_graph_token_cache_for_tests() -> None:
    _GRAPH_TOKEN_CACHE.clear()
