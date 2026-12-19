"""Support helpers for KRI deadline evaluation context."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.user_query_options import user_selectinload_options
from app.models.global_config import ConfigDefaults, GlobalConfig
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.risk import Risk
from app.models.role import Role, RoleType
from app.models.user import User
from app.services._kri_history import REPORTING_GRACE_DAYS as DEFAULT_REPORTING_GRACE_DAYS
from app.services.kri_populations import live_clause

_KRI_DEADLINE_CONFIG_KEYS: tuple[str, ...] = (
    "kri_warning_upper_margin_ratio",
    "near_breach_threshold",
    "kri_reminder_days_before",
    "advance_reminder_days",
    "overdue_reminder_weeks",
    "duplicate_lookback_days",
    "reporting_grace_days",
)


def _parse_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def initialize_results() -> dict[str, int]:
    return {
        "due_soon": 0,
        "deadline": 0,
        "overdue": 0,
        "near_breach": 0,
        "breached": 0,
        "total_kris_checked": 0,
        "notifications_created": 0,
    }


async def load_kri_deadline_config(db: AsyncSession) -> dict[str, float | int]:
    rows = (
        await db.execute(select(GlobalConfig).where(GlobalConfig.key.in_(_KRI_DEADLINE_CONFIG_KEYS)))
    ).scalars().all()
    values: dict[str, object] = {}
    for row in rows:
        try:
            values[row.key] = row.get_typed_value()
        except (TypeError, ValueError):
            values[row.key] = row.value

    margin = _parse_float(values.get("kri_warning_upper_margin_ratio"))
    if margin is not None:
        near_breach_threshold = 1.0 - min(max(margin, 0.0), 1.0)
    else:
        parsed_near_breach = _parse_float(values.get("near_breach_threshold"))
        near_breach_threshold = (
            parsed_near_breach if parsed_near_breach is not None else ConfigDefaults.NEAR_BREACH_THRESHOLD
        )

    parsed_reminder_days = _parse_int(values.get("kri_reminder_days_before"))
    if parsed_reminder_days is None:
        parsed_reminder_days = _parse_int(values.get("advance_reminder_days"))
    advance_reminder_days = (
        parsed_reminder_days if parsed_reminder_days is not None else ConfigDefaults.ADVANCE_REMINDER_DAYS
    )

    parsed_overdue_weeks = _parse_int(values.get("overdue_reminder_weeks"))
    overdue_reminder_weeks = max(
        1,
        parsed_overdue_weeks if parsed_overdue_weeks is not None else ConfigDefaults.OVERDUE_REMINDER_WEEKS,
    )

    parsed_lookback = _parse_int(values.get("duplicate_lookback_days"))
    duplicate_lookback_days = (
        parsed_lookback if parsed_lookback is not None else ConfigDefaults.DUPLICATE_LOOKBACK_DAYS
    )

    parsed_grace = _parse_int(values.get("reporting_grace_days"))
    reporting_grace_days = parsed_grace if parsed_grace is not None else DEFAULT_REPORTING_GRACE_DAYS

    return {
        "near_breach_threshold": near_breach_threshold,
        "duplicate_lookback_days": duplicate_lookback_days,
        "reporting_grace_days": reporting_grace_days,
        "advance_reminder_days": advance_reminder_days,
        "overdue_reminder_weeks": overdue_reminder_weeks,
    }


async def list_active_kris(db: AsyncSession) -> list[KeyRiskIndicator]:
    stmt = (
        select(KeyRiskIndicator)
        .join(Risk)
        .where(live_clause())
        .options(
            selectinload(KeyRiskIndicator.risk),
            selectinload(KeyRiskIndicator.reporting_owner),
        )
    )
    return list((await db.execute(stmt)).scalars().all())


async def list_risk_managers(db: AsyncSession) -> list[User]:
    role_names = [role.value for role in {RoleType.RISK_MANAGER, RoleType.CRO, RoleType.ADMIN}]
    stmt = (
        select(User)
        .join(Role, User.role_id == Role.id)
        .options(*user_selectinload_options(include_permissions=True))
        .where(User.is_active.is_(True))
        .where(Role.name.in_(role_names))
    )
    return list((await db.execute(stmt)).scalars().all())
