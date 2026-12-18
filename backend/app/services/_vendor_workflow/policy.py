from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.permissions import (
    check_department_access,
    has_permission,
    is_platform_admin,
    vendor_visibility_clause,
)
from app.models import Department, Role, RolePermission, User, Vendor
from app.services._vendor_owner_lock import acquire_vendor_owner_identity_lock


def apply_vendor_visibility_scope(query, current_user: User, *, department_id: int | None = None):
    """Apply list/read prefiltering for vendor collections via the canonical Vendor visibility predicate."""
    visibility_clause = vendor_visibility_clause(
        current_user,
        department_id=department_id,
        include_owner_without_permission=True,
    )
    if visibility_clause is None:
        return query
    return query.where(visibility_clause)


def apply_vendor_report_scope(query, current_user: User, *, department_id: int | None = None):
    """Vendor reports include actor-visible vendors; explicit department filters stay strict."""
    return apply_vendor_visibility_scope(query, current_user, department_id=department_id)


async def load_vendor_for_update(
    db: AsyncSession,
    vendor_id: int,
    *,
    current_user: User | None = None,
) -> Vendor | None:
    query = (
        select(Vendor)
        .options(selectinload(Vendor.department), selectinload(Vendor.outsourcing_owner))
        .where(Vendor.id == vendor_id)
    )
    if current_user is not None:
        visibility_clause = vendor_visibility_clause(current_user)
        if visibility_clause is not None:
            query = query.where(visibility_clause)
    result = await db.execute(query.with_for_update())
    return result.scalar_one_or_none()


async def validate_vendor_governance_assignment(
    db: AsyncSession,
    *,
    current_user: User,
    department_id: int | None,
    owner_user_id: int,
    acquire_identity_lock: bool = True,
) -> None:
    check_department_access(department_id, current_user)

    if acquire_identity_lock:
        await acquire_vendor_owner_identity_lock(db, user_id=owner_user_id)

    owner = (
        await db.execute(
            select(User)
            .options(selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission))
            .where(User.id == owner_user_id)
        )
    ).scalar_one_or_none()
    if owner is None or not owner.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Vendor owner must be an active user")
    if is_platform_admin(owner) and not has_permission(owner, "*", "*"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Platform admins cannot own business Vendors",
        )

    if department_id is not None:
        department = await db.get(Department, department_id)
        if department is None or not department.is_active:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Vendor department must be active")
