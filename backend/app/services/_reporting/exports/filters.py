from datetime import date
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import coerce_utc, utc_now
from app.core.permissions import get_user_department_ids, risk_cross_ownership_clause
from app.models import Control, KeyRiskIndicator, Risk, User
from app.models.activity_log import ActivityAction, ActivityEntityType, ActivityLog
from app.models.risk import ControlRiskLink
from app.services.export_snapshot_service import ExportSnapshotService
from app.services.kri_populations import is_due_soon, is_live, is_overdue
from app.services.report_export_limits import (
    MAX_SYNC_EXPORT_RELATED_ROWS,
    enforce_sync_export_row_limit,
    execute_bounded_export_query,
)

from .kri_population import population_state
from .shared import ControlMonitoringExportStatus, KRIExportStatus, KRIMonitoringExportStatus, _contains, _safe_int


def _prefilter_department_id_for_as_of(as_of_date: date, department_id: int | None) -> int | None:
    if department_id is not None and as_of_date < utc_now().date():
        return None
    return department_id


async def _historical_department_candidate_ids(
    db: AsyncSession,
    *,
    entity_type: ActivityEntityType,
    department_id: int | None,
    as_of_date: date,
) -> set[int]:
    """Return entity IDs that left ``department_id`` after ``as_of_date``.

    Keeping SQL department pre-filtering active and unioning only historically
    moved entity IDs avoids loading unrelated departments (which would hit the
    1,000-row synchronous export cap) while still reconstructing historical
    department membership accurately.
    """
    if department_id is None or as_of_date >= utc_now().date():
        return set()

    cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
    candidate_ids = await execute_bounded_export_query(
        db,
        select(ActivityLog.entity_id)
        .where(
            ActivityLog.entity_type == entity_type.value,
            ActivityLog.action == ActivityAction.UPDATE.value,
            ActivityLog.created_at > cutoff,
            ActivityLog.changes.is_not(None),
            ActivityLog.changes[("department_id", "old")].as_string() == str(department_id),
        )
        .distinct()
        .order_by(ActivityLog.entity_id.asc()),
        maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
    )
    return {int(entity_id) for entity_id in candidate_ids}


async def _historical_reassigned_kri_ids(
    db: AsyncSession,
    *,
    as_of_date: date,
) -> set[int]:
    """Return KRI IDs whose parent ``risk_id`` changed after ``as_of_date``."""
    if as_of_date >= utc_now().date():
        return set()

    cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
    candidate_ids = await execute_bounded_export_query(
        db,
        select(ActivityLog.entity_id)
        .where(
            ActivityLog.entity_type == ActivityEntityType.KRI.value,
            ActivityLog.action == ActivityAction.UPDATE.value,
            ActivityLog.created_at > cutoff,
            ActivityLog.changes.is_not(None),
            or_(
                ActivityLog.changes[("risk_id", "old")].as_string().is_not(None),
                ActivityLog.changes[("risk_id", "new")].as_string().is_not(None),
            ),
        )
        .distinct()
        .order_by(ActivityLog.entity_id.asc()),
        maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
    )
    return {int(entity_id) for entity_id in candidate_ids}


def _filter_rows_by_final_scope(
    rows: list[dict[str, Any]],
    *,
    current_user: User,
    department_id: int | None,
    owner_field: str | None,
    extra_visible_ids: set[int] | None = None,
    extra_visible_id_field: str = "id",
    exclude_unassigned_for_scoped: bool = False,
) -> list[dict[str, Any]]:
    dept_ids = get_user_department_ids(current_user)
    if dept_ids is None:
        if department_id is None:
            return rows
        return [row for row in rows if _safe_int(row.get("department_id")) == department_id]

    if department_id is not None:
        return [row for row in rows if _safe_int(row.get("department_id")) == department_id]

    scoped_dept_ids = set(dept_ids)
    visible_ids = extra_visible_ids or set()
    filtered: list[dict[str, Any]] = []
    for row in rows:
        raw_department_id = row.get("department_id")
        if exclude_unassigned_for_scoped and raw_department_id is None:
            continue
        row_dept_id = _safe_int(raw_department_id)
        if row_dept_id in scoped_dept_ids:
            filtered.append(row)
            continue
        if owner_field is not None and _safe_int(row.get(owner_field)) == current_user.id:
            filtered.append(row)
            continue
        if _safe_int(row.get(extra_visible_id_field)) in visible_ids:
            filtered.append(row)
    return filtered


async def _get_cross_owned_candidate_risk_ids(
    db: AsyncSession,
    rows: list[dict[str, Any]],
    *,
    current_user: User,
    risk_id_field: str,
    as_of_date: date | None = None,
) -> set[int]:
    candidate_ids = {
        candidate_id
        for row in rows
        if (candidate_id := _safe_int(row.get(risk_id_field))) is not None
    }
    if not candidate_ids:
        return set()
    query = select(Risk.id).where(
        Risk.id.in_(candidate_ids),
        risk_cross_ownership_clause(current_user.id, Risk.id),
    )
    current_cross_owned_ids = set(await execute_bounded_export_query(db, query))
    if not current_cross_owned_ids or as_of_date is None or as_of_date >= utc_now().date():
        return current_cross_owned_ids

    # Current cross-ownership remains a hard upper bound (preserving the 3e
    # scope-exit contract so currently forbidden risks are never resurrected).
    # For historical exports, additionally require that cross-ownership also
    # existed as of ``as_of_date`` so post-cutoff ownership gains do not leak
    # historically foreign rows.
    cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
    historical_ids: set[int] = set()

    kri_result = await db.execute(
        select(
            KeyRiskIndicator.id,
            KeyRiskIndicator.risk_id,
            KeyRiskIndicator.reporting_owner_id,
            KeyRiskIndicator.is_archived,
            KeyRiskIndicator.created_at,
        )
        .where(KeyRiskIndicator.risk_id.in_(current_cross_owned_ids))
        .limit(MAX_SYNC_EXPORT_RELATED_ROWS + 1)
    )
    kri_records = kri_result.all()
    enforce_sync_export_row_limit(len(kri_records), maximum=MAX_SYNC_EXPORT_RELATED_ROWS)
    if kri_records:
        kri_rows = [
            {
                "id": int(kri_id),
                "risk_id": int(risk_id),
                "reporting_owner_id": reporting_owner_id,
                "is_archived": bool(is_archived),
                "created_at": created_at,
            }
            for kri_id, risk_id, reporting_owner_id, is_archived, created_at in kri_records
        ]
        replayed_kris = await ExportSnapshotService.apply_as_of_snapshot(
            db,
            rows=kri_rows,
            entity_type=ActivityEntityType.KRI,
            as_of_date=as_of_date,
        )
        for item in replayed_kris:
            replayed_risk_id = _safe_int(item.get("risk_id"))
            if (
                replayed_risk_id in current_cross_owned_ids
                and _safe_int(item.get("reporting_owner_id")) == current_user.id
                and item.get("is_archived") is False
            ):
                historical_ids.add(replayed_risk_id)

    remaining_ids = current_cross_owned_ids - historical_ids
    if remaining_ids:
        link_result = await db.execute(
            select(
                ControlRiskLink.risk_id,
                ControlRiskLink.created_at,
                Control.id,
                Control.control_owner_id,
                Control.created_at,
            )
            .join(Control, Control.id == ControlRiskLink.control_id)
            .where(ControlRiskLink.risk_id.in_(remaining_ids))
            .limit(MAX_SYNC_EXPORT_RELATED_ROWS + 1)
        )
        link_records = link_result.all()
        enforce_sync_export_row_limit(len(link_records), maximum=MAX_SYNC_EXPORT_RELATED_ROWS)

        pre_cutoff_links: list[tuple[int, int]] = []
        controls_by_id: dict[int, dict[str, Any]] = {}
        for risk_id, link_created_at, control_id, control_owner_id, control_created_at in link_records:
            link_dt = coerce_utc(link_created_at)
            if link_dt is not None and link_dt > cutoff:
                continue
            cid = int(control_id)
            pre_cutoff_links.append((int(risk_id), cid))
            if cid not in controls_by_id:
                controls_by_id[cid] = {
                    "id": cid,
                    "control_owner_id": control_owner_id,
                    "created_at": control_created_at,
                }

        if controls_by_id:
            replayed_controls = await ExportSnapshotService.apply_as_of_snapshot(
                db,
                rows=list(controls_by_id.values()),
                entity_type=ActivityEntityType.CONTROL,
                as_of_date=as_of_date,
            )
            owned_control_ids = {
                int(item["id"])
                for item in replayed_controls
                if _safe_int(item.get("control_owner_id")) == current_user.id
            }
            for risk_id, cid in pre_cutoff_links:
                if cid in owned_control_ids:
                    historical_ids.add(risk_id)

    return historical_ids


def _normalize_kri_status(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for row in rows:
        row["status"] = "active" if is_live(population_state(row)) else "archived"
    return rows


def _normalize_vendor_status(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for row in rows:
        row["status"] = "archived" if bool(row.get("is_archived")) else "active"
    return rows


def _filter_rows_by_control_criteria(
    rows: list[dict[str, Any]],
    *,
    status_filter: str | None,
    monitoring_status_filter: ControlMonitoringExportStatus | None,
    search: str | None,
) -> list[dict[str, Any]]:
    filtered = rows
    if status_filter:
        if status_filter == "archived":
            filtered = [r for r in filtered if bool(r.get("is_archived"))]
        else:
            filtered = [r for r in filtered if str(r.get("status")) == status_filter and not bool(r.get("is_archived"))]
    else:
        filtered = [r for r in filtered if not bool(r.get("is_archived"))]

    if search:
        needle = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if any(
                _contains(r.get(field), needle)
                for field in (
                    "name",
                    "description",
                    "department_name",
                    "risk_name",
                    "risk_id_code",
                    "risk_department_name",
                )
            )
        ]

    if monitoring_status_filter:
        filtered = [r for r in filtered if str(r.get("monitoring_status")) == monitoring_status_filter]

    return sorted(filtered, key=lambda x: str(x.get("name") or ""))


def _filter_rows_by_kri_criteria(
    rows: list[dict[str, Any]],
    *,
    status_filter: KRIExportStatus,
    monitoring_status_filter: KRIMonitoringExportStatus | None,
    timeliness_status_filter: str | None,
    search: str | None,
    as_of_date: date,
) -> list[dict[str, Any]]:
    filtered = rows

    if status_filter == "archived":
        filtered = [r for r in filtered if not is_live(population_state(r))]
    else:
        filtered = [r for r in filtered if is_live(population_state(r))]

    if status_filter == "within":
        filtered = [r for r in filtered if str(r.get("breach_status")) == "within"]
    elif status_filter == "breach":
        filtered = [r for r in filtered if str(r.get("breach_status")) in {"below", "above"}]
    elif status_filter == "overdue":
        filtered = [r for r in filtered if is_overdue(population_state(r), today=as_of_date)]

    if search:
        needle = search.strip().lower()
        filtered = [r for r in filtered if _contains(r.get("metric_name"), needle)]

    if monitoring_status_filter:
        filtered = [r for r in filtered if str(r.get("monitoring_status")) == monitoring_status_filter]

    if timeliness_status_filter == "due_soon":
        filtered = [r for r in filtered if is_due_soon(population_state(r), today=as_of_date)]

    return sorted(filtered, key=lambda x: str(x.get("metric_name") or ""))


def _filter_rows_by_vendor_criteria(
    rows: list[dict[str, Any]],
    *,
    status_filter: str | None,
    search: str | None,
    vendor_type: str | None,
) -> list[dict[str, Any]]:
    filtered = rows

    if status_filter:
        if status_filter in {"archived", "inactive"}:
            filtered = [r for r in filtered if bool(r.get("is_archived"))]
        else:
            filtered = [r for r in filtered if str(r.get("status")) == status_filter and not bool(r.get("is_archived"))]
    else:
        filtered = [r for r in filtered if not bool(r.get("is_archived"))]

    if vendor_type:
        filtered = [r for r in filtered if str(r.get("vendor_type") or "") == vendor_type]

    if search:
        needle = search.strip().lower()
        filtered = [
            r for r in filtered if any(_contains(r.get(field), needle) for field in ("name", "legal_name", "process"))
        ]

    return sorted(filtered, key=lambda x: str(x.get("name") or ""))
