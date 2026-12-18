from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.permissions import has_permission, is_platform_admin
from app.models import Role, RolePermission, User

_OWNER_LABELS = {
    "Risk owner",
    "Control owner",
    "Reporting owner",
}


async def validate_active_owner_reference(
    db: AsyncSession,
    *,
    user_id: int | None,
    label: str,
) -> None:
    """Validate that an ownership-style user reference points to an active business user."""
    if label not in _OWNER_LABELS:
        raise ValueError(f"Unsupported owner label: {label}")

    if user_id is None:
        return

    owner = (
        await db.execute(
            select(User)
            .options(selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission))
            .where(User.id == user_id)
        )
    ).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{label} not found")

    if not owner.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{label} is inactive")

    if is_platform_admin(owner) and not has_permission(owner, "*", "*"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} cannot be a platform admin",
        )
