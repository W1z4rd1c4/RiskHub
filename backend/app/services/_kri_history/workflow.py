from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthorizationError, ConflictError
from app.core.permissions import (
    can_access_department_id,
    can_read_kri_id,
    check_department_access,
    has_permission,
    is_kri_reporting_owner,
    is_platform_admin,
)
from app.models import KeyRiskIndicator, User

from . import clock
from .periods import latest_closed_period_for_date


def _is_platform_only_admin(user: User) -> bool:
    return is_platform_admin(user) and not has_permission(user, "*", "*")


async def ensure_can_read_history(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> None:
    if not await can_read_kri_id(db, user, kri.id):
        raise AuthorizationError("Access denied")


async def ensure_can_submit_value(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> None:
    is_reporting_owner = not _is_platform_only_admin(user) and await is_kri_reporting_owner(db, user.id, kri.id)
    if not (is_reporting_owner or has_permission(user, "kri", "submit")):
        raise AuthorizationError("Permission denied: requires kri:submit permission or be reporting owner")
    if not is_reporting_owner:
        check_department_access(kri.risk.department_id, user)


async def _has_history_correction_write_scope(
    db: AsyncSession,
    user: User,
    kri: KeyRiskIndicator,
    *,
    can_read_override: bool | None = None,
) -> bool:
    if _is_platform_only_admin(user) or not has_permission(user, "risks", "write"):
        return False
    can_read = can_read_override if can_read_override is not None else await can_read_kri_id(db, user, kri.id)
    if not can_read:
        return False
    risk = kri.risk
    if risk is None:
        return False
    is_direct_risk_owner = risk.owner_id == user.id
    return is_direct_risk_owner or can_access_department_id(user, risk.department_id)


async def can_request_history_correction(
    db: AsyncSession,
    user: User,
    kri: KeyRiskIndicator,
    *,
    can_read_override: bool | None = None,
) -> bool:
    if kri.is_archived or (kri.risk is not None and kri.risk.is_archived):
        return False
    return await _has_history_correction_write_scope(
        db,
        user,
        kri,
        can_read_override=can_read_override,
    )


async def ensure_can_request_history_correction(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> None:
    if not await _has_history_correction_write_scope(db, user, kri):
        raise AuthorizationError("Access denied")
    if kri.is_archived:
        raise ConflictError("Cannot correct history for archived KRI")
    if kri.risk is not None and kri.risk.is_archived:
        raise ConflictError("Cannot correct history for archived risk")


async def history_capabilities(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> dict[str, bool]:
    return {
        "can_request_correction": await can_request_history_correction(db, user, kri),
    }


def latest_closed_period_end(kri: KeyRiskIndicator) -> clock.date:
    _, period_end = latest_closed_period_for_date(clock.today(), kri.frequency)
    return period_end
