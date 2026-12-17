"""Platform administration for the private ChatGPT and Codex integration."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.integrations.mcp import administration
from app.integrations.mcp.authority import LinkDenied
from app.integrations.mcp.policy import PolicyChange, PolicyConflict, Setup, change_policy, describe
from app.models import User

from ._deps import require_platform_admin

router = APIRouter()


@router.get("/ai-integration", response_model=Setup)
async def get_ai_integration(
    response: Response,
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Setup:
    response.headers["Cache-Control"] = "no-store"
    return await describe(db, settings)


@router.post("/ai-integration", response_model=Setup)
async def configure_ai_integration(
    change: PolicyChange,
    response: Response,
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Setup:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await change_policy(db, settings, admin, change)
    except PolicyConflict as error:
        raise HTTPException(status_code=409, detail="Reload the integration settings and try again.") from error


@router.get("/ai-integration/limits")
async def get_ai_limits(
    response: Response,
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> administration.Limits:
    response.headers["Cache-Control"] = "no-store"
    return await administration.limits(db)


@router.post("/ai-integration/limits")
async def restrict_ai_access(
    change: administration.LimitChange,
    response: Response,
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> administration.Limits:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await administration.configure_limits(db, admin, change)
    except PolicyConflict as exc:
        raise HTTPException(409, "Review the latest integration limits.") from exc


@router.get("/ai-integration/connections")
async def get_ai_connections(
    response: Response,
    offset: int = Query(0, ge=0),
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[administration.ConnectionSummary]:
    response.headers["Cache-Control"] = "no-store"
    return await administration.connections(db, settings, offset)


@router.get("/ai-integration/activity")
async def get_ai_activity(
    response: Response,
    offset: int = Query(0, ge=0),
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> list[administration.EventSummary]:
    response.headers["Cache-Control"] = "no-store"
    return await administration.activity(db, offset)


@router.post("/ai-integration/connections/{connection_id}/disconnect", status_code=204)
async def disconnect_ai_connection(
    connection_id: UUID,
    admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
) -> None:
    try:
        await administration.revoke(db, admin, connection_id)
    except LinkDenied as exc:
        raise HTTPException(404, "Connection unavailable.") from exc
