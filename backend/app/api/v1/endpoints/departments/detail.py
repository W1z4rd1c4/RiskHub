from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import and_, case, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import utc_now
from app.core.pagination import DEPARTMENT_RECENT_EXECUTIONS_LIMIT
from app.core.permissions import (
    control_visibility_clause,
    get_issue_scope_clause,
    has_permission,
    kri_visibility_clause,
    risk_visibility_clause,
)
from app.core.security import require_permission
from app.db.session import get_db
from app.models import Control, ControlExecution, Issue, KeyRiskIndicator, Risk, User
from app.models.control import ControlStatus
from app.models.global_config import ConfigDefaults, get_config_int
from app.models.issue import IssueStatus
from app.models.risk import RiskStatus
from app.schemas.department import ControlStats, DepartmentDetail, RecentExecution, RiskDistribution
from app.services._access_workflow import (
    build_department_access_roster_query,
    can_view_department_access_roster,
)
from app.services._ict_register_lifecycle.dq import risk_net_band
from app.services._ict_register_reference.parameters import (
    IctWorkbookParameterSet,
    load_ict_workbook_parameter_set,
)
from app.services._monitoring_status import (
    ControlMonitoringStatus,
    KRIMonitoringStatus,
    apply_control_monitoring_status_filter,
    apply_kri_monitoring_status_filter,
    get_control_monitoring_config,
    get_kri_monitoring_config,
)
from app.services._register_listings import RISK_BANDS
from app.services.kri_populations import live_clause

from ._register_counts import load_department_operational_register_counts
from ._shared import _assert_department_in_scope

router = APIRouter()


@router.get("/{department_id}", response_model=DepartmentDetail)
async def get_department(
    department_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("departments", "read")),
):
    """
    Get detailed department information with metrics.

    Access: 404 if department not found; 403 if out of user's scope.
    Excludes: Archived risks/controls/KRIs from counts and distributions.
    Metrics: risk_distribution uses the effective ICT workbook risk-band
    parameters; control_stats groups by form/frequency.
    """
    dept = await _assert_department_in_scope(department_id, db, current_user)

    can_read_users = can_view_department_access_roster(current_user)
    can_read_risks = has_permission(current_user, "risks", "read")
    can_read_controls = has_permission(current_user, "controls", "read")
    can_read_issues = has_permission(current_user, "issues", "read")
    can_read_processes = has_permission(current_user, "processes", "read")
    can_read_assets = has_permission(current_user, "assets", "read")
    can_read_vendors = has_permission(current_user, "vendors", "read")

    now = utc_now()

    user_count: int | None = None
    if can_read_users:
        user_count_result = await db.execute(
            select(func.count()).select_from(
                build_department_access_roster_query(
                    current_user,
                    department_id=department_id,
                ).subquery()
            )
        )
        user_count = int(user_count_result.scalar() or 0)

    risk_count: int | None = None
    high_risk_count: int | None = None
    risk_distribution: RiskDistribution | None = None
    risk_by_status: dict[str, int] | None = None
    kri_count: int | None = None
    kri_monitoring_counts: dict[str, int] | None = None
    shared_parameters: IctWorkbookParameterSet | None = None
    if can_read_risks:
        risk_visibility = await risk_visibility_clause(db, current_user, department_id=department_id)
        high_risk_min_net_score = await get_config_int(
            db,
            "high_risk_min_net_score",
            ConfigDefaults.HIGH_RISK_MIN_NET_SCORE,
        )
        shared_parameters = await load_ict_workbook_parameter_set(db)
        medium_from = int(shared_parameters.value("P_RizStr"))
        high_from = int(shared_parameters.value("P_RizVys"))
        critical_from = int(shared_parameters.value("P_RizKrit"))

        risk_rows = (
            await db.execute(
                select(Risk.status, Risk.net_score, func.count(Risk.id).label("item_count"))
                .where(
                    Risk.department_id == department_id,
                    Risk.live(),
                    risk_visibility,
                )
                .group_by(Risk.status, Risk.net_score)
            )
        ).all()

        risk_count = 0
        high_risk_count = 0
        status_totals: Counter[str] = Counter()
        net_band_counts: Counter[str | None] = Counter()
        for status_val, net_score, raw_count in risk_rows:
            item_count = int(raw_count or 0)
            if item_count <= 0:
                continue
            status_totals[status_val] += item_count
            if net_score is not None and net_score >= high_risk_min_net_score:
                high_risk_count += item_count
            if status_val == RiskStatus.active.value:
                risk_count += item_count
                band = risk_net_band(
                    net_score,
                    medium_from=medium_from,
                    high_from=high_from,
                    critical_from=critical_from,
                )
                net_band_counts[band] += item_count

        risk_by_status = {status_key: count for status_key, count in status_totals.items() if count > 0}
        risk_distribution = RiskDistribution(
            low=net_band_counts.get(RISK_BANDS[0], 0),
            medium=net_band_counts.get(RISK_BANDS[1], 0),
            high=net_band_counts.get(RISK_BANDS[2], 0),
            critical=net_band_counts.get(RISK_BANDS[3], 0),
        )

        kri_visibility = await kri_visibility_clause(db, current_user, department_id=department_id)
        kri_monitoring_config = await get_kri_monitoring_config(db)
        kri_columns: list[Any] = [func.count(KeyRiskIndicator.id).label("kri_count")]
        for monitoring_status in KRIMonitoringStatus:
            status_clause = apply_kri_monitoring_status_filter(
                select(KeyRiskIndicator.id),
                monitoring_status=monitoring_status,
                today=now.date(),
                warning_upper_margin_ratio=kri_monitoring_config.warning_upper_margin_ratio,
            ).whereclause
            kri_columns.append(
                func.sum(
                    case(
                        (status_clause if status_clause is not None else false(), 1),
                        else_=0,
                    )
                ).label(f"status_{monitoring_status.name}")
            )
        kri_row = (
            await db.execute(
                select(*kri_columns)
                .select_from(KeyRiskIndicator)
                .join(Risk)
                .where(
                    and_(
                        Risk.department_id == department_id,
                        live_clause(),
                        kri_visibility,
                    )
                )
            )
        ).one()._mapping
        kri_count = int(kri_row["kri_count"] or 0)
        kri_monitoring_counts = {
            monitoring_status.value: int(kri_row[f"status_{monitoring_status.name}"] or 0)
            for monitoring_status in KRIMonitoringStatus
        }

    control_count: int | None = None
    attention_control_count: int | None = None
    control_stats: ControlStats | None = None
    recent_executions: list[RecentExecution] | None = None
    if can_read_controls:
        control_visibility = control_visibility_clause(current_user, department_id=department_id)
        control_rows = (
            await db.execute(
                select(
                    Control.status,
                    Control.control_form,
                    Control.frequency,
                    func.count(Control.id).label("item_count"),
                )
                .where(
                    Control.department_id == department_id,
                    Control.live(),
                    control_visibility,
                )
                .group_by(Control.status, Control.control_form, Control.frequency)
            )
        ).all()

        control_count = 0
        active_controls = 0
        inactive_controls = 0
        by_form: Counter[str] = Counter()
        by_frequency: Counter[str] = Counter()
        for status_val, form_val, freq_val, raw_count in control_rows:
            item_count = int(raw_count or 0)
            if item_count <= 0:
                continue
            control_count += item_count
            if status_val == ControlStatus.active.value:
                active_controls += item_count
            elif status_val == ControlStatus.inactive.value:
                inactive_controls += item_count
            if form_val:
                by_form[form_val] += item_count
            if freq_val:
                by_frequency[freq_val] += item_count

        control_stats = ControlStats(
            total=control_count,
            active=active_controls,
            inactive=inactive_controls,
            by_form=dict(by_form),
            by_frequency=dict(by_frequency),
        )

        control_monitoring_config = await get_control_monitoring_config(db)
        attention_control_query = apply_control_monitoring_status_filter(
            select(Control.id).where(
                Control.department_id == department_id,
                Control.live(),
                control_visibility,
            ),
            monitoring_status=ControlMonitoringStatus.needs_review,
            today=now.date(),
            execution_stale_days=control_monitoring_config.execution_stale_days,
        )
        attention_control_count = int(
            (await db.execute(select(func.count()).select_from(attention_control_query.subquery()))).scalar() or 0
        )

        exec_result = await db.execute(
            select(ControlExecution)
            .join(Control)
            .options(selectinload(ControlExecution.control), selectinload(ControlExecution.executed_by))
            .where(
                Control.department_id == department_id,
                Control.live(),
                control_visibility,
            )
            .order_by(ControlExecution.executed_at.desc())
            .limit(DEPARTMENT_RECENT_EXECUTIONS_LIMIT)
        )
        executions = exec_result.scalars().all()
        recent_executions = [
            RecentExecution(
                id=ex.id,
                control_id=ex.control_id,
                control_name=ex.control.name if ex.control else "Unknown",
                result=ex.result,
                executed_at=ex.executed_at,
                executed_by=ex.executed_by.name if ex.executed_by else "Unknown",
            )
            for ex in executions
        ]

    issue_count: int | None = None
    open_issue_count: int | None = None
    overdue_issue_count: int | None = None
    if can_read_issues:
        from app.services.issue_visibility_service import unsuppressed_issue_clause

        issue_visibility = await get_issue_scope_clause(db, current_user)
        issue_conditions: list[Any] = [Issue.department_id == department_id]
        if issue_visibility is not None:
            issue_conditions.append(issue_visibility)
        unsuppressed = unsuppressed_issue_clause(now)
        issue_row = (
            await db.execute(
                select(
                    func.count(Issue.id).label("issue_count"),
                    func.sum(
                        case(
                            (and_(Issue.status == IssueStatus.open.value, unsuppressed), 1),
                            else_=0,
                        )
                    ).label("open_issue_count"),
                    func.sum(
                        case(
                            (
                                and_(
                                    Issue.status != IssueStatus.closed.value,
                                    Issue.due_at.is_not(None),
                                    Issue.due_at < now,
                                    unsuppressed,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ).label("overdue_issue_count"),
                ).where(*issue_conditions)
            )
        ).one()._mapping
        issue_count = int(issue_row["issue_count"] or 0)
        open_issue_count = int(issue_row["open_issue_count"] or 0)
        overdue_issue_count = int(issue_row["overdue_issue_count"] or 0)

    process_count: int | None = None
    critical_process_count: int | None = None
    cif_process_count: int | None = None
    process_accountability_gap_count: int | None = None
    asset_count: int | None = None
    critical_asset_count: int | None = None
    legacy_asset_count: int | None = None
    asset_accountability_gap_count: int | None = None
    vendor_count: int | None = None
    critical_vendor_count: int | None = None
    dora_vendor_count: int | None = None
    significant_vendor_count: int | None = None
    if can_read_processes or can_read_assets or can_read_vendors:
        operational_counts = await load_department_operational_register_counts(
            db,
            department_id=department_id,
            current_user=current_user,
            include_vendors=can_read_vendors,
            parameters=shared_parameters,
        )
        register_counts = operational_counts.register_counts
        if can_read_processes:
            process_count = register_counts.process_count
            critical_process_count = register_counts.critical_process_count
            cif_process_count = register_counts.cif_process_count
            process_accountability_gap_count = operational_counts.process_accountability_gap_count
        if can_read_assets:
            asset_count = register_counts.asset_count
            critical_asset_count = register_counts.critical_asset_count
            legacy_asset_count = register_counts.legacy_asset_count
            asset_accountability_gap_count = operational_counts.asset_accountability_gap_count
        if can_read_vendors:
            vendor_count = operational_counts.vendor_count
            critical_vendor_count = operational_counts.critical_vendor_count
            dora_vendor_count = operational_counts.dora_vendor_count
            significant_vendor_count = operational_counts.significant_vendor_count

    return DepartmentDetail(
        id=dept.id,
        name=dept.name,
        code=dept.code,
        description=dept.description,
        created_at=dept.created_at,
        updated_at=dept.updated_at,
        user_count=user_count,
        risk_count=risk_count,
        high_risk_count=high_risk_count,
        control_count=control_count,
        attention_control_count=attention_control_count,
        kri_count=kri_count,
        kri_monitoring_counts=kri_monitoring_counts,
        issue_count=issue_count,
        open_issue_count=open_issue_count,
        overdue_issue_count=overdue_issue_count,
        process_count=process_count,
        critical_process_count=critical_process_count,
        cif_process_count=cif_process_count,
        process_accountability_gap_count=process_accountability_gap_count,
        asset_count=asset_count,
        critical_asset_count=critical_asset_count,
        legacy_asset_count=legacy_asset_count,
        asset_accountability_gap_count=asset_accountability_gap_count,
        vendor_count=vendor_count,
        critical_vendor_count=critical_vendor_count,
        dora_vendor_count=dora_vendor_count,
        significant_vendor_count=significant_vendor_count,
        risk_distribution=risk_distribution,
        risk_by_status=risk_by_status,
        control_stats=control_stats,
        recent_executions=recent_executions,
    )
