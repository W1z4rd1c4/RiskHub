"""Shared idempotent Permission / RolePermission helpers for backend pytest suites.

``permissions(resource, action)`` and ``role_permissions(role_id, permission_id)``
are protected by database unique constraints (``uq_permissions_resource_action`` and
``uq_role_permissions_role_permission``). Test helpers that grant permissions
alongside ``conftest.py`` role fixtures must look up existing rows instead of
blindly inserting duplicate ``Permission`` or ``RolePermission`` records.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Permission, Role, RolePermission


async def get_or_create_permission(
    db: AsyncSession,
    *,
    resource: str,
    action: str,
    description: str | None = None,
) -> Permission:
    """Return the canonical Permission for ``(resource, action)``, creating it if absent."""
    existing = (
        await db.execute(
            select(Permission).where(
                Permission.resource == resource,
                Permission.action == action,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    perm = Permission(
        resource=resource,
        action=action,
        description=description if description is not None else f"{resource}:{action}",
    )
    db.add(perm)
    await db.flush()
    return perm


async def grant_role_permission(
    db: AsyncSession,
    role: Role | int,
    resource: str,
    action: str,
    *,
    description: str | None = None,
    commit: bool = False,
) -> Permission:
    """Idempotently grant ``(resource, action)`` to ``role`` without duplicate-key collisions."""
    role_id = role if isinstance(role, int) else role.id
    perm = await get_or_create_permission(
        db,
        resource=resource,
        action=action,
        description=description,
    )
    existing_link = (
        await db.execute(
            select(RolePermission).where(
                RolePermission.role_id == role_id,
                RolePermission.permission_id == perm.id,
            )
        )
    ).scalar_one_or_none()
    if existing_link is None:
        db.add(RolePermission(role_id=role_id, permission_id=perm.id))
        await db.flush()
    if commit:
        await db.commit()
    return perm
