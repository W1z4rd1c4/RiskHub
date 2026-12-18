from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlparse

from app.core.config import Settings
from app.core.email import normalize_email
from app.core.external_identity_policy import require_external_directory
from app.schemas.directory import DirectoryUserRead
from app.services._directory_identity import normalize_directory_user_read
from app.services._graph_directory.auth import GraphAccessTokenProvider, reset_graph_token_cache_for_tests
from app.services._graph_directory.errors import (
    GraphDirectoryProviderError,
    GraphProviderUnavailableError,
    GraphUserNotFoundError,
)
from app.services._graph_directory.transport import GraphApiTransport

__all__ = [
    "GraphDirectoryService",
    "GraphDirectoryProviderError",
    "GraphProviderUnavailableError",
    "GraphUserNotFoundError",
    "reset_graph_token_cache_for_tests",
]

_SAFE_GRAPH_OID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._:@-]{0,254}$")
_MAX_GRAPH_SEARCH_PAGES = 20


class GraphDirectoryService:
    """Microsoft Graph directory client using client-credentials flow."""

    def __init__(self, settings: Settings):
        require_external_directory(settings)
        self._settings = settings
        self._token_provider = GraphAccessTokenProvider(settings)
        self._transport = GraphApiTransport(settings, self._token_provider)

    async def __aenter__(self) -> GraphDirectoryService:
        await self._transport.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self._transport.__aexit__(exc_type, exc, tb)

    async def aclose(self) -> None:
        await self._transport.aclose()

    @property
    def source_name(self) -> str:
        return "graph"

    def _user_select_fields(self) -> str:
        fields = ["id", "displayName", "mail", "userPrincipalName", "department", "jobTitle", "accountEnabled"]
        business_role_field = self._settings.entra_business_role_graph_field
        if business_role_field:
            fields.append(business_role_field)
        return ",".join(fields)

    @staticmethod
    def _extract_next_link_path(next_link: str) -> str | None:
        raw = next_link.strip()
        if not raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
            return None
        try:
            parsed = urlparse(raw)
            port = parsed.port
        except ValueError:
            return None
        if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() != "graph.microsoft.com":
            return None
        if port not in (None, 443) or parsed.username is not None or parsed.password is not None:
            return None
        if ".." in parsed.path or "\\" in parsed.path or parsed.path != "/v1.0/users":
            return None
        relative_path = parsed.path[len("/v1.0") :]
        return f"{relative_path}?{parsed.query}" if parsed.query else relative_path

    async def search_users(self, *, query: str, limit: int = 25, skip: int = 0) -> list[DirectoryUserRead]:
        q = query.strip()
        if not q:
            return []
        safe_limit = max(1, min(limit, 50))
        safe_skip = max(skip, 0)
        safe_q = q.replace("'", "''")
        target_count = safe_skip + safe_limit
        # Microsoft Graph GET /v1.0/users rejects $skip; paginate via $top and @odata.nextLink.
        params: dict[str, str] | None = {
            "$select": self._user_select_fields(),
            "$filter": (
                f"startswith(displayName,'{safe_q}')"
                f" or startswith(mail,'{safe_q}')"
                f" or startswith(userPrincipalName,'{safe_q}')"
            ),
            "$top": str(min(target_count, 999)),
        }
        collected: list[DirectoryUserRead] = []
        next_path: str | None = "/users"
        seen_next_paths: set[str] = {"/users"}
        for _ in range(_MAX_GRAPH_SEARCH_PAGES):
            if next_path is None:
                break
            payload = await self._graph_get(next_path, params=params)
            params = None
            items = payload.get("value", [])
            if not isinstance(items, list):
                break
            collected.extend(self._to_directory_user(row) for row in items if isinstance(row, dict))
            if len(collected) >= target_count:
                break
            raw_next_link = payload.get("@odata.nextLink")
            if not isinstance(raw_next_link, str) or not raw_next_link.strip():
                break
            candidate_next = self._extract_next_link_path(raw_next_link)
            if candidate_next is None or candidate_next in seen_next_paths:
                break
            seen_next_paths.add(candidate_next)
            next_path = candidate_next
        return collected[safe_skip : safe_skip + safe_limit]

    async def get_user(self, external_id: str) -> DirectoryUserRead:
        oid = external_id.strip()
        if not oid:
            raise GraphUserNotFoundError("Missing directory object id")
        if ".." in oid or not _SAFE_GRAPH_OID_RE.fullmatch(oid):
            raise GraphDirectoryProviderError("Invalid directory object identifier")
        payload = await self._graph_get(
            f"/users/{quote(oid, safe='')}",
            params={"$select": self._user_select_fields()},
            not_found_is_error=True,
        )
        return self._to_directory_user(payload)

    async def find_user_by_login_identifier(self, identifier: str) -> list[DirectoryUserRead]:
        normalized = normalize_email(identifier)
        if normalized is None:
            return []
        safe_identifier = normalized.replace("'", "''")
        params = {
            "$select": self._user_select_fields(),
            "$filter": f"mail eq '{safe_identifier}' or userPrincipalName eq '{safe_identifier}'",
            "$top": "5",
        }
        payload = await self._graph_get("/users", params=params)
        items = payload.get("value", [])
        if not isinstance(items, list):
            return []
        matches = [self._to_directory_user(row) for row in items if isinstance(row, dict)]
        return [
            row
            for row in matches
            if normalize_email(row.email) == normalized or normalize_email(row.user_principal_name) == normalized
        ]

    async def _graph_get(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        not_found_is_error: bool = False,
    ) -> dict[str, Any]:
        return await self._transport.get(path, params=params, not_found_is_error=not_found_is_error)

    async def _get_access_token(self) -> str:
        return await self._token_provider.get_access_token()

    def _to_directory_user(self, payload: dict[str, Any]) -> DirectoryUserRead:
        oid = payload.get("id")
        if not isinstance(oid, str) or not oid:
            raise GraphDirectoryProviderError("Graph user payload missing id")

        return normalize_directory_user_read(
            external_id=oid,
            display_name=payload.get("displayName"),
            email=payload.get("mail"),
            user_principal_name=payload.get("userPrincipalName"),
            department=payload.get("department"),
            job_title=payload.get("jobTitle"),
            business_role=payload.get(self._settings.entra_business_role_graph_field or ""),
            account_enabled=payload.get("accountEnabled"),
            source="graph",
            exception_factory=GraphDirectoryProviderError,
        )


def __reset_graph_token_cache_for_tests() -> None:
    reset_graph_token_cache_for_tests()
