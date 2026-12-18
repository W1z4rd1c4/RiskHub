import logging
from datetime import date

from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_redaction import REDACTED_VALUE
from app.models import User
from app.models.activity_log import ActivityEntityType
from app.services._ict_register_reference.vendor_values import (
    VENDOR_CONTROLLED_CODES_BY_FIELD,
    VendorLocale,
    vendor_controlled_value_code,
    vendor_value_label,
)
from app.services.export_snapshot_service import ExportSnapshotService

from .fetch import _fetch_vendors_for_export
from .filters import (
    _filter_rows_by_final_scope,
    _filter_rows_by_vendor_criteria,
    _historical_department_candidate_ids,
    _normalize_vendor_status,
)
from .lifecycle import ExportRow, ReportExportDefinition, render_report_export_definition
from .rehydrate import _rehydrate_department_names, _rehydrate_user_names
from .rows import _vendor_to_row
from .shared import ExportFormat

logger = logging.getLogger(__name__)


async def _export_vendors(
    *,
    db: AsyncSession,
    current_user: User,
    export_format: ExportFormat,
    as_of_date: date,
    department_id: int | None,
    status_filter: str | None,
    search: str | None,
    vendor_type: str | None,
    locale: VendorLocale = "en",
) -> StreamingResponse:
    extra_ids = await _historical_department_candidate_ids(
        db,
        entity_type=ActivityEntityType.VENDOR,
        department_id=department_id,
        as_of_date=as_of_date,
    )
    models = await _fetch_vendors_for_export(
        db,
        current_user=current_user,
        department_id=department_id,
        extra_ids=extra_ids,
    )
    rows = [_vendor_to_row(vendor) for vendor in models]

    definition = ReportExportDefinition(
        title=f"Vendor Export (as of {as_of_date.isoformat()})",
        sheet_name="Vendors",
        filename_base="vendors",
        headers=[
            "Name",
            "Legal Name",
            "Type Code",
            f"Type Label ({locale.upper()})",
            "Process",
            "Subprocess",
            "Department",
            "Owner",
            "Risk Score",
            "DORA Relevant",
            "Significant",
            "Status",
            *[
                header
                for field in VENDOR_CONTROLLED_CODES_BY_FIELD
                if field != "vendor_type"
                for header in (
                    f"{field} Code",
                    f"{field} Label ({locale.upper()})",
                )
            ],
        ],
        stages=(
            lambda current: ExportSnapshotService.apply_as_of_snapshot(
                db,
                rows=current,
                entity_type=ActivityEntityType.VENDOR,
                as_of_date=as_of_date,
            ),
            _canonicalize_vendor_export_values,
            _normalize_vendor_status,
            lambda current: _rehydrate_user_names(
                db,
                current,
                user_id_field="outsourcing_owner_user_id",
                user_name_field="owner_name",
            ),
            lambda current: _rehydrate_department_names(
                db,
                current,
                department_id_field="department_id",
                department_name_field="department_name",
            ),
            lambda current: _filter_rows_by_final_scope(
                current,
                current_user=current_user,
                department_id=department_id,
                owner_field="outsourcing_owner_user_id",
                exclude_unassigned_for_scoped=True,
            ),
            lambda current: _filter_rows_by_vendor_criteria(
                current,
                status_filter=status_filter,
                search=search,
                vendor_type=vendor_type,
            ),
        ),
        row_values=lambda row: _vendor_row_values(row, locale=locale),
    )

    return await render_report_export_definition(
        definition=definition,
        export_format=export_format,
        as_of_date=as_of_date,
        rows=rows,
    )


def _format_vendor_bool(value: object) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return ""


def _canonicalize_vendor_export_values(rows: list[ExportRow]) -> list[ExportRow]:
    """Normalize snapshot-replayed Vendor values before localized rendering.

    Current rows already contain canonical codes. Historical activity can replay
    pre-cutover workbook labels or retired aliases, so this stage applies the
    same deterministic boundary as the forward migration: recognized values
    become codes, an unknown non-null Vendor type becomes ``other``, and an
    unknown nullable controlled value becomes blank. Unknown values are logged
    so the safe export fallback does not conceal corrupt historical evidence.
    """

    for row in rows:
        vendor_id = row.get("id")
        for typed_field in (
            "dora_relevant",
            "is_significant_vendor",
            "supports_core_function",
            "risk_score_1_5",
            "outsourcing_owner_user_id",
        ):
            if row.get(typed_field) == REDACTED_VALUE:
                row[typed_field] = None
        for field in VENDOR_CONTROLLED_CODES_BY_FIELD:
            value = row.get(field)
            if value is None or value == "":
                continue
            if value == REDACTED_VALUE:
                row[field] = None
                continue
            try:
                row[field] = vendor_controlled_value_code(field, str(value))
            except ValueError:
                fallback = "other" if field == "vendor_type" else None
                logger.warning(
                    "Cleared unsupported historical Vendor export value: vendor_id=%s field=%s value=%r fallback=%r",
                    vendor_id,
                    field,
                    value,
                    fallback,
                )
                row[field] = fallback
    return rows


def _vendor_row_values(row: ExportRow, *, locale: VendorLocale = "en") -> list[object]:
    vendor_type = str(row.get("vendor_type") or "")
    values: list[object] = [
        row.get("name"),
        row.get("legal_name"),
        vendor_type,
        vendor_value_label("vendor_type", vendor_type, locale=locale) if vendor_type else "",
        row.get("process"),
        row.get("subprocess"),
        row.get("department_name"),
        row.get("owner_name"),
        row.get("risk_score_1_5"),
        _format_vendor_bool(row.get("dora_relevant")),
        _format_vendor_bool(row.get("is_significant_vendor")),
        row.get("status"),
    ]
    for field in VENDOR_CONTROLLED_CODES_BY_FIELD:
        if field == "vendor_type":
            continue
        code = str(row.get(field) or "")
        values.extend([code, vendor_value_label(field, code, locale=locale) if code else ""])
    return values
