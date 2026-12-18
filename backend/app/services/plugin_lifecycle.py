"""One revocation boundary for account security writers. Call while holding the User lock."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models import User
from app.models.plugin import PluginConnection, PluginEvent
from app.services.plugin_access import account_changed


async def invalidate_personal_links(
    db: AsyncSession,
    user: User,
    reason: str,
    now: datetime | None = None,
) -> None:
    if reason == "logout":
        return
    if (
        reason in {"identity_access_changed", "manager_deactivated"}
        and user.is_active
        and not (user.local_suspended or user.local_recovery_pending or user.restore_quarantined)
    ):
        await account_changed(db, user)
        return
    event = reason.split(":", 1)[0][:32]
    affected = await db.scalars(
        update(PluginConnection)
        .where(PluginConnection.user_id == user.id, PluginConnection.revoked_at.is_(None))
        .values(revoked_at=now or utc_now(), revoked_reason=event)
        .returning(PluginConnection.id)
    )
    for connection in affected:
        db.add(
            PluginEvent(
                user_id=user.id,
                connection=connection,
                surface="security",
                operation="connection.revoked",
                outcome=event,
            )
        )
