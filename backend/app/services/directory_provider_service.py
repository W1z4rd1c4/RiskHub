from __future__ import annotations

import asyncio
import re
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urljoin

import httpx

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.email import normalize_email
from app.core.external_identity_policy import require_external_directory
from app.core.outbound_guard import (
    OutboundRequestError,
    build_outbound_client,
    extract_host,
    guarded_get,
)
from app.schemas.directory import DirectoryUserRead
from app.services._directory_identity import normalize_directory_user_read
from app.services._graph_directory.service import (
    GraphDirectoryProviderError,
    GraphDirectoryService,
    GraphProviderUnavailableError,
    GraphUserNotFoundError,
)

_SAFE_DIRECTORY_OID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._:@-]{0,254}$")
_MAX_RATE_LIMIT_RETRIES = 2
_MAX_RETRY_AFTER_SECONDS = 10.0


def _parse_retry_after_seconds(value: str | None) -> float:
    if not value:
        return 1.0
    stripped = value.strip()
    if not stripped:
        return 1.0
    try:
        parsed = float(stripped)
        if parsed >= 0:
            return min(parsed, _MAX_RETRY_AFTER_SECONDS)
    except ValueError:
        pass
    try:
        retry_dt = coerce_utc(parsedate_to_datetime(stripped))
        if retry_dt is not None:
            delay = (retry_dt - utc_now()).total_seconds()
            return max(0.0, min(delay, _MAX_RETRY_AFTER_SECONDS))
    except (TypeError, ValueError, OverflowError):
        pass
    return 1.0


class DirectoryProviderError(RuntimeError):
    """Base error for directory provider failures."""


class DirectoryProviderUnavailableError(DirectoryProviderError):
    """Raised when no usable directory provider is configured or reachable."""


class DirectoryUserNotFoundError(DirectoryProviderError):
    """Raised when a requested directory user does not exist."""


class _ADEmulatorDirectoryService:
    """Optional dev fallback provider backed by an AD emulator HTTP API."""

    def __init__(self, settings: Settings):
        require_external_directory(settings)
        self._settings = settings
        self._base_url = (settings.ad_emulator_base_url or "").rstrip("/")
        self._base_host = extract_host(self._base_url) if self._base_url else None
        self._pooled_client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> _ADEmulatorDirectoryService:
        if self._pooled_client is None:
            self._pooled_client = build_outbound_client(
                settings=self._settings,
                timeout_seconds=self._settings.graph_timeout_seconds,
            )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._pooled_client is not None:
            client = self._pooled_client
            self._pooled_client = None
            await client.aclose()

    @property
    def source_name(self) -> str:
        return "ad_emulator"

    async def search_users(self, *, query: str, limit: int = 25, skip: int = 0) -> list[DirectoryUserRead]:
        if not self._base_url:
            raise DirectoryProviderUnavailableError("AD emulator base URL is not configured")

        payload = await self._get_json(
            "/users/search",
            params={"q": query, "limit": str(max(1, min(limit, 50))), "skip": str(max(skip, 0))},
        )
        records = payload.get("users")
        if not isinstance(records, list):
            records = payload.get("value")
        if not isinstance(records, list):
            return []
        return [self._to_directory_user(row) for row in records if isinstance(row, dict)]

    async def get_user(self, external_id: str) -> DirectoryUserRead:
        if not self._base_url:
            raise DirectoryProviderUnavailableError("AD emulator base URL is not configured")
        oid = external_id.strip()
        if not oid:
            raise DirectoryUserNotFoundError("Directory user not found")
        if ".." in oid or not _SAFE_DIRECTORY_OID_RE.fullmatch(oid):
            raise DirectoryProviderError("Invalid directory object identifier")
        payload = await self._get_json(f"/users/{quote(oid, safe='')}", not_found_is_error=True)
        return self._to_directory_user(payload)

    async def find_user_by_login_identifier(self, identifier: str) -> list[DirectoryUserRead]:
        normalized = normalize_email(identifier)
        if normalized is None:
            return []
        matches = await self.search_users(query=normalized, limit=25, skip=0)
        return [
            row
            for row in matches
            if normalize_email(row.email) == normalized or normalize_email(row.user_principal_name) == normalized
        ]

    async def _send_with_client(
        self,
        client: httpx.AsyncClient,
        *,
        url: str,
        params: dict[str, str] | None,
        headers: dict[str, str],
    ) -> httpx.Response:
        for attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
            try:
                response = await guarded_get(
                    client,
                    url=url,
                    settings=self._settings,
                    allowed_hosts=([self._base_host] if self._base_host else None),
                    params=params,
                    headers=headers,
                )
            except (httpx.HTTPError, OutboundRequestError) as exc:
                raise DirectoryProviderUnavailableError(f"AD emulator request failed: {exc}") from exc

            if response.status_code == 429:
                if attempt < _MAX_RATE_LIMIT_RETRIES:
                    delay = _parse_retry_after_seconds(response.headers.get("Retry-After"))
                    await asyncio.sleep(delay)
                    continue
                raise DirectoryProviderUnavailableError("AD emulator rate limit exceeded")
            return response
        raise DirectoryProviderUnavailableError("AD emulator rate limit exceeded")

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        not_found_is_error: bool = False,
    ) -> dict[str, Any]:
        url = urljoin(f"{self._base_url}/", path.lstrip("/"))
        headers: dict[str, str] = {}
        if self._settings.ad_emulator_api_key:
            headers[self._settings.ad_emulator_api_key_header] = self._settings.ad_emulator_api_key
        if self._pooled_client is not None:
            response = await self._send_with_client(
                self._pooled_client,
                url=url,
                params=params,
                headers=headers,
            )
        else:
            async with build_outbound_client(
                settings=self._settings,
                timeout_seconds=self._settings.graph_timeout_seconds,
            ) as client:
                response = await self._send_with_client(
                    client,
                    url=url,
                    params=params,
                    headers=headers,
                )

        if response.status_code == 404 and not_found_is_error:
            raise DirectoryUserNotFoundError("Directory user not found")
        if response.status_code in (401, 403):
            raise DirectoryProviderUnavailableError("AD emulator access denied")
        if response.status_code >= 500:
            raise DirectoryProviderUnavailableError("AD emulator unavailable")
        if response.status_code >= 400:
            raise DirectoryProviderError(f"AD emulator request failed ({response.status_code})")

        payload: dict[str, Any] = response.json()
        return payload

    def _to_directory_user(self, payload: dict[str, Any]) -> DirectoryUserRead:
        oid = payload.get("external_id") or payload.get("id") or payload.get("oid")
        if not isinstance(oid, str) or not oid.strip():
            raise DirectoryProviderError("AD emulator payload missing user id")

        business_role_raw = None
        if self._settings.entra_business_role_enabled:
            business_role_raw = payload.get("business_role") or payload.get("businessRole")

        return normalize_directory_user_read(
            external_id=oid,
            display_name=payload.get("display_name") or payload.get("displayName"),
            email=payload.get("email") or payload.get("mail"),
            user_principal_name=payload.get("user_principal_name") or payload.get("userPrincipalName"),
            department=payload.get("department"),
            job_title=payload.get("job_title") or payload.get("jobTitle"),
            business_role=business_role_raw,
            account_enabled=payload.get("account_enabled"),
            source="ad_emulator",
            exception_factory=DirectoryProviderError,
        )


class DirectoryProviderService:
    """Provider-agnostic directory access facade."""

    def __init__(self, settings: Settings):
        require_external_directory(settings)
        self._settings = settings
        self._provider = self._build_provider(settings)

    async def __aenter__(self) -> DirectoryProviderService:
        await self._provider.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self._provider.__aexit__(exc_type, exc, tb)

    async def aclose(self) -> None:
        await self._provider.aclose()

    @property
    def provider_name(self) -> str:
        return self._provider.source_name

    async def search_users(self, *, query: str, limit: int = 25, skip: int = 0) -> list[DirectoryUserRead]:
        try:
            return await self._provider.search_users(query=query, limit=limit, skip=skip)
        except GraphProviderUnavailableError as exc:
            raise DirectoryProviderUnavailableError(str(exc)) from exc
        except GraphDirectoryProviderError as exc:
            raise DirectoryProviderError(str(exc)) from exc

    async def get_user(self, external_id: str) -> DirectoryUserRead:
        try:
            return await self._provider.get_user(external_id=external_id)
        except GraphUserNotFoundError as exc:
            raise DirectoryUserNotFoundError(str(exc)) from exc
        except GraphProviderUnavailableError as exc:
            raise DirectoryProviderUnavailableError(str(exc)) from exc
        except GraphDirectoryProviderError as exc:
            raise DirectoryProviderError(str(exc)) from exc

    async def find_user_by_login_identifier(self, identifier: str) -> list[DirectoryUserRead]:
        try:
            return await self._provider.find_user_by_login_identifier(identifier=identifier)
        except GraphProviderUnavailableError as exc:
            raise DirectoryProviderUnavailableError(str(exc)) from exc
        except GraphDirectoryProviderError as exc:
            raise DirectoryProviderError(str(exc)) from exc

    def _build_provider(self, settings: Settings) -> GraphDirectoryService | _ADEmulatorDirectoryService:
        auth_settings = settings.auth
        choice = auth_settings.directory_provider
        if choice == "graph":
            return GraphDirectoryService(settings)
        if choice == "ad_emulator":
            return _ADEmulatorDirectoryService(settings)

        # auto mode
        if settings.entra_certificate_credential_error:
            raise DirectoryProviderUnavailableError(settings.entra_certificate_credential_error)
        if (
            auth_settings.entra_tenant_id
            and auth_settings.entra_client_id
            and settings.entra_confidential_credential is not None
        ):
            return GraphDirectoryService(settings)
        if settings.ad_emulator_base_url:
            return _ADEmulatorDirectoryService(settings)

        raise DirectoryProviderUnavailableError(
            "No directory provider configured. Set an Entra Graph credential or AD_EMULATOR_BASE_URL for fallback."
        )
