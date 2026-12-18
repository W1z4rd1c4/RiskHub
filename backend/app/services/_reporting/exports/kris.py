from datetime import date

from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.activity_log import ActivityEntityType
from app.services._monitoring_status import apply_kri_monitoring_rows, get_kri_monitoring_config
from app.services.export_snapshot_service import ExportSnapshotService

from .fetch import _apply_kri_history_as_of, _fetch_kris_for_export
from .filters import (
    _filter_rows_by_final_scope,
    _filter_rows_by_kri_criteria,
    _get_cross_owned_candidate_risk_ids,
    _historical_department_candidate_ids,
    _historical_reassigned_kri_ids,
    _normalize_kri_status,
)
from .kri_population import apply_kri_parent_snapshot
from .lifecycle import ExportRow, ReportExportDefinition, render_report_export_definition
from .rehydrate import _rehydrate_department_names, _rehydrate_user_names
from .rows import _kri_to_row
from .shared import ExportFormat, KRIExportStatus, KRIMonitoringExportStatus


async def _export_kris(
    *,
    db: AsyncSession,
    current_user: User,
    export_format: ExportFormat,
    as_of_date: date,
    department_id: int | None,
    status_filter: KRIExportStatus,
    monitoring_status_filter: KRIMonitoringExportStatus | None,
    timeliness_status_filter: str | None,
    search: str | None,
) -> StreamingResponse:
    extra_risk_ids = await _historical_department_candidate_ids(
        db,
        entity_type=ActivityEntityType.RISK,
        department_id=department_id,
        as_of_date=as_of_date,
    )
    extra_kri_ids = (
        await _historical_reassigned_kri_ids(db, as_of_date=as_of_date) if department_id is not None else set()
    )
    models = await _fetch_kris_for_export(
        db,
        current_user=current_user,
        department_id=department_id,
        extra_risk_ids=extra_risk_ids,
        extra_kri_ids=extra_kri_ids,
    )
    rows = [_kri_to_row(kri) for kri in models]

    async def apply_monitoring(current_rows: list[ExportRow]) -> list[ExportRow]:
        kri_monitoring_config = await get_kri_monitoring_config(db)
        return apply_kri_monitoring_rows(current_rows, config=kri_monitoring_config, as_of_date=as_of_date)

    async def apply_final_scope(current_rows: list[ExportRow]) -> list[ExportRow]:
        extra_visible_risk_ids = (
            await _get_cross_owned_candidate_risk_ids(
                db,
                current_rows,
                current_user=current_user,
                risk_id_field="risk_id",
                as_of_date=as_of_date,
            )
            if department_id is None
            else set()
        )
        return _filter_rows_by_final_scope(
            current_rows,
            current_user=current_user,
            department_id=department_id,
            owner_field="risk_owner_id",
            extra_visible_ids=extra_visible_risk_ids,
            extra_visible_id_field="risk_id",
        )

    definition = ReportExportDefinition(
        title=f"KRI Export (as of {as_of_date.isoformat()})",
        sheet_name="KRIs",
        filename_base="kris",
        headers=[
            "Metric",
            "Risk",
            "Risk ID",
            "Department",
            "Current Value",
            "Lower Limit",
            "Upper Limit",
            "Unit",
            "Breach",
            "Frequency",
            "Status",
            "Monitoring Status",
            "Required Due Date",
            "Days Overdue",
            "Reporting Owner",
            "Last Reported",
        ],
        stages=(
            lambda current_rows: ExportSnapshotService.apply_as_of_snapshot(
                db,
                rows=current_rows,
                entity_type=ActivityEntityType.KRI,
                as_of_date=as_of_date,
            ),
            # Replay authoritative KRIValueHistory before parent/population
            # validation so redacted ActivityLog last_period_end entries recover
            # from KRIValueHistory <= as_of_date while still failing closed when
            # no historical value exists.
            lambda current_rows: _apply_kri_history_as_of(db, current_rows, as_of_date),
            lambda current_rows: apply_kri_parent_snapshot(
                db, current_rows, current_user=current_user, as_of_date=as_of_date
            ),
            _normalize_kri_status,
            lambda current_rows: _rehydrate_user_names(
                db,
                current_rows,
                user_id_field="reporting_owner_id",
                user_name_field="reporting_owner_name",
            ),
            lambda current_rows: _rehydrate_department_names(
                db,
                current_rows,
                department_id_field="department_id",
                department_name_field="department_name",
            ),
            apply_monitoring,
            apply_final_scope,
            lambda current_rows: _filter_rows_by_kri_criteria(
                current_rows,
                status_filter=status_filter,
                monitoring_status_filter=monitoring_status_filter,
                timeliness_status_filter=timeliness_status_filter,
                search=search,
                as_of_date=as_of_date,
            ),
        ),
        row_values=lambda row: [
            row.get("metric_name"),
            row.get("risk_name"),
            row.get("risk_id_code"),
            row.get("department_name"),
            row.get("current_value"),
            row.get("lower_limit"),
            row.get("upper_limit"),
            row.get("unit"),
            row.get("breach_status"),
            row.get("frequency"),
            row.get("status"),
            row.get("monitoring_status"),
            row.get("required_due_date"),
            row.get("days_overdue"),
            row.get("reporting_owner_name"),
            row.get("last_reported_at"),
        ],
    )

    return await render_report_export_definition(
        definition=definition,
        export_format=export_format,
        as_of_date=as_of_date,
        rows=rows,
    )
