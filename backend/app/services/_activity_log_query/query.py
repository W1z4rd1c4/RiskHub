from __future__ import annotations

from datetime import timedelta

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.core.exceptions import ValidationError
from app.models import ActivityLog, User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.schemas.activity_log import ActivityLogActorLookup, ActivityLogListResponse

from .criteria import ActivityLogQueryCriteria
from .policy import activity_log_department_scope
from .projection import build_activity_log_response, build_empty_activity_log_response


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _resolve_activity_action(raw: str) -> ActivityAction:
    normalized = raw.strip()
    try:
        return ActivityAction(normalized.lower())
    except ValueError:
        pass
    try:
        return ActivityAction[normalized.upper()]
    except KeyError as exc:
        allowed = ", ".join(item.value for item in ActivityAction)
        raise ValidationError(
            f"Invalid action '{raw}'. Allowed values: {allowed}",
            status_code=422,
        ) from exc


def _resolve_activity_entity_type(raw: str) -> ActivityEntityType:
    normalized = raw.strip()
    try:
        return ActivityEntityType(normalized.lower())
    except ValueError:
        pass
    try:
        return ActivityEntityType[normalized.upper()]
    except KeyError as exc:
        allowed = ", ".join(item.value for item in ActivityEntityType)
        raise ValidationError(
            f"Invalid entity_type '{raw}'. Allowed values: {allowed}",
            status_code=422,
        ) from exc


async def list_activity_log_entries(
    *,
    db: AsyncSession,
    current_user: User,
    criteria: ActivityLogQueryCriteria,
) -> ActivityLogListResponse:
    resolved_entity_types: list[ActivityEntityType] | None = None
    if criteria.entity_type:
        non_blank_types = [value for value in criteria.entity_type if value.strip()]
        if non_blank_types:
            resolved_entity_types = [_resolve_activity_entity_type(value) for value in non_blank_types]

    resolved_action: ActivityAction | None = None
    if criteria.action is not None and criteria.action.strip():
        resolved_action = _resolve_activity_action(criteria.action)

    query = select(ActivityLog)
    dept_ids = activity_log_department_scope(current_user)
    if dept_ids is not None:
        if not dept_ids:
            return build_empty_activity_log_response(
                skip=criteria.skip,
                limit=criteria.limit,
                current_user=current_user,
            )
        query = query.where(ActivityLog.department_id.in_(dept_ids))

    if resolved_entity_types:
        query = query.where(ActivityLog.entity_type.in_(resolved_entity_types))
    if criteria.entity_id:
        query = query.where(ActivityLog.entity_id == criteria.entity_id)
    if criteria.actor_id:
        query = query.where(ActivityLog.actor_id == criteria.actor_id)
    if criteria.department_id:
        query = query.where(ActivityLog.department_id == criteria.department_id)
    if resolved_action is not None:
        query = query.where(ActivityLog.action == resolved_action)

    date_from = criteria.date_from
    date_to = criteria.date_to
    if criteria.search:
        if not date_from and not date_to:
            date_from = utc_now() - timedelta(days=90)
        pattern = f"%{_escape_like(criteria.search)}%"
        query = query.where(
            or_(
                ActivityLog.description.ilike(pattern, escape="\\"),
                ActivityLog.entity_name.ilike(pattern, escape="\\"),
                ActivityLog.actor_name.ilike(pattern, escape="\\"),
                cast(ActivityLog.changes, String).ilike(pattern, escape="\\"),
            )
        )
    if date_from:
        query = query.where(ActivityLog.created_at >= date_from)
    if date_to:
        query = query.where(ActivityLog.created_at <= date_to)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    result = await db.execute(query.order_by(ActivityLog.created_at.desc()).offset(criteria.skip).limit(criteria.limit))
    return build_activity_log_response(
        entries=list(result.scalars().all()),
        total=total,
        skip=criteria.skip,
        limit=criteria.limit,
        current_user=current_user,
    )


def list_activity_log_entity_types() -> list[str]:
    return [entity_type.value for entity_type in ActivityEntityType]


def list_activity_log_actions() -> list[str]:
    return [action.value for action in ActivityAction]


async def list_activity_log_actors(
    *,
    db: AsyncSession,
    current_user: User,
    q: str | None,
    department_id: int | None,
    limit: int,
) -> list[ActivityLogActorLookup]:
    """List distinct actors represented in activity rows visible to the caller."""
    query = select(
        ActivityLog.actor_id.label("id"),
        func.min(ActivityLog.actor_name).label("name"),
    ).where(ActivityLog.actor_id.is_not(None))

    dept_ids = activity_log_department_scope(current_user)
    if dept_ids is not None:
        if not dept_ids:
            return []
        query = query.where(ActivityLog.department_id.in_(dept_ids))
    if department_id is not None:
        query = query.where(ActivityLog.department_id == department_id)
    if q:
        query = query.where(ActivityLog.actor_name.ilike(f"%{_escape_like(q)}%", escape="\\"))

    result = await db.execute(
        query.group_by(ActivityLog.actor_id)
        .order_by(func.min(ActivityLog.actor_name).asc(), ActivityLog.actor_id.asc())
        .limit(limit)
    )
    return [ActivityLogActorLookup.model_validate(row) for row in result.mappings().all()]
