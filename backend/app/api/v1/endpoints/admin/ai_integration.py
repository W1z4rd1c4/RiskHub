"""Platform administration for the private ChatGPT and Codex integration."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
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
