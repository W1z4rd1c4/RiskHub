import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.policy import PUBLIC_CONFIG_ALLOWLIST
from app.db.session import get_db
from app.models import RiskTypeConfig, User
from app.models.role import RoleType
from app.schemas.riskhub import PublicRiskTypeRead
from app.services._config.lookup import ConfigDefaults, get_config_entry

router = APIRouter()
_ALLOWLISTED_CACHE_CONTROL = "private, no-cache"
_NO_STORE_CACHE_CONTROL = "no-store"
_AUTH_VARY_HEADER = "Authorization, Cookie"


def _compute_etag(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()[:32]
    return f'"{digest}"'


def _normalize_etag(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith("W/"):
        cleaned = cleaned[2:].strip()
    return cleaned


def _if_none_match_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    target = _normalize_etag(etag)
    for raw_tag in if_none_match.split(","):
        candidate = raw_tag.strip()
        if not candidate:
            continue
        if candidate == "*" or _normalize_etag(candidate) == target:
            return True
    return False


@router.get("/public-config/{key}", response_model=None)
async def get_public_config(
    key: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any] | Response:
    """
    Get a single config value.
    Any authenticated user can read allowlisted config values only.
    CRO users can read any config value.
    """
    # CRO can read any key; non-CRO limited to allowlist
    is_cro = bool(current_user.role and current_user.role.name == RoleType.CRO)
    is_allowlisted = key in PUBLIC_CONFIG_ALLOWLIST

    if not is_cro and not is_allowlisted:
        raise HTTPException(status_code=403, detail=f"Config key '{key}' is not publicly accessible")

    entry = await get_config_entry(db, key)
    if entry is None and key == "total_assets_value":
        payload: dict[str, Any] = {
            "key": key,
            "value": ConfigDefaults.TOTAL_ASSETS_VALUE,
            "value_type": "int",
        }
    elif entry is None:
        raise HTTPException(status_code=404, detail=f"Config key '{key}' not found")
    else:
        typed_value, value_type = entry
        payload = {
            "key": key,
            "value": typed_value,
            "value_type": value_type,
        }

    # Never cache non-allowlisted CRO-only keys.
    if not is_allowlisted:
        response.headers["Cache-Control"] = _NO_STORE_CACHE_CONTROL
        response.headers["Vary"] = _AUTH_VARY_HEADER
        return payload

    etag = _compute_etag(payload)
    cache_headers = {
        "Cache-Control": _ALLOWLISTED_CACHE_CONTROL,
        "Vary": _AUTH_VARY_HEADER,
        "ETag": etag,
    }
    if _if_none_match_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=cache_headers)
    response.headers.update(cache_headers)
    return payload


@router.get("/public-risk-types", response_model=list[PublicRiskTypeRead])
async def list_public_risk_types(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PublicRiskTypeRead] | Response:
    """
    List active risk types for UI display.
    Any authenticated user can access this endpoint.
    Only returns active types with minimal fields (no admin metadata).
    """
    result = await db.execute(
        select(RiskTypeConfig)
        .where(RiskTypeConfig.is_active.is_(True))
        .order_by(RiskTypeConfig.sort_order, RiskTypeConfig.display_name)
    )
    types = result.scalars().all()

    items = [
        PublicRiskTypeRead(
            code=t.code,
            display_name=t.display_name,
            color=t.color,
            icon=t.icon,
            sort_order=t.sort_order,
        )
        for t in types
    ]
    etag = _compute_etag([item.model_dump() for item in items])
    cache_headers = {
        "Cache-Control": _ALLOWLISTED_CACHE_CONTROL,
        "Vary": _AUTH_VARY_HEADER,
        "ETag": etag,
    }
    if _if_none_match_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=cache_headers)
    response.headers.update(cache_headers)
    return items
