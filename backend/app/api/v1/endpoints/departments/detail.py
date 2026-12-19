from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import and_, case, func, select, true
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
from app.services._ict_register_reference.parameters import load_ict_workbook_parameter_set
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

from ._register_counts import load_department_ict_register_metrics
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

    # Count active users only (consistent with list_departments)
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

    # Share ONE ICT register graph load across process/asset/vendor metrics.
    ict_metrics = await load_department_ict_register_metrics(
        db,
        department_id=department_id,
        current_user=current_user,
    )
    register_counts = ict_metrics.register_counts

    # Risk & KRI metrics (skipped when caller lacks risks:read)
    risk_count: int | None = None
    high_risk_count: int | None = None
    kri_count: int | None = None
    kri_monitoring_counts: dict[str, int] | None = None
    risk_distribution: RiskDistribution | None = None
    risk_by_status: dict[str, int] | None = None
    if can_read_risks:
        risk_visibility = await risk_visibility_clause(db, current_user, department_id=department_id)
        kri_visibility = await kri_visibility_clause(db, current_user, department_id=department_id)

        active_risk_scores = list(
            (
                await db.execute(
                    select(Risk.net_score).where(
                        Risk.department_id == department_id,
                        Risk.live(),
                        Risk.status == RiskStatus.active.value,
                        risk_visibility,
                    )
                )
            ).scalars()
        )
        risk_count = len(active_risk_scores)
        high_risk_min_net_score = await get_config_int(
            db,
            "high_risk_min_net_score",
            ConfigDefaults.HIGH_RISK_MIN_NET_SCORE,
        )
        high_risk_count = int(
            (
                await db.execute(
                    select(func.count(Risk.id)).where(
                        and_(
                            Risk.department_id == department_id,
                            Risk.live(),
                            Risk.net_score >= high_risk_min_net_score,
                            risk_visibility,
                        )
                    )
                )
            ).scalar()
            or 0
        )

        # Single GROUP BY query for KRI count + all 5 monitoring statuses
        kri_monitoring_config = await get_kri_monitoring_config(db)
        kri_status_cases: list[tuple[Any, str]] = []
        for monitoring_status in KRIMonitoringStatus:
            filtered = apply_kri_monitoring_status_filter(
                select(KeyRiskIndicator.id),
                monitoring_status=monitoring_status,
                today=now.date(),
                warning_upper_margin_ratio=kri_monitoring_config.warning_upper_margin_ratio,
            )
            if filtered.whereclause is not None:
                kri_status_cases.append((filtered.whereclause, monitoring_status.value))

        status_bucket = case(*kri_status_cases, else_=None).label("monitoring_status")
        kri_status_rows = (
            await db.execute(
                select(status_bucket, func.count(KeyRiskIndicator.id))
                .select_from(KeyRiskIndicator)
                .join(Risk)
                .where(
                    and_(
                        Risk.department_id == department_id,
                        live_clause(),
                        kri_visibility,
                    )
                )
                .group_by(status_bucket)
            )
        ).all()
        kri_monitoring_counts = {monitoring_status.value: 0 for monitoring_status in KRIMonitoringStatus}
        kri_total = 0
        for bucket, count in kri_status_rows:
            bucket_count = int(count or 0)
            kri_total += bucket_count
            if bucket in kri_monitoring_counts:
                kri_monitoring_counts[bucket] = bucket_count
        kri_count = kri_total

        risk_parameters = ict_metrics.parameters or await load_ict_workbook_parameter_set(db)
        net_band_counts = Counter(
            risk_net_band(
                score,
                medium_from=int(risk_parameters.value("P_RizStr")),
                high_from=int(risk_parameters.value("P_RizVys")),
                critical_from=int(risk_parameters.value("P_RizKrit")),
            )
            for score in active_risk_scores
        )
        risk_distribution = RiskDistribution(
            low=net_band_counts.get(RISK_BANDS[0], 0),
            medium=net_band_counts.get(RISK_BANDS[1], 0),
            high=net_band_counts.get(RISK_BANDS[2], 0),
            critical=net_band_counts.get(RISK_BANDS[3], 0),
        )

        # Risk by status (single grouped query)
        risk_by_status_stmt = (
            select(Risk.status, func.count(Risk.id))
            .where(
                and_(
                    Risk.department_id == department_id,
                    Risk.live(),
                    risk_visibility,
                )
            )
            .group_by(Risk.status)
        )
        risk_by_status = {row[0]: row[1] for row in (await db.execute(risk_by_status_stmt)).all() if row[1] > 0}

    # Control metrics (skipped when caller lacks controls:read)
    control_count: int | None = None
    attention_control_count: int | None = None
    control_stats: ControlStats | None = None
    recent_executions: list[RecentExecution] | None = None
    if can_read_controls:
        control_visibility = control_visibility_clause(current_user, department_id=department_id)
        control_count = int(
            (
                await db.execute(
                    select(func.count(Control.id)).where(
                        Control.department_id == department_id,
                        Control.live(),
                        control_visibility,
                    )
                )
            ).scalar()
            or 0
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

        control_stats = ControlStats(total=control_count, active=0, inactive=0, by_form={}, by_frequency={})

        control_status_stmt = (
            select(Control.status, func.count(Control.id))
            .where(
                and_(
                    Control.department_id == department_id,
                    Control.live(),
                    Control.status.in_([ControlStatus.active.value, ControlStatus.inactive.value]),
                    control_visibility,
                )
            )
            .group_by(Control.status)
        )
        status_counts = {row[0]: row[1] for row in (await db.execute(control_status_stmt)).all()}
        control_stats.active = int(status_counts.get(ControlStatus.active.value, 0))
        control_stats.inactive = int(status_counts.get(ControlStatus.inactive.value, 0))

        control_form_stmt = (
            select(Control.control_form, func.count(Control.id))
            .where(
                Control.department_id == department_id,
                Control.live(),
                control_visibility,
            )
            .group_by(Control.control_form)
        )
        control_stats.by_form = {
            row[0]: row[1] for row in (await db.execute(control_form_stmt)).all() if row[0] and row[1] > 0
        }

        control_frequency_stmt = (
            select(Control.frequency, func.count(Control.id))
            .where(
                Control.department_id == department_id,
                Control.live(),
                control_visibility,
            )
            .group_by(Control.frequency)
        )
        control_stats.by_frequency = {
            row[0]: row[1] for row in (await db.execute(control_frequency_stmt)).all() if row[0] and row[1] > 0
        }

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

    # Issue metrics (skipped when caller lacks issues:read; consolidated into 1 query)
    issue_count: int | None = None
    open_issue_count: int | None = None
    overdue_issue_count: int | None = None
    if can_read_issues:
        issue_scope = await get_issue_scope_clause(db, current_user)
        issue_visibility = true() if issue_scope is None else issue_scope
        issue_row = (
            await db.execute(
                select(
                    func.count(Issue.id),
                    func.coalesce(func.sum(case((Issue.status == IssueStatus.open.value, 1), else_=0)), 0),
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    and_(
                                        Issue.status != IssueStatus.closed.value,
                                        Issue.due_at.is_not(None),
                                        Issue.due_at < now,
                                    ),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                ).where(
                    Issue.department_id == department_id,
                    issue_visibility,
                )
            )
        ).one()
        issue_count = int(issue_row[0] or 0)
        open_issue_count = int(issue_row[1] or 0)
        overdue_issue_count = int(issue_row[2] or 0)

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
        process_count=register_counts.process_count if can_read_processes else None,
        critical_process_count=register_counts.critical_process_count if can_read_processes else None,
        cif_process_count=register_counts.cif_process_count if can_read_processes else None,
        process_accountability_gap_count=(
            ict_metrics.process_accountability_gap_count if can_read_processes else None
        ),
        asset_count=register_counts.asset_count if can_read_assets else None,
        critical_asset_count=register_counts.critical_asset_count if can_read_assets else None,
        legacy_asset_count=register_counts.legacy_asset_count if can_read_assets else None,
        asset_accountability_gap_count=(
            ict_metrics.asset_accountability_gap_count if can_read_assets else None
        ),
        vendor_count=ict_metrics.vendor_count if can_read_vendors else None,
        critical_vendor_count=ict_metrics.critical_vendor_count if can_read_vendors else None,
        dora_vendor_count=ict_metrics.dora_vendor_count if can_read_vendors else None,
        significant_vendor_count=ict_metrics.significant_vendor_count if can_read_vendors else None,
        risk_distribution=risk_distribution,
        risk_by_status=risk_by_status,
        control_stats=control_stats,
        recent_executions=recent_executions,
    )
