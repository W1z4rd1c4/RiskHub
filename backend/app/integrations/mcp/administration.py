"""Private integration controls. Platform operators see no underlying business evidence."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.models import User
from app.models.plugin import PluginConnection, PluginEvent, PluginPolicy
from app.services.plugin_access import limits_changed
from app.services.transaction_boundary import commit_service_transaction

from .authority import LinkDenied, active, reference
from .catalog import operations
from .links import event
from .policy import PolicyConflict, active_registration

READ_ONLY = "data:read_only"
IDENTITY_ONLY = "data:identity_only"


def choices() -> list[str]:
    catalog = [op for op in operations() if op.mode in {"read", "change", "export"}]
    return [
        IDENTITY_ONLY,
        READ_ONLY,
        *sorted({f"module:{op.module}" for op in catalog}),
        *sorted(op.key for op in catalog),
    ]


class Limits(BaseModel):
    revision: int
    blocked: list[str]
    choices: list[str]


class LimitChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    blocked: list[str] = Field(max_length=512)


class ConnectionSummary(BaseModel):
    connection: UUID
    reference: str
    account: str
    email: str
    active: bool
    created_at: datetime
    last_used: datetime | None
    surface: str | None


class EventSummary(BaseModel):
    reference: str | None
    correlation: UUID
    occurred_at: datetime
    actor: str | None
    operation: str
    surface: str
    outcome: str


async def limits(db: AsyncSession) -> Limits:
    policy = await db.get(PluginPolicy, 1, populate_existing=True)
    return Limits(
        revision=policy.revision if policy else 0, blocked=policy.blocked if policy else [], choices=choices()
    )


async def configure_limits(db: AsyncSession, admin: User, change: LimitChange) -> Limits:
    policy = await db.get(PluginPolicy, 1, with_for_update=True, populate_existing=True)
    unique = set(change.blocked)
    if (
        len(unique) != len(change.blocked)
        or unique - set(choices())
        or change.revision != (policy.revision if policy else 0)
    ):
        raise PolicyConflict
    if unique == set(policy.blocked if policy else []):
        raise PolicyConflict
    if not policy:
        policy = PluginPolicy(enabled=True)
    policy.blocked = sorted(unique)
    db.add(policy)
    event(db, "integration.restrict", "applied", user_id=admin.id)
    try:
        await limits_changed(db, policy.blocked)
        await commit_service_transaction(db)
    except (IntegrityError, StaleDataError) as exc:
        raise PolicyConflict from exc
    return await limits(db)


async def connections(db: AsyncSession, settings: Settings, offset: int) -> list[ConnectionSummary]:
    ready = await active_registration(db, settings)
    rows = (
        await db.execute(
            select(PluginConnection, User.name, User.email)
            .join(User, PluginConnection.user_id == User.id)
            .where(PluginConnection.generation > 0)
            .order_by(PluginConnection.created_at.desc(), PluginConnection.id)
            .offset(offset)
            .limit(50)
        )
    ).all()
    return [
        ConnectionSummary(
            connection=UUID(link.id),
            reference=reference(link.id),
            account=name,
            email=email,
            active=bool(ready and active(link, *ready)),
            created_at=coerce_utc(link.created_at) or link.created_at,
            last_used=coerce_utc(link.last_used),
            surface=link.surface,
        )
        for link, name, email in rows
    ]


async def activity(db: AsyncSession, offset: int) -> list[EventSummary]:
    rows = (
        await db.execute(
            select(PluginEvent, User.name)
            .outerjoin(User, PluginEvent.user_id == User.id)
            .order_by(PluginEvent.occurred_at.desc(), PluginEvent.id.desc())
            .offset(offset)
            .limit(50)
        )
    ).all()
    # Do not expose record identifiers, business module names, payloads or notes.
    return [
        EventSummary(
            correlation=UUID(row.correlation),
            reference=reference(row.connection) if row.connection else None,
            occurred_at=coerce_utc(row.occurred_at) or row.occurred_at,
            actor=name,
            surface=row.surface,
            outcome=row.outcome,
            operation=row.operation if row.operation.startswith(("connection.", "integration.")) else "tools.call",
        )
        for row, name in rows
    ]


async def revoke(db: AsyncSession, admin: User, connection_id: UUID) -> None:
    link = await db.get(PluginConnection, str(connection_id), with_for_update=True, populate_existing=True)
    if not link or not link.generation:
        event(db, "connection.admin_disconnect", "denied", user_id=admin.id)
        await commit_service_transaction(db)
        raise LinkDenied
    if not link.revoked_at:
        link.revoked_at, link.revoked_reason = utc_now(), "admin_disconnect"
        audit = event(db, "connection.admin_disconnect", "revoked", user_id=admin.id)
        audit.connection = link.id
        await commit_service_transaction(db)
