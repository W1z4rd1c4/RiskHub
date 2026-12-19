from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import coerce_utc
from app.models.notification import Notification, NotificationType

DEADLINE_DEDUPE_JITTER_BUFFER = timedelta(minutes=15)


async def has_recent_deadline_notification(
    db: AsyncSession,
    *,
    resource_type: str,
    resource_id: int,
    notification_type: NotificationType,
    lookback_days: int,
    now: datetime,
    not_before: datetime | None = None,
    message_contains: str | None = None,
    user_id: int | None = None,
) -> bool:
    now_utc = coerce_utc(now)
    if now_utc is None:
        raise ValueError("now is required")
    lookback_delta = timedelta(days=lookback_days)
    if lookback_days > 0:
        lookback_delta = max(timedelta(0), lookback_delta - DEADLINE_DEDUPE_JITTER_BUFFER)
    cutoff_date = now_utc - lookback_delta
    if not_before is not None:
        not_before_utc = coerce_utc(not_before)
        if not_before_utc is not None and not_before_utc > cutoff_date:
            cutoff_date = not_before_utc
    conditions = [
        Notification.resource_type == resource_type,
        Notification.resource_id == resource_id,
        Notification.type == notification_type,
        Notification.created_at >= cutoff_date,
    ]
    if user_id is not None:
        conditions.append(Notification.user_id == user_id)
    stmt = select(Notification.id).where(and_(*conditions)).limit(1)
    if message_contains is not None:
        stmt = stmt.where(Notification.message.contains(message_contains))
    existing = (await db.execute(stmt)).scalar_one_or_none()
    return existing is not None
