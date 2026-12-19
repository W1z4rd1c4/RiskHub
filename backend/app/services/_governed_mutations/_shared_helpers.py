"""Shared internal validation and reviewer-eligibility helpers for governed mutations."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.models import Permission, Role, RolePermission, User
from app.models.user import AccessScope


def canonical_uuid4(value: object) -> bool:
    """Return True iff ``value`` is a canonical lowercase RFC-4122 UUID4 string."""
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError):
        return False
    return parsed.version == 4 and str(parsed) == value


def is_positive_int(value: object) -> bool:
    """Return True iff ``value`` is strictly a positive ``int`` (excluding ``bool``)."""
    return type(value) is int and value > 0


def parse_positive_int(value: object) -> int | None:
    """Return ``value`` as ``int`` when it is strictly a positive ``int`` (excluding ``bool``), else ``None``."""
    return value if type(value) is int and value > 0 else None


def required_reason(
    value: str | None,
    *,
    detail: str = "A request reason is mandatory for a protected mutation",
) -> str:
    """Return a trimmed non-blank request reason or raise a 422 ValidationError."""
    reason = (value or "").strip()
    if not reason:
        raise ValidationError(
            detail,
            code="governed_mutation_reason_required",
            status_code=422,
        )
    return reason


async def has_independent_approver(
    db: AsyncSession,
    *,
    requester_id: int,
    roles: Sequence[str],
) -> bool:
    """Return True when at least one active GLOBAL-scoped approver other than the requester can resolve."""
    return (
        await db.scalar(
            select(User.id)
            .join(Role, Role.id == User.role_id)
            .join(RolePermission, RolePermission.role_id == Role.id)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(
                User.is_active.is_(True),
                User.id != requester_id,
                User.access_scope == AccessScope.GLOBAL,
                Role.is_active.is_(True),
                Role.name.in_(roles),
                or_(Permission.resource == "approvals", Permission.resource == "*"),
                or_(Permission.action == "write", Permission.action == "*"),
            )
            .limit(1)
        )
    ) is not None


__all__ = [
    "canonical_uuid4",
    "has_independent_approver",
    "is_positive_int",
    "parse_positive_int",
    "required_reason",
]
