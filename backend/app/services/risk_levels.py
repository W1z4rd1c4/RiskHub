from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models import Risk
from app.models.global_config import build_risk_level_ranges, get_risk_thresholds

RiskLevelRanges = Mapping[str, tuple[int, int]]


async def get_configured_risk_level_ranges(db: AsyncSession) -> dict[str, tuple[int, int]]:
    medium, high, critical = await get_risk_thresholds(db)
    return build_risk_level_ranges(medium, high, critical)


def build_risk_level_condition_from_ranges(
    risk_level: str | None,
    ranges: RiskLevelRanges,
) -> ColumnElement[bool] | None:
    if risk_level is None or risk_level not in ranges:
        return None
    min_score, max_score = ranges[risk_level]
    return and_(Risk.net_score >= min_score, Risk.net_score <= max_score)


def risk_score_change_set(risk: Risk, update_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    new_gross_probability = update_data.get("gross_probability", risk.gross_probability)
    new_gross_impact = update_data.get("gross_impact", risk.gross_impact)
    new_net_probability = update_data.get("net_probability", risk.net_probability)
    new_net_impact = update_data.get("net_impact", risk.net_impact)
    extra_changes = {}
    if "gross_probability" in update_data or "gross_impact" in update_data:
        extra_changes["gross_score"] = {
            "old": risk.gross_score,
            "new": new_gross_probability * new_gross_impact,
        }
    if "net_probability" in update_data or "net_impact" in update_data:
        extra_changes["net_score"] = {
            "old": risk.net_score,
            "new": new_net_probability * new_net_impact,
        }
    return extra_changes
