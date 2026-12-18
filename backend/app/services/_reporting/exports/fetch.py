from collections import Counter
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.mappers.risk import risk_summary_load_options
from app.core.activity_redaction import REDACTED_VALUE
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.permissions import (
    can_access_department_id,
    control_visibility_clause,
    get_issue_scope_clause,
    kri_visibility_clause,
    risk_visibility_clause,
    vendor_visibility_clause,
)
from app.models import (
    Control,
    ControlExecution,
    Issue,
    IssueException,
    IssueLink,
    IssueRemediationPlan,
    KeyRiskIndicator,
    Risk,
    User,
    Vendor,
)
from app.models.activity_log import ActivityAction, ActivityEntityType, ActivityLog
from app.models.issue import IssueSeverity, IssueStatus
from app.models.kri_history import KRIValueHistory
from app.models.risk import ControlRiskLink
from app.services._monitoring_status import classify_kri_breach
from app.services.export_snapshot_service import ExportSnapshotService
from app.services.issue_visibility_service import issue_severity_clause, unsuppressed_issue_clause
from app.services.report_export_limits import (
    MAX_SYNC_EXPORT_RELATED_ROWS,
    enforce_sync_export_row_limit,
    execute_bounded_export_query,
    preflight_export_query,
)

from .shared import _safe_int


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _parse_iso_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        coerced = coerce_utc(value)
        return coerced.date() if coerced is not None else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text)
        except ValueError:
            parsed_dt = ExportSnapshotService._parse_datetime(text)
            return parsed_dt.date() if parsed_dt is not None else None
    return None


async def _fetch_risks_for_export(
    db: AsyncSession,
    *,
    current_user: User,
    department_id: int | None,
    extra_ids: set[int] | None = None,
) -> list[Risk]:
    id_query = select(Risk.id)
    query = select(Risk).options(*risk_summary_load_options()).order_by(Risk.id.asc())

    visibility_clause = await risk_visibility_clause(db, current_user, department_id=department_id)
    if (
        department_id is not None
        and extra_ids
        and visibility_clause is not None
        and can_access_department_id(current_user, department_id)
    ):
        base_visibility = await risk_visibility_clause(db, current_user, department_id=None)
        combined = or_(visibility_clause, Risk.id.in_(sorted(extra_ids)))
        visibility_clause = and_(base_visibility, combined) if base_visibility is not None else combined

    if visibility_clause is not None:
        id_query = id_query.where(visibility_clause)
        query = query.where(visibility_clause)

    risk_ids = await preflight_export_query(db, id_query.order_by(Risk.id.asc()))
    if risk_ids:
        await preflight_export_query(
            db,
            select(KeyRiskIndicator.id).where(
                KeyRiskIndicator.risk_id.in_(risk_ids),
                KeyRiskIndicator.is_archived.is_(False),
            ),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )
        await preflight_export_query(
            db,
            select(ControlRiskLink.id).where(ControlRiskLink.risk_id.in_(risk_ids)),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )
    return await execute_bounded_export_query(db, query)


async def _fetch_controls_for_export(
    db: AsyncSession,
    *,
    current_user: User,
    department_id: int | None,
    extra_ids: set[int] | None = None,
) -> list[Control]:
    id_query = select(Control.id)
    query = select(Control).order_by(Control.id.asc())

    visibility_clause = control_visibility_clause(current_user, department_id=department_id)
    if (
        department_id is not None
        and extra_ids
        and visibility_clause is not None
        and can_access_department_id(current_user, department_id)
    ):
        base_visibility = control_visibility_clause(current_user, department_id=None)
        combined = or_(visibility_clause, Control.id.in_(sorted(extra_ids)))
        visibility_clause = and_(base_visibility, combined) if base_visibility is not None else combined

    if visibility_clause is not None:
        id_query = id_query.where(visibility_clause)
        query = query.where(visibility_clause)

    # Control executions are aggregated per-control via SQL window query in
    # _apply_control_executions_as_of (bounded to <= as_of cutoff, never loading
    # unbounded execution histories into memory).
    query = query.options(
        selectinload(Control.department),
        selectinload(Control.control_owner),
        selectinload(Control.risk_links).selectinload(ControlRiskLink.risk).selectinload(Risk.department),
        selectinload(Control.risk_links).selectinload(ControlRiskLink.risk).selectinload(Risk.owner),
    )

    control_ids = await preflight_export_query(db, id_query.order_by(Control.id.asc()))
    if control_ids:
        await preflight_export_query(
            db,
            select(ControlRiskLink.id).where(ControlRiskLink.control_id.in_(control_ids)),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )
    return await execute_bounded_export_query(db, query)


async def _fetch_kris_for_export(
    db: AsyncSession,
    *,
    current_user: User,
    department_id: int | None,
    extra_risk_ids: set[int] | None = None,
    extra_kri_ids: set[int] | None = None,
) -> list[KeyRiskIndicator]:
    id_query = select(KeyRiskIndicator.id).join(Risk)
    query = select(KeyRiskIndicator).join(Risk).order_by(KeyRiskIndicator.id.asc())

    visibility_clause = await kri_visibility_clause(db, current_user, department_id=department_id)
    if (
        department_id is not None
        and (extra_risk_ids or extra_kri_ids)
        and visibility_clause is not None
        and can_access_department_id(current_user, department_id)
    ):
        base_visibility = await kri_visibility_clause(db, current_user, department_id=None)
        extra_clauses = []
        if extra_risk_ids:
            extra_clauses.append(KeyRiskIndicator.risk_id.in_(sorted(extra_risk_ids)))
        if extra_kri_ids:
            extra_clauses.append(KeyRiskIndicator.id.in_(sorted(extra_kri_ids)))
        combined = or_(visibility_clause, *extra_clauses)
        visibility_clause = and_(base_visibility, combined) if base_visibility is not None else combined

    if visibility_clause is not None:
        id_query = id_query.where(visibility_clause)
        query = query.where(visibility_clause)

    query = query.options(
        selectinload(KeyRiskIndicator.reporting_owner),
        selectinload(KeyRiskIndicator.risk).selectinload(Risk.department),
        selectinload(KeyRiskIndicator.risk).selectinload(Risk.owner),
    )

    await preflight_export_query(db, id_query.order_by(KeyRiskIndicator.id.asc()))
    return await execute_bounded_export_query(db, query)


async def _fetch_vendors_for_export(
    db: AsyncSession,
    *,
    current_user: User,
    department_id: int | None,
    extra_ids: set[int] | None = None,
) -> list[Vendor]:
    id_query = select(Vendor.id)
    query = select(Vendor).order_by(Vendor.id.asc())

    visibility_clause = vendor_visibility_clause(current_user, department_id=department_id)
    if (
        department_id is not None
        and extra_ids
        and visibility_clause is not None
        and can_access_department_id(current_user, department_id)
    ):
        base_visibility = vendor_visibility_clause(current_user, department_id=None)
        combined = or_(visibility_clause, Vendor.id.in_(sorted(extra_ids)))
        visibility_clause = and_(base_visibility, combined) if base_visibility is not None else combined

    if visibility_clause is not None:
        id_query = id_query.where(visibility_clause)
        query = query.where(visibility_clause)

    query = query.options(selectinload(Vendor.department), selectinload(Vendor.outsourcing_owner))
    await preflight_export_query(db, id_query.order_by(Vendor.id.asc()))
    return await execute_bounded_export_query(db, query)


async def _apply_control_executions_as_of(
    db: AsyncSession,
    rows: list[dict[str, Any]],
    as_of_date: date,
) -> list[dict[str, Any]]:
    """Populate each control's latest execution and execution count as of ``as_of_date``."""
    enforce_sync_export_row_limit(len(rows))
    control_ids = sorted({int(r["id"]) for r in rows if r.get("id") is not None})
    if not control_ids:
        return rows

    cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
    ranked_executions = (
        select(
            ControlExecution.control_id.label("control_id"),
            ControlExecution.result.label("result"),
            ControlExecution.executed_at.label("executed_at"),
            func.row_number()
            .over(
                partition_by=ControlExecution.control_id,
                order_by=(
                    ControlExecution.executed_at.desc(),
                    ControlExecution.id.desc(),
                ),
            )
            .label("execution_rank"),
            func.count(ControlExecution.id)
            .over(partition_by=ControlExecution.control_id)
            .label("execution_count"),
        )
        .where(
            ControlExecution.control_id.in_(control_ids),
            ControlExecution.executed_at <= cutoff,
        )
        .subquery()
    )
    result = await db.execute(
        select(
            ranked_executions.c.control_id,
            ranked_executions.c.result,
            ranked_executions.c.executed_at,
            ranked_executions.c.execution_count,
        ).where(ranked_executions.c.execution_rank == 1)
    )
    latest_by_control = {
        int(control_id): (exec_result, coerce_utc(executed_at), int(exec_count or 0))
        for control_id, exec_result, executed_at, exec_count in result.all()
    }

    for row in rows:
        control_id = _safe_int(row.get("id"))
        summary = latest_by_control.get(control_id) if control_id is not None else None
        if summary is None:
            row["latest_execution_result"] = None
            row["latest_executed_at"] = None
            row["execution_log_count"] = 0
        else:
            exec_result, executed_at, exec_count = summary
            row["latest_execution_result"] = exec_result
            row["latest_executed_at"] = executed_at
            row["execution_log_count"] = exec_count
    return rows


async def _recompute_risk_counts_as_of(
    db: AsyncSession,
    rows: list[dict[str, Any]],
    as_of_date: date,
) -> list[dict[str, Any]]:
    """Recompute ``control_count`` and active ``kri_count`` as of ``as_of_date``."""
    cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
    if cutoff >= utc_now() or not rows:
        return rows

    enforce_sync_export_row_limit(len(rows))
    risk_ids = sorted({int(r["id"]) for r in rows if r.get("id") is not None})
    if not risk_ids:
        return rows
    risk_id_set = set(risk_ids)

    # 1) Historical control_count: links existing on or before cutoff whose
    # linked Control also existed on or before cutoff.
    link_result = await db.execute(
        select(
            ControlRiskLink.risk_id,
            ControlRiskLink.control_id,
            ControlRiskLink.created_at,
            Control.created_at,
        )
        .join(Control, Control.id == ControlRiskLink.control_id)
        .where(ControlRiskLink.risk_id.in_(risk_ids))
        .limit(MAX_SYNC_EXPORT_RELATED_ROWS + 1)
    )
    link_records = link_result.all()
    enforce_sync_export_row_limit(len(link_records), maximum=MAX_SYNC_EXPORT_RELATED_ROWS)

    candidate_links: list[tuple[int, int]] = []
    candidate_control_ids: set[int] = set()
    for risk_id, control_id, link_created_at, control_created_at in link_records:
        link_dt = coerce_utc(link_created_at)
        ctrl_dt = coerce_utc(control_created_at)
        if (link_dt is not None and link_dt > cutoff) or (ctrl_dt is not None and ctrl_dt > cutoff):
            continue
        cid = int(control_id)
        candidate_links.append((int(risk_id), cid))
        candidate_control_ids.add(cid)

    post_cutoff_created_controls: set[int] = set()
    if candidate_control_ids:
        created_ctrl_logs = await db.execute(
            select(ActivityLog.entity_id)
            .where(
                ActivityLog.entity_type == ActivityEntityType.CONTROL.value,
                ActivityLog.action == ActivityAction.CREATE.value,
                ActivityLog.entity_id.in_(sorted(candidate_control_ids)),
                ActivityLog.created_at > cutoff,
            )
            .distinct()
        )
        post_cutoff_created_controls = {int(cid) for cid in created_ctrl_logs.scalars().all()}

    control_counts: Counter[int] = Counter()
    for risk_id, cid in candidate_links:
        if cid not in post_cutoff_created_controls:
            control_counts[risk_id] += 1

    # 2) Historical active kri_count: replay KRIs currently under these risks
    # plus any KRIs reassigned away from these risks after cutoff.
    risk_id_strings = [str(rid) for rid in risk_ids]
    reassigned_kri_ids = await execute_bounded_export_query(
        db,
        select(ActivityLog.entity_id)
        .where(
            ActivityLog.entity_type == ActivityEntityType.KRI.value,
            ActivityLog.action == ActivityAction.UPDATE.value,
            ActivityLog.created_at > cutoff,
            ActivityLog.changes.is_not(None),
            ActivityLog.changes[("risk_id", "old")].as_string().in_(risk_id_strings),
        )
        .distinct()
        .order_by(ActivityLog.entity_id.asc()),
        maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
    )
    extra_kri_ids = {int(kri_id) for kri_id in reassigned_kri_ids}

    kri_filter: Any = KeyRiskIndicator.risk_id.in_(risk_ids)
    if extra_kri_ids:
        kri_filter = or_(kri_filter, KeyRiskIndicator.id.in_(sorted(extra_kri_ids)))

    kri_result = await db.execute(
        select(
            KeyRiskIndicator.id,
            KeyRiskIndicator.risk_id,
            KeyRiskIndicator.is_archived,
            KeyRiskIndicator.created_at,
        )
        .where(kri_filter)
        .limit(MAX_SYNC_EXPORT_RELATED_ROWS + 1)
    )
    kri_records = kri_result.all()
    enforce_sync_export_row_limit(len(kri_records), maximum=MAX_SYNC_EXPORT_RELATED_ROWS)

    kri_counts: Counter[int] = Counter()
    if kri_records:
        kri_rows = [
            {
                "id": int(kri_id),
                "risk_id": int(risk_id),
                "is_archived": bool(is_archived),
                "created_at": created_at,
            }
            for kri_id, risk_id, is_archived, created_at in kri_records
        ]
        replayed_kris = await ExportSnapshotService.apply_as_of_snapshot(
            db,
            rows=kri_rows,
            entity_type=ActivityEntityType.KRI,
            as_of_date=as_of_date,
        )
        for item in replayed_kris:
            replayed_risk_id = _safe_int(item.get("risk_id"))
            if replayed_risk_id in risk_id_set and item.get("is_archived") is False:
                kri_counts[replayed_risk_id] += 1

    for row in rows:
        risk_id = _safe_int(row.get("id"))
        if risk_id is None:
            continue
        row["control_count"] = control_counts.get(risk_id, 0)
        row["kri_count"] = kri_counts.get(risk_id, 0)
    return rows


async def _apply_kri_history_as_of(
    db: AsyncSession,
    rows: list[dict[str, Any]],
    as_of_date: date,
) -> list[dict[str, Any]]:
    enforce_sync_export_row_limit(len(rows))
    kri_ids = sorted({int(r["id"]) for r in rows if r.get("id") is not None})
    if not kri_ids:
        return rows

    as_of_cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
    ranked_history = (
        select(
            KRIValueHistory.id.label("history_id"),
            func.row_number()
            .over(
                partition_by=KRIValueHistory.kri_id,
                order_by=(
                    KRIValueHistory.period_end.desc(),
                    KRIValueHistory.recorded_at.desc(),
                    KRIValueHistory.id.desc(),
                ),
            )
            .label("history_rank"),
        )
        .where(KRIValueHistory.kri_id.in_(kri_ids), KRIValueHistory.period_end <= as_of_date)
        .subquery()
    )
    result = await db.execute(
        select(KRIValueHistory)
        .join(ranked_history, KRIValueHistory.id == ranked_history.c.history_id)
        .where(ranked_history.c.history_rank == 1)
    )
    history_rows = result.scalars().all()
    latest = {item.kri_id: item for item in history_rows}

    future_result = await db.execute(
        select(KRIValueHistory.kri_id, KRIValueHistory.value)
        .where(KRIValueHistory.kri_id.in_(kri_ids), KRIValueHistory.period_end > as_of_date)
        .distinct()
    )
    future_history_kri_ids: set[int] = set()
    future_values_by_kri: dict[int, set[float]] = {}
    for future_kri_id, future_value in future_result.all():
        cid = int(future_kri_id)
        future_history_kri_ids.add(cid)
        parsed_value = _safe_float(future_value)
        if parsed_value is not None:
            future_values_by_kri.setdefault(cid, set()).add(parsed_value)

    for row in rows:
        kri_id = _safe_int(row.get("id"))
        entry = latest.get(kri_id)
        if entry is not None:
            row["current_value"] = entry.value
            row["lower_limit"] = entry.lower_limit
            row["upper_limit"] = entry.upper_limit
            row["unit"] = entry.unit
            row["breach_status"] = entry.breach_status
            row["last_period_end"] = entry.period_end
            row["last_reported_at"] = entry.recorded_at
            continue

        # No KRIValueHistory row existed on or before as_of_date.
        last_reported_at = row.get("last_reported_at")
        if last_reported_at == REDACTED_VALUE:
            row["last_reported_at"] = None
        else:
            parsed_reported_at = ExportSnapshotService._parse_datetime(last_reported_at)
            if parsed_reported_at is not None and parsed_reported_at > as_of_cutoff:
                row["last_reported_at"] = None

        if kri_id in future_history_kri_ids:
            # Post-cutoff submissions exist without any prior history: never
            # carry a future breach, value, or post-cutoff period back to as_of_date.
            row["breach_status"] = None
            cleared_future_period = False
            parsed_period_end = _parse_iso_date(row.get("last_period_end"))
            if parsed_period_end is not None and parsed_period_end > as_of_date:
                row["last_period_end"] = None
                row["last_reported_at"] = None
                cleared_future_period = True
            current_val = _safe_float(row.get("current_value"))
            if (
                row.get("current_value") == REDACTED_VALUE
                or cleared_future_period
                or (
                    kri_id is not None
                    and current_val is not None
                    and current_val in future_values_by_kri.get(kri_id, set())
                )
            ):
                row["current_value"] = None
            continue

        # No submission history exists at all: recompute breach_status from the
        # replayed values rather than keeping a stale current-day status.
        current_value = _safe_float(row.get("current_value"))
        lower_limit = _safe_float(row.get("lower_limit"))
        upper_limit = _safe_float(row.get("upper_limit"))
        if current_value is None or lower_limit is None or upper_limit is None:
            row["breach_status"] = None
        else:
            row["breach_status"] = classify_kri_breach(
                current_value=current_value,
                lower_limit=lower_limit,
                upper_limit=upper_limit,
            )

    return rows


async def _fetch_issues_for_export(
    db: AsyncSession,
    *,
    current_user: User,
    department_id: int | None,
    status_filter: IssueStatus | None,
    severity_filter: IssueSeverity | None,
    severity_group: Literal["high_critical"] | None,
    owner_user_id: int | None,
    exclude_active_exceptions: bool,
) -> list[Issue]:
    conditions = []

    scope_clause = await get_issue_scope_clause(db, current_user)
    if scope_clause is not None:
        conditions.append(scope_clause)
    if department_id is not None:
        conditions.append(Issue.department_id == department_id)
    if status_filter is not None:
        conditions.append(Issue.status == status_filter.value)
    severity_clause = issue_severity_clause(severity_filter, severity_group)
    if severity_clause is not None:
        conditions.append(severity_clause)
    if owner_user_id is not None:
        conditions.append(Issue.owner_user_id == owner_user_id)
    if exclude_active_exceptions:
        conditions.append(unsuppressed_issue_clause(utc_now()))

    id_query = select(Issue.id).where(*conditions).order_by(Issue.id.asc())
    issue_ids = await preflight_export_query(db, id_query)
    if issue_ids:
        await preflight_export_query(
            db,
            select(IssueLink.id).where(IssueLink.issue_id.in_(issue_ids)),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )
        await preflight_export_query(
            db,
            select(IssueException.id).where(IssueException.issue_id.in_(issue_ids)),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )
        await preflight_export_query(
            db,
            select(ControlRiskLink.id)
            .join(IssueLink, IssueLink.control_id == ControlRiskLink.control_id)
            .where(IssueLink.issue_id.in_(issue_ids))
            .distinct(),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )
        await preflight_export_query(
            db,
            select(ControlRiskLink.id)
            .join(ControlExecution, ControlExecution.control_id == ControlRiskLink.control_id)
            .join(IssueLink, IssueLink.execution_id == ControlExecution.id)
            .where(IssueLink.issue_id.in_(issue_ids))
            .distinct(),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )

    query = select(Issue).where(*conditions).options(
        selectinload(Issue.department),
        selectinload(Issue.owner),
        selectinload(Issue.links).selectinload(IssueLink.risk),
        selectinload(Issue.links)
        .selectinload(IssueLink.control)
        .selectinload(Control.risk_links)
        .selectinload(ControlRiskLink.risk),
        selectinload(Issue.links)
        .selectinload(IssueLink.execution)
        .selectinload(ControlExecution.control)
        .selectinload(Control.risk_links)
        .selectinload(ControlRiskLink.risk),
        selectinload(Issue.links).selectinload(IssueLink.kri).selectinload(KeyRiskIndicator.risk),
        selectinload(Issue.links).selectinload(IssueLink.vendor),
        selectinload(Issue.remediation_plan).selectinload(IssueRemediationPlan.owner),
        selectinload(Issue.exceptions),
    )
    return await execute_bounded_export_query(db, query.order_by(Issue.id.asc()))
