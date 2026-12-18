from datetime import date

from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import visible_risk_ids
from app.models import User
from app.models.activity_log import ActivityEntityType
from app.services._monitoring_status import apply_control_monitoring_rows, get_control_monitoring_config
from app.services.export_snapshot_service import ExportSnapshotService

from .fetch import _apply_control_executions_as_of, _fetch_controls_for_export
from .filters import (
    _filter_rows_by_control_criteria,
    _filter_rows_by_final_scope,
    _historical_department_candidate_ids,
)
from .lifecycle import ExportRow, ReportExportDefinition, render_report_export_definition
from .rehydrate import _rehydrate_department_names, _rehydrate_user_names
from .rows import _control_to_row
from .shared import ControlMonitoringExportStatus, ExportFormat


async def _export_controls(
    *,
    db: AsyncSession,
    current_user: User,
    export_format: ExportFormat,
    as_of_date: date,
    department_id: int | None,
    status_filter: str | None,
    monitoring_status_filter: ControlMonitoringExportStatus | None,
    search: str | None,
) -> StreamingResponse:
    extra_ids = await _historical_department_candidate_ids(
        db,
        entity_type=ActivityEntityType.CONTROL,
        department_id=department_id,
        as_of_date=as_of_date,
    )
    models = await _fetch_controls_for_export(
        db,
        current_user=current_user,
        department_id=department_id,
        extra_ids=extra_ids,
    )
    candidate_risk_ids = {link.risk_id for control in models for link in control.risk_links}
    visible_linked_risk_ids = await visible_risk_ids(db, current_user, candidate_risk_ids)
    rows = [_control_to_row(control, visible_linked_risk_ids=visible_linked_risk_ids) for control in models]
    linked_risk_context = {
        row["id"]: {
            field: row[field]
            for field in ("risk_name", "risk_id_code", "risk_owner_name", "risk_department_name", "linked_risk_count")
        }
        for row in rows
    }

    async def apply_monitoring(current_rows: list[ExportRow]) -> list[ExportRow]:
        control_monitoring_config = await get_control_monitoring_config(db)
        return apply_control_monitoring_rows(current_rows, config=control_monitoring_config, as_of_date=as_of_date)

    definition = ReportExportDefinition(
        title=f"Control Export (as of {as_of_date.isoformat()})",
        sheet_name="Controls",
        filename_base="controls",
        headers=[
            "Name",
            "Description",
            "Department",
            "Owner",
            "Frequency",
            "Form",
            "Risk Level",
            "Status",
            "Monitoring Status",
            "Latest Execution Result",
            "Latest Executed At",
            "Days Since Last Execution",
            "Linked Risk",
            "Linked Risk ID",
            "Linked Risks",
        ],
        stages=(
            lambda current_rows: ExportSnapshotService.apply_as_of_snapshot(
                db,
                rows=current_rows,
                entity_type=ActivityEntityType.CONTROL,
                as_of_date=as_of_date,
            ),
            # Historical control changes cannot restore unreadable linked-risk context.
            lambda current_rows: [{**row, **linked_risk_context[row["id"]]} for row in current_rows],
            lambda current_rows: _rehydrate_user_names(
                db,
                current_rows,
                user_id_field="control_owner_id",
                user_name_field="control_owner_name",
            ),
            lambda current_rows: _apply_control_executions_as_of(db, current_rows, as_of_date),
            apply_monitoring,
            lambda current_rows: _rehydrate_department_names(
                db,
                current_rows,
                department_id_field="department_id",
                department_name_field="department_name",
            ),
            lambda current_rows: _filter_rows_by_final_scope(
                current_rows,
                current_user=current_user,
                department_id=department_id,
                owner_field="control_owner_id",
            ),
            lambda current_rows: _filter_rows_by_control_criteria(
                current_rows,
                status_filter=status_filter,
                monitoring_status_filter=monitoring_status_filter,
                search=search,
            ),
        ),
        row_values=lambda row: [
            row.get("name"),
            row.get("description"),
            row.get("department_name"),
            row.get("control_owner_name"),
            row.get("frequency"),
            row.get("control_form"),
            row.get("risk_level"),
            row.get("status"),
            row.get("monitoring_status"),
            row.get("latest_execution_result"),
            row.get("latest_executed_at"),
            row.get("days_since_last_execution"),
            row.get("risk_name"),
            row.get("risk_id_code"),
            row.get("linked_risk_count"),
        ],
    )

    return await render_report_export_definition(
        definition=definition,
        export_format=export_format,
        as_of_date=as_of_date,
        rows=rows,
    )
