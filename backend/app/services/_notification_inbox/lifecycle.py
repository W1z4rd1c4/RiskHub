from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.notification import Notification
from app.schemas.notification import (
    NotificationPreferences,
    NotificationPreferencesUpdate,
    NotificationRead,
    NotificationTypeEnum,
)
from app.services.notification_visibility import (
    count_visible_unread_notifications,
    paginate_visible_notifications,
    visible_notification_clause,
)
from app.services.transaction_boundary import commit_service_boundary


@dataclass(frozen=True)
class NotificationInboxOptions:
    actor: User
    unread_only: bool
    offset: int
    limit: int


@dataclass(frozen=True)
class NotificationInboxPage:
    items: list[NotificationRead]
    total: int
    unread_count: int
    offset: int
    limit: int


@dataclass(frozen=True)
class NotificationReadOutcome:
    notification_id: int | None
    unread_count: int | None = None


@dataclass(frozen=True)
class NotificationPreferenceOutcome:
    preferences: NotificationPreferences


def _build_notification_read(notification: Notification) -> NotificationRead:
    return NotificationRead(
        id=notification.id,
        type=NotificationTypeEnum(notification.type.value),
        title=notification.title,
        message=notification.message,
        resource_type=notification.resource_type,
        resource_id=notification.resource_id,
        is_read=notification.is_read,
        created_at=notification.created_at,
        expires_at=notification.expires_at,
    )


async def list_notification_inbox(
    db: AsyncSession,
    options: NotificationInboxOptions,
) -> NotificationInboxPage:
    notifications, total, unread_count = await paginate_visible_notifications(
        db,
        options.actor,
        skip=options.offset,
        limit=options.limit,
        unread_only=options.unread_only,
    )
    return NotificationInboxPage(
        items=[_build_notification_read(notification) for notification in notifications],
        total=total,
        unread_count=unread_count,
        offset=options.offset,
        limit=options.limit,
    )


async def count_notification_inbox_unread(db: AsyncSession, actor: User) -> int:
    return await count_visible_unread_notifications(db, actor)


def read_notification_preferences(actor: User) -> NotificationPreferenceOutcome:
    prefs = actor.notification_preferences or {}
    defaults = NotificationPreferences()
    return NotificationPreferenceOutcome(
        preferences=NotificationPreferences(**{**defaults.model_dump(), **prefs})
    )


async def update_notification_preferences(
    db: AsyncSession,
    *,
    actor: User,
    preferences: NotificationPreferencesUpdate,
) -> NotificationPreferenceOutcome:
    existing = actor.notification_preferences or {}
    updates = {key: value for key, value in preferences.model_dump().items() if value is not None}
    new_prefs = {**existing, **updates}

    actor.notification_preferences = new_prefs
    await commit_service_boundary(db, boundary="notification_preferences.update")

    defaults = NotificationPreferences()
    return NotificationPreferenceOutcome(
        preferences=NotificationPreferences(**{**defaults.model_dump(), **new_prefs})
    )


async def mark_notification_read(
    db: AsyncSession,
    *,
    notification_id: int,
    actor: User,
) -> NotificationReadOutcome:
    visibility_clause = await visible_notification_clause(db, actor)
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            visibility_clause,
        )
    )
    notification = result.scalar_one_or_none()

    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")

    notification.is_read = True
    await commit_service_boundary(db, boundary="notification_inbox.mark_read")
    unread_count = await count_visible_unread_notifications(db, actor)
    return NotificationReadOutcome(notification_id=notification.id, unread_count=unread_count)


async def mark_notification_unread(
    db: AsyncSession,
    *,
    notification_id: int,
    actor: User,
) -> NotificationReadOutcome:
    visibility_clause = await visible_notification_clause(db, actor)
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            visibility_clause,
        )
    )
    notification = result.scalar_one_or_none()

    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")

    notification.is_read = False
    await commit_service_boundary(db, boundary="notification_inbox.mark_unread")
    unread_count = await count_visible_unread_notifications(db, actor)
    return NotificationReadOutcome(notification_id=notification.id, unread_count=unread_count)


async def mark_all_notifications_read(db: AsyncSession, actor: User) -> NotificationReadOutcome:
    visibility_clause = await visible_notification_clause(db, actor)
    statement = update(Notification).where(visibility_clause, Notification.is_read.is_(False)).values(is_read=True)
    if "reviewed_inbox" in db.info:
        # The linked client's preview records an exact set. Return identifiers
        # only to the transaction owner so any concurrent arrival rolls back.
        result = await db.scalars(statement.returning(Notification.id))
        db.info["updated_inbox"] = set(result)
    else:
        await db.execute(statement)
    await commit_service_boundary(db, boundary="notification_inbox.mark_all_read")
    return NotificationReadOutcome(notification_id=None)
