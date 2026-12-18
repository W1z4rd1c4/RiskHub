from datetime import date

from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.activity_log import ActivityEntityType
from app.services.export_snapshot_service import ExportSnapshotService
from app.services.risk_row_criteria import parse_risk_row_criteria

from .fetch import _fetch_risks_for_export, _recompute_risk_counts_as_of
from .filters import (
    _filter_rows_by_final_scope,
    _get_cross_owned_candidate_risk_ids,
    _historical_department_candidate_ids,
)
from .lifecycle import ExportRow, ReportExportDefinition, render_report_export_definition
from .rehydrate import _rehydrate_department_names, _rehydrate_user_names
from .risk_rows import filter_replayed_risk_rows
from .rows import _risk_to_row
from .shared import ExportFormat


def _format_risk_bool(value: object) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return ""


async def _export_risks(
    *,
    db: AsyncSession,
    current_user: User,
    export_format: ExportFormat,
    as_of_date: date,
    department_id: int | None,
    status_filter: str | None,
    lifecycle: str | None = None,
    search: str | None,
    risk_type: str | None,
    is_priority: bool | None,
) -> StreamingResponse:
    criteria = parse_risk_row_criteria(
        {
            "lifecycle": lifecycle,
            "status": status_filter,
            "search": search,
            "risk_type": risk_type,
            "is_priority": is_priority,
        }
    )
    extra_ids = await _historical_department_candidate_ids(
        db,
        entity_type=ActivityEntityType.RISK,
        department_id=department_id,
        as_of_date=as_of_date,
    )
    models = await _fetch_risks_for_export(
        db,
        current_user=current_user,
        department_id=department_id,
        extra_ids=extra_ids,
    )
    rows = [_risk_to_row(risk) for risk in models]

    async def apply_final_scope(current_rows: list[ExportRow]) -> list[ExportRow]:
        extra_visible_ids = (
            await _get_cross_owned_candidate_risk_ids(
                db,
                current_rows,
                current_user=current_user,
                risk_id_field="id",
                as_of_date=as_of_date,
            )
            if department_id is None
            else set()
        )
        return _filter_rows_by_final_scope(
            current_rows,
            current_user=current_user,
            department_id=department_id,
            owner_field="owner_id",
            extra_visible_ids=extra_visible_ids,
        )

    definition = ReportExportDefinition(
        title=f"Risk Export (as of {as_of_date.isoformat()})",
        sheet_name="Risks",
        filename_base="risks",
        headers=[
            "Risk ID",
            "Name",
            "Process",
            "Category",
            "Type",
            "Gross Score",
            "Net Score",
            "Status",
            "Priority",
            "Owner",
            "Department",
            "Controls",
            "KRIs",
        ],
        stages=(
            lambda current_rows: ExportSnapshotService.apply_as_of_snapshot(
                db,
                rows=current_rows,
                entity_type=ActivityEntityType.RISK,
                as_of_date=as_of_date,
            ),
            lambda current_rows: _rehydrate_user_names(
                db,
                current_rows,
                user_id_field="owner_id",
                user_name_field="owner_name",
            ),
            lambda current_rows: _rehydrate_department_names(
                db,
                current_rows,
                department_id_field="department_id",
                department_name_field="department_name",
            ),
            apply_final_scope,
            lambda current_rows: filter_replayed_risk_rows(db, current_rows, criteria),
            lambda current_rows: _recompute_risk_counts_as_of(db, current_rows, as_of_date),
        ),
        row_values=lambda row: [
            row.get("risk_id_code"),
            row.get("name"),
            row.get("process"),
            row.get("category"),
            row.get("risk_type"),
            row.get("gross_score"),
            row.get("net_score"),
            row.get("status"),
            _format_risk_bool(row.get("is_priority")),
            row.get("owner_name"),
            row.get("department_name"),
            row.get("control_count"),
            row.get("kri_count"),
        ],
    )

    return await render_report_export_definition(
        definition=definition,
        export_format=export_format,
        as_of_date=as_of_date,
        rows=rows,
    )
