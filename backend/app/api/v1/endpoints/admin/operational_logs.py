from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_db
from app.models import User
from app.models.activity_log import ActivityAction, ActivityLog
from app.schemas.admin import TechnicalLogEntry

from ._deps import require_platform_admin

router = APIRouter()


@router.get("/logs", response_model=list[TechnicalLogEntry])
async def get_technical_logs(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
    event_type: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[TechnicalLogEntry]:
    """
    Get technical/security logs from activity log.
    Admin only.
    """
    resolved_action: ActivityAction | None = None
    if event_type is not None and event_type.strip():
        normalized_action = event_type.strip()
        try:
            resolved_action = ActivityAction(normalized_action.lower())
        except ValueError:
            try:
                resolved_action = ActivityAction[normalized_action.upper()]
            except KeyError as exc:
                allowed_actions = ", ".join(action.value for action in ActivityAction)
                raise HTTPException(
                    status_code=422,
                    detail=f"Invalid event_type '{event_type}'. Allowed values: {allowed_actions}",
                ) from exc

    query = (
        select(ActivityLog)
        .options(selectinload(ActivityLog.actor))
        .order_by(ActivityLog.created_at.desc())
        .limit(limit)
    )

    if resolved_action is not None:
        query = query.where(ActivityLog.action == resolved_action)

    result = await db.execute(query)
    logs = result.scalars().all()

    entries: list[TechnicalLogEntry] = []
    for log in logs:
        action_value = log.action.value if isinstance(log.action, ActivityAction) else str(log.action)
        entries.append(
            TechnicalLogEntry(
                id=log.id,
                timestamp=log.created_at.isoformat(),
                level="INFO" if action_value not in {"failed_login", "error"} else "WARNING",
                event_type=action_value,
                user_name=log.actor.name if log.actor else None,
                user_email=log.actor.email if log.actor else None,
                entity_type=log.entity_type,
                description=log.description,
            )
        )
    return entries
