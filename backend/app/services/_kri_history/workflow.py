from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthorizationError
from app.core.permissions import (
    can_access_department_id,
    can_read_kri_id,
    check_department_access,
    has_permission,
    is_kri_reporting_owner,
)
from app.models import KeyRiskIndicator, Risk, User

from . import clock
from .periods import latest_closed_period_for_date


async def ensure_can_read_history(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> None:
    if not await can_read_kri_id(db, user, kri.id):
        raise AuthorizationError("Access denied")


async def ensure_can_submit_value(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> None:
    is_reporting_owner = await is_kri_reporting_owner(db, user.id, kri.id)
    if not (is_reporting_owner or has_permission(user, "kri", "submit")):
        raise AuthorizationError("Permission denied: requires kri:submit permission or be reporting owner")
    if not is_reporting_owner:
        check_department_access(kri.risk.department_id, user)


def is_kri_or_parent_risk_archived(kri: KeyRiskIndicator) -> bool:
    return bool(kri.is_archived or (kri.risk is not None and kri.risk.is_archived))


async def _has_history_correction_access(
    db: AsyncSession,
    user: User,
    kri: KeyRiskIndicator,
    *,
    can_read_override: bool | None = None,
) -> bool:
    if can_read_override is False:
        return False
    if not (has_permission(user, "risks", "write") and has_permission(user, "risks", "read")):
        return False
    risk = kri.risk if getattr(kri, "risk", None) is not None else await db.get(Risk, kri.risk_id)
    if risk is None:
        return False
    return bool(
        risk.owner_id == user.id
        or kri.reporting_owner_id == user.id
        or can_access_department_id(user, risk.department_id)
    )


async def can_request_history_correction(
    db: AsyncSession,
    user: User,
    kri: KeyRiskIndicator,
    *,
    can_read_override: bool | None = None,
) -> bool:
    if is_kri_or_parent_risk_archived(kri):
        return False
    return await _has_history_correction_access(db, user, kri, can_read_override=can_read_override)


async def ensure_can_request_history_correction(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> None:
    if not await _has_history_correction_access(db, user, kri):
        raise AuthorizationError("Access denied")


async def history_capabilities(db: AsyncSession, user: User, kri: KeyRiskIndicator) -> dict[str, bool]:
    return {
        "can_request_correction": await can_request_history_correction(db, user, kri),
    }


def latest_closed_period_end(kri: KeyRiskIndicator) -> clock.date:
    _, period_end = latest_closed_period_for_date(clock.today(), kri.frequency)
    return period_end
