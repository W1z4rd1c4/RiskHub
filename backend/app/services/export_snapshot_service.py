from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_redaction import REDACTED_VALUE
from app.core.datetime_utils import coerce_utc, utc_now
from app.models.activity_log import ActivityAction, ActivityEntityType, ActivityLog
from app.services.report_export_limits import (
    MAX_SYNC_EXPORT_RELATED_ROWS,
    execute_bounded_export_query,
)

# Non-string typed fields whose historical values must become None (never the
# truthy/non-integer "[REDACTED]" placeholder) when an ActivityLog entry was redacted.
_REDACTED_TO_NONE_FIELDS: frozenset[str] = frozenset(
    {
        "dora_relevant",
        "is_significant_vendor",
        "supports_core_function",
        "is_priority",
        "is_archived",
        "last_reported_at",
        "risk_score_1_5",
        "gross_probability",
        "gross_impact",
        "gross_score",
        "net_probability",
        "net_impact",
        "net_score",
        "outsourcing_owner_user_id",
        "owner_id",
        "control_owner_id",
        "reporting_owner_id",
        "department_id",
        "risk_id",
    }
)


class ExportSnapshotService:
    """
    Reconstruct point-in-time rows for exports using ActivityLog reverse replay.
    """

    @staticmethod
    def as_of_cutoff(as_of_date: date | None) -> datetime:
        target_date = as_of_date or utc_now().date()
        return datetime.combine(target_date, time.max).replace(tzinfo=UTC)

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return coerce_utc(value)
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return coerce_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
            except ValueError:
                return None
        return None

    @staticmethod
    async def apply_as_of_snapshot(
        db: AsyncSession,
        *,
        rows: list[dict[str, Any]],
        entity_type: ActivityEntityType,
        as_of_date: date | None,
        id_key: str = "id",
    ) -> list[dict[str, Any]]:
        """
        Reverse-replay changes newer than as_of cutoff.
        """
        cutoff = ExportSnapshotService.as_of_cutoff(as_of_date)
        now = utc_now()
        if cutoff >= now or not rows:
            return rows

        has_identifiable_rows = False
        row_map: dict[int, dict[str, Any]] = {}
        for row in rows:
            if row.get(id_key) is None:
                continue
            has_identifiable_rows = True
            created_at = ExportSnapshotService._parse_datetime(row.get("created_at"))
            if created_at is not None and created_at > cutoff:
                continue
            row_map[int(row[id_key])] = dict(row)
        if not has_identifiable_rows:
            return rows
        if not row_map:
            return []

        logs = await execute_bounded_export_query(
            db,
            select(ActivityLog)
            .where(
                ActivityLog.entity_type == entity_type.value,
                ActivityLog.entity_id.in_(list(row_map.keys())),
                ActivityLog.created_at > cutoff,
            )
            .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc()),
            maximum=MAX_SYNC_EXPORT_RELATED_ROWS,
        )

        for log in logs:
            entity_id = int(log.entity_id)
            target_row = row_map.get(entity_id)

            # Created after cutoff => remove from historical snapshot.
            if log.action == ActivityAction.CREATE.value:
                row_map.pop(entity_id, None)
                continue

            if target_row is None:
                continue

            changes = log.changes or {}
            if changes:
                for field, change in changes.items():
                    if not isinstance(change, dict) or "old" not in change:
                        continue
                    if field in target_row:
                        old_value = change.get("old")
                        if old_value == REDACTED_VALUE and field in _REDACTED_TO_NONE_FIELDS:
                            target_row[field] = None
                        else:
                            target_row[field] = old_value
                continue

            # Fallback for archive events logged without explicit changes.
            if log.action in (ActivityAction.ARCHIVE.value, ActivityAction.DELETE.value):
                ExportSnapshotService._undo_archive_without_change_set(target_row, entity_type)

        return list(row_map.values())

    @staticmethod
    def _undo_archive_without_change_set(row: dict[str, Any], entity_type: ActivityEntityType) -> None:
        if entity_type in (ActivityEntityType.RISK, ActivityEntityType.CONTROL, ActivityEntityType.VENDOR):
            row["is_archived"] = False
            row["archived_at"] = None
            row["archived_by_id"] = None
            if row.get("status") in {"archived", "inactive"}:
                row["status"] = "active"
            return

        if entity_type == ActivityEntityType.KRI:
            row["is_archived"] = False
            row["archived_at"] = None
            row["archived_by_id"] = None
            row["status"] = "active"
