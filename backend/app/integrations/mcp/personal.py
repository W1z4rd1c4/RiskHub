"""Private settings and inbox selections under the current account and visibility clause."""

from __future__ import annotations

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification, User
from app.services.notification_visibility import visible_notification_clause

from .binding import Unavailable
from .records import Target
from .steps import Step

INBOX = "notifications.list_notifications"
ALL = "notifications.mark_all_as_read"
READ = "notifications.mark_as_read"
UNREAD = "notifications.mark_as_unread"
REMIND = "notifications.trigger_kri_deadline_check"
PREFERENCES = {
    "preferences.update_preferences": "preferences.get_preferences",
    "notifications.put_notification_preferences": "notifications.get_notification_preferences",
}
TARGETS = {*PREFERENCES.values(), INBOX, "notifications.get_unread_count"}


def primary(step: Step) -> Target | None:
    if step.operation in PREFERENCES:
        return Target(PREFERENCES[step.operation], {})
    if step.operation in {READ, UNREAD, ALL}:
        return Target(INBOX, step.parameters)
    if step.operation == REMIND:
        return Target("notifications.get_unread_count", {})
    return None


async def selection(db: AsyncSession, actor: User, target: Target) -> dict:
    # IDs never replace the web visibility predicate. Bind the exact unread set
    # to the review even when the unread count stays the same.
    key = target.parameters.get("notification_id")
    visible = await visible_notification_clause(db, actor)
    stmt = select(Notification).where(visible)
    if key is None:
        stmt = stmt.where(Notification.is_read.is_(False))
    else:
        stmt = stmt.where(Notification.id == key)
    items = list(
        await db.scalars(stmt.order_by(Notification.id).with_for_update().execution_options(populate_existing=True))
    )
    if key is not None and not items:
        raise Unavailable
    selected = [
        (item.id, item.type.value, item.title, item.created_at, item.resource_type, item.resource_id, item.is_read)
        for item in items
    ]
    if key is not None:
        return {"title": items[0].title, "is_read": items[0].is_read, "selected": jsonable_encoder(selected)}
    db.info["reviewed_inbox"] = {row.id for row in items}
    return {"selected": jsonable_encoder(selected), "unread_count": len(items)}


def describe(step: Step, before: dict, after: dict) -> dict:
    if step.operation in {READ, UNREAD}:
        value = step.operation == READ
        if before["is_read"] == value:
            raise Unavailable
        return {"is_read": {"before": before["is_read"], "after": value}}
    if step.operation == ALL:
        if before["unread_count"] == 0:
            raise Unavailable
        return {
            "unread_count": {"before": before["unread_count"], "after": 0},
            "mark_as_read": {"before": None, "after": [row[2] for row in before["selected"]]},
        }
    if step.operation == REMIND:
        results = after.get("results")
        if not isinstance(results, dict) or results.get("errors"):
            raise Unavailable
        return {"deadline_check": {"before": None, "after": results}}
    if not isinstance(step.values, dict):
        raise Unavailable
    delta = {
        k: {"before": before.get(k), "after": after[k]} for k in step.values if k in after and before.get(k) != after[k]
    }
    if not delta:
        raise Unavailable
    return delta
