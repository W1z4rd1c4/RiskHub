"""Preserve expensive read budgets when dispatching without public HTTP middleware."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.middleware.rate_limit.policy import get_limit_for_path, resolve_rate_limit_rules
from app.models.plugin import PluginEvent

from .binding import Unavailable
from .interactive import Invocation
from .links import event


async def reserve(db: AsyncSession, context: Invocation, family: Literal["reports", "ict-register/dq"]) -> None:
    # Serialize per-user budget accounting across concurrent clients and links
    # without taking a pre-dispatch User row lock. An audit row also charges an
    # expensive attempt that ultimately fails.
    name = "budget." + ("exports" if family == "reports" else "data_quality")
    limit, seconds = get_limit_for_path(resolve_rate_limit_rules(context.settings), "/api/v1/" + family)
    if limit <= 0 or seconds <= 0:
        raise Unavailable
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('riskhub.mcp.usage'), :user_id)"),
            {"user_id": context.actor.id},
        )
    exhausted = await db.scalar(
        select(PluginEvent.id)
        .where(
            PluginEvent.user_id == context.actor.id,
            PluginEvent.operation == name,
            PluginEvent.occurred_at > utc_now() - timedelta(seconds=seconds),
        )
        .offset(limit - 1)
        .limit(1)
    )
    if exhausted is not None:
        raise Unavailable
    event(db, name, "reserved", context.link, surface=context.surface)
    await db.flush()
