from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import and_, case, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.datetime_utils import utc_now
from app.core.permissions import (
    control_visibility_clause,
    get_user_department_ids,
    has_permission,
    risk_visibility_clause,
    vendor_visibility_clause,
)
from app.core.snapshot_service import get_quarter_label
from app.models import Control, Risk, User, Vendor
from app.models.control import ControlForm, ControlFrequency, ControlStatus
from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot
from app.models.risk import RiskStatus
from app.schemas.dashboard import DashboardRiskThresholds, DashboardSummaryResponse
from app.services._dashboard_metrics.periods import year_period_expr
from app.services.risk_levels import (
    build_risk_level_condition_from_ranges,
    get_configured_risk_level_ranges,
)


async def build_dashboard_summary_metrics(
    *,
    db: AsyncSession,
    current_user: User,
    department_id: int | None,
    control_status: str | None,
    control_form: str | None,
    risk_level: Literal["critical", "high", "medium", "low"] | None,
    include_archived: bool,
) -> DashboardSummaryResponse:
    control_visibility = control_visibility_clause(current_user, department_id=department_id)
    risk_visibility = await risk_visibility_clause(db, current_user, department_id=department_id)
    risk_level_ranges = await get_configured_risk_level_ranges(db)

    control_conditions: list[ColumnElement[bool]] = []
    if control_visibility is not None:
        control_conditions.append(control_visibility)
    if control_status:
        control_conditions.append(Control.status == control_status)
    if not include_archived:
        control_conditions.append(Control.live())
    if control_form:
        control_conditions.append(Control.control_form == control_form)

    risk_conditions: list[ColumnElement[bool]] = []
    if risk_visibility is not None:
        risk_conditions.append(risk_visibility)
    if not include_archived:
        risk_conditions.append(Risk.live())
    risk_level_condition = build_risk_level_condition_from_ranges(risk_level, risk_level_ranges)
    if risk_level_condition is not None:
        risk_conditions.append(risk_level_condition)

    valid_control_statuses = {status.value for status in ControlStatus}
    control_status_query = select(Control.status, func.count(Control.id))
    if control_conditions:
        control_status_query = control_status_query.where(and_(*control_conditions))
    control_status_rows = (await db.execute(control_status_query.group_by(Control.status))).all()
    total_controls = sum(int(count or 0) for _, count in control_status_rows)
    controls_by_status = {
        status: int(count)
        for status, count in control_status_rows
        if status in valid_control_statuses and count and count > 0
    }

    controls_by_form: dict[str, int] = {}
    controls_by_frequency: dict[str, int] = {}
    if total_controls > 0:
        valid_control_forms = {form.value for form in ControlForm}
        control_form_query = select(Control.control_form, func.count(Control.id))
        if control_conditions:
            control_form_query = control_form_query.where(and_(*control_conditions))
        controls_by_form = {
            form: int(count)
            for form, count in (await db.execute(control_form_query.group_by(Control.control_form))).all()
            if form in valid_control_forms and count and count > 0
        }

        valid_control_frequencies = {frequency.value for frequency in ControlFrequency}
        control_frequency_query = select(Control.frequency, func.count(Control.id))
        if control_conditions:
            control_frequency_query = control_frequency_query.where(and_(*control_conditions))
        controls_by_frequency = {
            frequency: int(count)
            for frequency, count in (await db.execute(control_frequency_query.group_by(Control.frequency))).all()
            if frequency in valid_control_frequencies and count and count > 0
        }

    critical_level_condition = build_risk_level_condition_from_ranges("critical", risk_level_ranges)
    if critical_level_condition is None:
        raise AssertionError("Critical risk ranges require a matching filter")

    risk_aggregate_query = select(
        func.count(Risk.id),
        func.coalesce(func.sum(case((critical_level_condition, 1), else_=0)), 0),
        func.avg(Risk.net_score),
    )
    if risk_conditions:
        risk_aggregate_query = risk_aggregate_query.where(and_(*risk_conditions))
    total_risks_raw, critical_risks_raw, average_net_raw = (await db.execute(risk_aggregate_query)).one()
    total_risks = int(total_risks_raw or 0)
    critical_risks_count = int(critical_risks_raw or 0)
    average_net_risk_score = float(average_net_raw or 0)

    risks_by_status: dict[str, int] = {}
    if total_risks > 0:
        valid_risk_statuses = {status.value for status in RiskStatus}
        risk_status_query = select(Risk.status, func.count(Risk.id))
        if risk_conditions:
            risk_status_query = risk_status_query.where(and_(*risk_conditions))
        risks_by_status = {
            status: int(count)
            for status, count in (await db.execute(risk_status_query.group_by(Risk.status))).all()
            if status in valid_risk_statuses and count and count > 0
        }

    total_vendors = 0
    high_risk_vendors_count = 0
    vendor_conditions = [Vendor.live()]
    vendor_scope_filter = vendor_visibility_clause(current_user, department_id=department_id)
    if vendor_scope_filter is not None:
        vendor_conditions.append(vendor_scope_filter)

    if has_permission(current_user, "vendors", "read"):
        vendor_total_raw, high_risk_vendors_raw = (
            await db.execute(
                select(
                    func.count(Vendor.id),
                    func.coalesce(func.sum(case((Vendor.risk_score_1_5 >= 4, 1), else_=0)), 0),
                ).where(and_(*vendor_conditions))
            )
        ).one()
        total_vendors = int(vendor_total_raw or 0)
        high_risk_vendors_count = int(high_risk_vendors_raw or 0)

    return DashboardSummaryResponse(
        total_controls=total_controls,
        controls_by_status=controls_by_status,
        controls_by_form=controls_by_form,
        controls_by_frequency=controls_by_frequency,
        total_risks=total_risks,
        risks_by_status=risks_by_status,
        critical_risks_count=critical_risks_count,
        average_net_risk_score=round(average_net_risk_score, 2),
        risk_thresholds=DashboardRiskThresholds(
            critical=risk_level_ranges["critical"][0],
            high=risk_level_ranges["high"][0],
            medium=risk_level_ranges["medium"][0],
        ),
        total_vendors=total_vendors,
        high_risk_vendors_count=high_risk_vendors_count,
    )


async def build_available_periods(db: AsyncSession, current_user: User) -> dict[str, Any]:
    now = utc_now()
    current_quarter_label = get_quarter_label(now)
    current_year = now.year
    current_quarter_number = ((now.month - 1) // 3) + 1
    previous_quarter_year = current_year - 1 if current_quarter_number == 1 else current_year
    dept_ids = get_user_department_ids(current_user)

    snapshot_years_query = select(QuarterlyMetricSnapshot.year).distinct().order_by(QuarterlyMetricSnapshot.year)
    if dept_ids is None:
        snapshot_years_query = snapshot_years_query.where(QuarterlyMetricSnapshot.department_id.is_(None))
    elif dept_ids:
        snapshot_years_query = snapshot_years_query.where(QuarterlyMetricSnapshot.department_id.in_(dept_ids))
    else:
        snapshot_years_query = snapshot_years_query.where(false())
    snapshot_years = set(row[0] for row in (await db.execute(snapshot_years_query)).fetchall())

    risk_years_query = select(year_period_expr(db, Risk.created_at)).distinct().where(Risk.created_at.isnot(None))
    if dept_ids is not None:
        if dept_ids:
            risk_years_query = risk_years_query.where(Risk.department_id.in_(dept_ids))
        else:
            risk_years_query = risk_years_query.where(false())
    risk_years = set(int(row[0]) for row in (await db.execute(risk_years_query)).fetchall() if row[0])

    return {
        "years": sorted(snapshot_years | risk_years | {current_year, previous_quarter_year}),
        "current_quarter": current_quarter_label,
    }


async def build_committee_summary_metrics(*, db: AsyncSession, current_user: User) -> dict[str, Any]:
    from app.services._dashboard_metrics.committee_projection import (
        activity_payload,
        department_exposure_payload,
        empty_committee_core,
        fetch_committee_core,
        fetch_vendor_sections,
        risk_payload,
        vendor_payload,
    )

    dept_ids = get_user_department_ids(current_user)
    can_read_vendors = has_permission(current_user, "vendors", "read")
    can_read_activity_log = has_permission(current_user, "activity_log", "read")
    if dept_ids is not None and not dept_ids:
        return empty_committee_core(can_view_vendors=can_read_vendors)

    critical_risks, critical_risks_total, recent_activity, dept_exposure = await fetch_committee_core(
        db,
        dept_ids=dept_ids,
        can_read_activity_log=can_read_activity_log,
    )
    vendor_sections = await fetch_vendor_sections(
        db,
        current_user=current_user,
        can_read_vendors=can_read_vendors,
    )

    return {
        "critical_risks": [risk_payload(risk) for risk in critical_risks],
        "critical_risks_total": critical_risks_total,
        "recent_activity": [activity_payload(item) for item in recent_activity],
        "department_exposure": [department_exposure_payload(row) for row in dept_exposure],
        "critical_vendors": [vendor_payload(vendor) for vendor in vendor_sections["critical_vendors"]],
        "critical_vendors_total": vendor_sections["critical_vendors_total"],
        "can_view_vendors": vendor_sections["can_view_vendors"],
    }
