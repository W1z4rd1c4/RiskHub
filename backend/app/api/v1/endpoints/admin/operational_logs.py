from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_db
from app.models import User
from app.models.activity_log import ActivityAction, ActivityEntityType, ActivityLog
from app.schemas.admin import TechnicalLogEntry

from ._deps import require_platform_admin

router = APIRouter()

_PLATFORM_LOG_ENTITY_TYPES = (
    ActivityEntityType.USER,
    ActivityEntityType.ROLE,
    ActivityEntityType.CONFIG,
    ActivityEntityType.DEPARTMENT,
)
_WARNING_LOG_ACTIONS = (
    ActivityAction.FAILED_LOGIN,
    ActivityAction.FAILED_REFRESH,
)


@router.get("/logs", response_model=list[TechnicalLogEntry])
async def get_technical_logs(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
    event_type: ActivityAction | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
) -> list[TechnicalLogEntry]:
    """
    Get technical/security logs from activity log.
    Admin only. Restricted to platform/technical entity types.
    """
    query = (
        select(ActivityLog)
        .options(selectinload(ActivityLog.actor))
        .where(ActivityLog.entity_type.in_(_PLATFORM_LOG_ENTITY_TYPES))
        .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
        .limit(limit)
    )

    if event_type is not None:
        query = query.where(ActivityLog.action == event_type)

    result = await db.execute(query)
    logs = result.scalars().all()

    return [
        TechnicalLogEntry(
            id=log.id,
            timestamp=log.created_at.isoformat(),
            level="WARNING" if log.action in _WARNING_LOG_ACTIONS else "INFO",
            event_type=log.action,
            user_name=log.actor.name if log.actor else None,
            user_email=None,
            entity_type=log.entity_type,
            description=log.description,
        )
        for log in logs
    ]
