"""Delegated installation actions can only narrow an existing installation."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models import User
from app.models.plugin import PluginConnection, PluginPolicy
from app.models.role import RoleType

from .binding import Unavailable
from .interactive import Invocation
from .managed import Review, pick, selection, view
from .reads import available_reads, check_limits
from .records import Target
from .steps import Step

DISABLE = "admin.configure_ai_integration"
RESTRICT = "admin.restrict_ai_access"
REVOKE = "admin.disconnect_ai_connection"
CONNECTIONS = "admin.get_ai_connections"
TERMINAL = {DISABLE, RESTRICT}
ACTIONS = {*TERMINAL, REVOKE}


async def connection(db: AsyncSession, context: Invocation, actor: User, target: Target) -> dict:
    if actor.role.name != RoleType.ADMIN:
        raise Unavailable
    check_limits(context, available_reads()[CONNECTIONS])
    uid = target.parameters["value"]
    link = await db.get(PluginConnection, uid, populate_existing=True)
    if not link or not link.generation:
        raise Unavailable
    offset = await db.scalar(
        select(func.count())
        .select_from(PluginConnection)
        .where(
            PluginConnection.generation > 0,
            or_(
                PluginConnection.created_at > link.created_at,
                and_(PluginConnection.created_at == link.created_at, PluginConnection.id < uid),
            ),
        )
    )
    visible = await view(db, context, actor, Target(CONNECTIONS, {"offset": offset}))
    current = pick(visible, "connection", uid)
    return {
        key: current[key] for key in ("connection", "reference", "account", "email", "active", "created_at", "surface")
    }


async def prepare(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    if actor.role.name != RoleType.ADMIN:
        raise Unavailable
    if step.operation == REVOKE:
        uid = step.parameters["connection_id"]
        try:
            if str(UUID(uid)) != uid or uid == context.link.id:
                raise Unavailable
        except ValueError as exc:
            raise Unavailable from exc
        target = selection(CONNECTIONS, "connection", uid)
        before = await connection(db, context, actor, target)
        if not before["active"]:
            raise Unavailable
        label = " · ".join((before["account"], before["email"], before["reference"]))
        return Review(target, label, before)
    if not isinstance(step.values, dict):
        raise Unavailable
    # Tool calls normally take a shared lock on installation policy. Do
    # not block upgrading two concurrent readers that both want to write.
    try:
        policy = await db.get(PluginPolicy, 1, with_for_update={"nowait": True}, populate_existing=True)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "55P03":
            raise
        raise Unavailable from exc
    if not policy or policy.revision != step.values["revision"] or policy.epoch != context.policy.epoch:
        raise Unavailable
    if step.operation == DISABLE:
        if step.values.get("action") != "disable":
            raise Unavailable
        target = Target("admin.get_ai_integration", {})
    else:
        blocked = step.values["blocked"]
        if not set(policy.blocked) < set(blocked):
            raise Unavailable
        target = Target("admin.get_ai_limits", {})
    current = await view(db, context, actor, target)
    active = list(
        await db.scalars(
            select(PluginConnection.id)
            .where(
                PluginConnection.epoch == policy.epoch,
                PluginConnection.revoked_at.is_(None),
                PluginConnection.generation > 0,
                PluginConnection.expires_at > utc_now(),
            )
            .order_by(PluginConnection.id)
        )
    )
    return Review(target, context.registration.workspace, current, {"links": active})


def changes(step: Step, review: Review, current: dict) -> dict:
    if step.operation == REVOKE:
        if current["active"] or current["connection"] != review.before["connection"]:
            raise Unavailable
        return {"connection_active": {"before": True, "after": False}}
    if current["revision"] != review.before["revision"] + 1:
        raise Unavailable
    count = len(review.versions["links"])
    if step.operation == DISABLE:
        if current["enabled"] or current["state"] != "disabled":
            raise Unavailable
        return {
            "integration_enabled": {"before": True, "after": False},
            "connected_applications": {"before": count, "after": 0},
        }
    if not set(review.before["blocked"]) < set(current["blocked"]):
        raise Unavailable
    return {
        "blocked": {"before": review.before["blocked"], "after": current["blocked"]},
        "connections_affected": {"before": None, "after": count},
    }
