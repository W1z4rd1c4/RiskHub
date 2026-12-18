from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.external_identity_policy import require_external_directory
from app.core.outbound_guard import (
    OutboundRequestError,
    build_outbound_client,
    guard_outbound_url,
    guarded_get,
)
from app.services._graph_directory.auth import GraphAccessTokenProvider
from app.services._graph_directory.errors import (
    GraphDirectoryProviderError,
    GraphProviderUnavailableError,
    GraphUserNotFoundError,
)

_GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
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


class GraphApiTransport:
    """Minimal transport layer for Graph GET requests with optional client pooling."""

    def __init__(self, settings: Settings, token_provider: GraphAccessTokenProvider):
        require_external_directory(settings)
        self._settings = settings
        self._token_provider = token_provider
        self._pooled_client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> GraphApiTransport:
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

    async def _send_with_client(
        self,
        client: httpx.AsyncClient,
        *,
        url: str,
        headers: dict[str, str],
        params: dict[str, str] | None,
    ) -> httpx.Response:
        for attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
            try:
                response = await guarded_get(
                    client,
                    url=url,
                    settings=self._settings,
                    allowed_hosts=["graph.microsoft.com"],
                    headers=headers,
                    params=params,
                )
            except (httpx.HTTPError, OutboundRequestError) as exc:
                raise GraphProviderUnavailableError(f"Graph request failed: {exc}") from exc

            if response.status_code == 429:
                if attempt < _MAX_RATE_LIMIT_RETRIES:
                    delay = _parse_retry_after_seconds(response.headers.get("Retry-After"))
                    await asyncio.sleep(delay)
                    continue
                raise GraphProviderUnavailableError("Graph rate limit exceeded")
            return response
        raise GraphProviderUnavailableError("Graph rate limit exceeded")

    async def get(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        not_found_is_error: bool = False,
    ) -> dict[str, Any]:
        token = await self._token_provider.get_access_token()
        headers = {"Authorization": f"Bearer {token}"}
        url = f"{_GRAPH_BASE_URL}{path}"
        try:
            guard_outbound_url(url=url, settings=self._settings, allowed_hosts=["graph.microsoft.com"])
        except OutboundRequestError as exc:
            raise GraphProviderUnavailableError(str(exc)) from exc

        if self._pooled_client is not None:
            response = await self._send_with_client(
                self._pooled_client,
                url=url,
                headers=headers,
                params=params,
            )
        else:
            async with build_outbound_client(
                settings=self._settings,
                timeout_seconds=self._settings.graph_timeout_seconds,
            ) as client:
                response = await self._send_with_client(
                    client,
                    url=url,
                    headers=headers,
                    params=params,
                )

        if response.status_code == 404 and not_found_is_error:
            raise GraphUserNotFoundError("Directory user not found")
        if response.status_code in (401, 403):
            raise GraphProviderUnavailableError("Graph access denied")
        if response.status_code >= 500:
            raise GraphProviderUnavailableError("Graph service unavailable")
        if response.status_code >= 400:
            raise GraphDirectoryProviderError(f"Graph request failed ({response.status_code})")

        payload = response.json()
        if not isinstance(payload, dict):
            raise GraphDirectoryProviderError("Graph response payload is invalid")
        return payload
