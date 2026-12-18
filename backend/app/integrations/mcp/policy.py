"""Installation state and explicit Platform Admin authorization of a private registration."""

from __future__ import annotations

from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import Settings
from app.models import InstallationIdentity, User
from app.models.plugin import PluginEvent, PluginPolicy
from app.services.transaction_boundary import commit_service_transaction

from .qualification import PLUGIN_VERSION
from .registration import Registration, assess


class PolicyConflict(Exception):
    """The admin must see the current registration and policy before updating it."""


class PolicyChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["enable", "disable", "approve"]
    revision: int = Field(ge=0)
    candidate: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Setup(BaseModel):
    enabled: bool
    revision: int
    state: Literal["disabled", "setup", "ready"]
    reason: str
    version: str
    workspace: str | None
    candidate: str | None
    checks: dict[str, dict[str, str]]
    can_approve: bool
    rehearsal: bool


async def get_registration(db: AsyncSession, settings: Settings) -> tuple[Registration | None, str]:
    identity = await db.get(InstallationIdentity, 1, populate_existing=True)
    return assess(settings, identity)


async def active_registration(
    db: AsyncSession, settings: Settings, *, lock: bool = False
) -> tuple[PluginPolicy, Registration] | None:
    policy = await db.get(PluginPolicy, 1, with_for_update={"read": True} if lock else None, populate_existing=True)
    if not policy or not policy.enabled or not policy.approved_registration:
        return None
    registration, reason = await get_registration(db, settings)
    if not registration or reason != "verified" or registration.fingerprint() != policy.approved_registration:
        return None
    return policy, registration


async def describe(db: AsyncSession, settings: Settings) -> Setup:
    policy = await db.get(PluginPolicy, 1, populate_existing=True)
    enabled = policy.enabled if policy else True
    registration, reason = await get_registration(db, settings)
    candidate = registration.fingerprint() if registration and reason == "verified" else None
    approved = bool(candidate and policy and candidate == policy.approved_registration)
    return Setup(
        enabled=enabled,
        revision=policy.revision if policy else 0,
        state="disabled" if not enabled else "ready" if approved else "setup",
        reason="approval" if candidate and not approved else reason,
        version=PLUGIN_VERSION,
        rehearsal=bool(registration and registration.rehearsal),
        workspace=registration.workspace if registration else None,
        candidate=candidate,
        checks=registration.checks() if registration else {},
        can_approve=enabled and bool(candidate) and not approved,
    )


async def change_policy(db: AsyncSession, settings: Settings, admin: User, change: PolicyChange) -> Setup:
    policy = await db.get(PluginPolicy, 1, with_for_update=True, populate_existing=True)
    current = await describe(db, settings)
    if current.revision != change.revision:
        raise PolicyConflict
    if not policy:
        policy = PluginPolicy(enabled=True)
    if change.action == "approve":
        if not current.can_approve or not change.candidate or current.candidate != change.candidate:
            raise PolicyConflict
        policy.approved_registration = change.candidate
    elif change.action == "disable" and current.enabled:
        policy.enabled = False
    elif change.action == "enable" and not current.enabled:
        policy.enabled = True
    else:
        raise PolicyConflict
    policy.epoch = str(uuid4())
    db.add(policy)
    db.add(PluginEvent(user_id=admin.id, surface="web", operation=f"integration.{change.action}", outcome="applied"))
    try:
        await commit_service_transaction(db)
    except (IntegrityError, StaleDataError) as error:
        raise PolicyConflict from error
    return await describe(db, settings)
