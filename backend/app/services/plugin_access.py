"""Attenuate existing grants inside the same transaction as authority changes.

Permissions form a set of resource/action patterns. A grant can only lose rights
until a new interactive sign-in, including a loss and restoration between calls.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.core.datetime_utils import utc_now
from app.core.permissions import get_effective_permissions, get_user_department_ids
from app.models import User
from app.models.plugin import PluginConnection
from app.models.role import Permission, Role, RolePermission
from app.models.user import AccessScope


def baseline(user: User, restrictions: Iterable[str] = ()) -> dict:
    return {
        "permissions": get_effective_permissions(user),
        "role": user.role.name,
        "department": user.department_id,
        "manager": user.manager_id,
        "scope": user.access_scope.value,
        "departments": get_user_department_ids(user),
        "blocked": sorted(set(restrictions)),
    }


def _meet(first: str, second: str) -> str | None:
    if first == "*" or first == second:
        return second
    return first if second == "*" else None


def intersect(granted: Iterable[str], current: Iterable[str]) -> list[str]:
    """Intersect both wildcard dimensions without manufacturing a broader pair."""
    result = set()
    for before in granted:
        resource, action = before.split(":", 1)
        for actual in current:
            other_resource, other_action = actual.split(":", 1)
            key, verb = _meet(resource, other_resource), _meet(action, other_action)
            if key and verb:
                result.add(f"{key}:{verb}")
    return sorted(result)


def _departments(grant: dict) -> list[int] | None:
    if "departments" in grant:
        return grant["departments"]
    if grant["scope"] == AccessScope.GLOBAL:
        return None
    return [grant["department"]] if grant["department"] is not None else []


def attenuate(grant: dict, live: dict) -> dict:
    old, now = _departments(grant), _departments(live)
    common = now if old is None else old if now is None else sorted(set(old) & set(now))
    result = {
        **grant,
        "permissions": intersect(grant["permissions"], live["permissions"]),
        "blocked": sorted(set(grant.get("blocked", ())) | set(live["blocked"])),
        "departments": common,
    }
    # Keep the last narrower context across later expansion.
    if old is None or (common == now and now is not None):
        result.update({k: live[k] for k in ("department", "manager", "scope")})
    if grant["role"] != live["role"]:
        result["role_changed"] = True
        if "admin" in {grant["role"], live["role"]}:
            result["platform_transition"] = True
    return result


def reauthentication_required(user: User, grant: dict, blocked: list[str]) -> bool:
    current = baseline(user, blocked)
    return bool(grant.get("role_changed")) or any(
        grant.get(k) != current[k] for k in ("role", "permissions", "departments", "blocked")
    )


def constrained_actor(user: User, grant: dict, *, scoped_read: bool = False, project: bool = False) -> User | None:
    """Use the web actor unchanged, or an unattached view with only the common authority.

    Never swap an attached ORM role or mutate a role that may be shared by other
    accounts in this unit of work. Special role rules are unavailable across
    role substitutions until the next trusted sign-in.
    """
    live = baseline(user)
    if grant.get("platform_transition") or (
        (grant["role"] != live["role"] or grant.get("role_changed")) and not scoped_read
    ):
        return None
    old, now = _departments(grant), live["departments"]
    if old != now and (not old or now is not None):
        return None
    if not project and live["permissions"] == grant["permissions"] and old == now:
        return user
    actor = User()
    for field in (
        "id",
        "name",
        "email",
        "role_id",
        "manager_id",
        "department_id",
        "is_active",
        "access_scope",
        "token_version",
        "preferred_language",
        "preferred_theme",
        "employee_type",
    ):
        set_committed_value(actor, field, getattr(user, field))
    set_committed_value(actor, "manager", user.manager)
    set_committed_value(actor, "department", user.department)
    if old != now:
        if old != [user.department_id]:
            return None
        set_committed_value(actor, "access_scope", AccessScope.DEPARTMENT)
    role = Role(
        id=user.role_id,
        name=user.role.name,
        display_name=user.role.display_name,
        is_active=True,
        is_system=user.role.is_system,
        description=user.role.description,
    )
    for pair in grant["permissions"]:
        key, verb = pair.split(":", 1)
        role.permissions.append(RolePermission(role_id=user.role_id, permission=Permission(resource=key, action=verb)))
    set_committed_value(actor, "role", role)
    return actor


async def _links(db: AsyncSession, *filters: Any) -> list[PluginConnection]:
    return list(
        await db.scalars(
            select(PluginConnection)
            .join(User, PluginConnection.user_id == User.id)
            .where(PluginConnection.revoked_at.is_(None), PluginConnection.expires_at > utc_now(), *filters)
            .order_by(PluginConnection.id)
            .with_for_update(of=PluginConnection)
            .execution_options(populate_existing=True)
        )
    )


def _change(link: PluginConnection, grant: dict) -> None:
    # Several changes can share a sign-in timestamp. Give every authority
    # event its own revision even if the remaining rights are identical.
    # This invalidates old plans and keeps preview and commit effects stable.
    link.baseline = {
        **grant,
        "changed": int(utc_now().timestamp()),
        "access_revision": grant.get("access_revision", 0) + 1,
    }


async def account_changed(db: AsyncSession, user: User) -> None:
    rows = await _links(db, User.id == user.id)
    if not rows:
        return
    # The relationship may still be cached for the old role. Use the new
    # foreign keys and permission rows, including uncommitted changes.
    role = await db.scalar(select(Role.name).where(Role.id == user.role_id))
    pairs = (
        await db.execute(
            select(Permission.resource, Permission.action)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == user.role_id)
        )
    ).all()
    department = user.department_id
    if not department and user.manager_id and user.access_scope == AccessScope.MANAGER:
        department = await db.scalar(select(User.department_id).where(User.id == user.manager_id))
    current = {
        "role": role,
        "permissions": [f"{resource}:{verb}" for resource, verb in pairs],
        "scope": user.access_scope.value,
        "department": user.department_id,
        "manager": user.manager_id,
        "departments": None if user.access_scope == AccessScope.GLOBAL else [department] if department else [],
        "blocked": [],
    }
    for link in rows:
        grant = attenuate(link.baseline, current)
        _change(link, grant)


async def role_changed(db: AsyncSession, role_id: int, permissions: list[Permission]) -> None:
    pairs = [f"{p.resource}:{p.action}" for p in permissions]
    for link in await _links(db, User.role_id == role_id):
        _change(link, {**link.baseline, "permissions": intersect(link.baseline["permissions"], pairs)})


async def limits_changed(db: AsyncSession, restrictions: list[str]) -> None:
    for link in await _links(db):
        blocked = set(link.baseline.get("blocked", ())) | set(restrictions)
        _change(link, {**link.baseline, "blocked": sorted(blocked)})
