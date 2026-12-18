from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Role, RolePermission, User
from app.models.role import RoleType

_OWNER_LABELS = {
    "Risk owner",
    "Control owner",
    "Reporting owner",
}


def _is_platform_admin_owner(user: User) -> bool:
    role = getattr(user, "role", None)
    if getattr(role, "name", None) != RoleType.ADMIN:
        return False
    for rp in getattr(role, "permissions", None) or []:
        perm = getattr(rp, "permission", None)
        if perm is not None and perm.resource == "*" and perm.action == "*":
            return False
    return True


async def validate_active_owner_reference(
    db: AsyncSession,
    *,
    user_id: int | None,
    label: str,
) -> None:
    """Validate that an ownership-style user reference points to an active non-Platform-Admin user."""
    if label not in _OWNER_LABELS:
        raise ValueError(f"Unsupported owner label: {label}")

    if user_id is None:
        return

    user = (
        await db.execute(
            select(User)
            .options(selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission))
            .where(User.id == user_id)
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{label} not found")

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{label} is inactive")

    if _is_platform_admin_owner(user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} cannot be a Platform Admin",
        )
