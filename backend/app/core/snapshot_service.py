"""
Quarterly Metric Snapshot Service.

Provides functions to capture and retrieve quarterly metric snapshots
for truthful quarter-over-quarter comparisons.
"""

from datetime import datetime
from typing import Any, Optional
from typing import cast as typing_cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core._snapshot_metrics import capture_snapshot_metrics
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.snapshot_periods import (
    build_current_quarter_snapshot_context,
)
from app.core.snapshot_periods import (
    get_quarter_end as _get_quarter_end,
)
from app.core.snapshot_periods import (
    get_quarter_label as _get_quarter_label,
)
from app.core.snapshot_periods import (
    get_quarter_number as _get_quarter_number,
)
from app.core.snapshot_periods import (
    get_quarter_start as _get_quarter_start,
)
from app.models.department import Department
from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot, SnapshotType

SNAPSHOT_METRIC_DEFINITIONS_KEY = "_metric_definitions"
SNAPSHOT_METRIC_DEFINITION_IDS = {
    "priority_risks": "riskhub.snapshot.priority_risks.v1",
    "kri_breaches": "riskhub.snapshot.kri_breaches.v1",
    "pending_approvals": "riskhub.snapshot.pending_approvals.v1",
    "control_coverage": "riskhub.snapshot.control_coverage.v1",
    "orphaned_items": "riskhub.snapshot.orphaned_items.v1",
    "kri_health": "riskhub.snapshot.kri_health.v1",
    "overdue_kris": "riskhub.snapshot.overdue_kris.v2",
    "risks_without_kri": "riskhub.snapshot.risks_without_kri.v1",
    "active_risks": "riskhub.snapshot.active_risks.v1",
    "active_vendors": "riskhub.snapshot.active_vendors.v1",
}


def get_quarter_label(dt: datetime) -> str:
    """Get quarter label like '2026-Q1' from a datetime."""
    return _get_quarter_label(dt)


def get_quarter_number(dt: datetime) -> int:
    """Get quarter number (1-4) from a datetime."""
    return _get_quarter_number(dt)


def get_quarter_start(year: int, quarter_num: int) -> datetime:
    """Get the start datetime of a quarter."""
    return _get_quarter_start(year, quarter_num)


def get_quarter_end(year: int, quarter_num: int) -> datetime:
    """Get the end datetime of a quarter (exclusive - start of next quarter)."""
    return _get_quarter_end(year, quarter_num)


async def _select_quarter_snapshot(
    db: AsyncSession,
    quarter_label: str,
    department_id: Optional[int],
) -> Optional[QuarterlyMetricSnapshot]:
    result = await db.execute(
        select(QuarterlyMetricSnapshot).where(
            QuarterlyMetricSnapshot.quarter == quarter_label,
            QuarterlyMetricSnapshot.department_id == department_id
            if department_id is not None
            else QuarterlyMetricSnapshot.department_id.is_(None),
        )
    )
    return result.scalar_one_or_none()


def _apply_snapshot_update(
    snapshot: QuarterlyMetricSnapshot,
    *,
    metrics: dict,
    captured_at: datetime,
    snapshot_type: SnapshotType,
    captured_by_user_id: Optional[int],
    notes: Optional[str],
) -> QuarterlyMetricSnapshot:
    writable_snapshot = typing_cast(Any, snapshot)
    writable_snapshot.metrics = metrics
    writable_snapshot.captured_at = captured_at
    writable_snapshot.snapshot_type = snapshot_type
    if captured_by_user_id is not None:
        writable_snapshot.captured_by_user_id = captured_by_user_id
    if notes:
        writable_snapshot.notes = notes
    return snapshot


async def save_quarter_snapshot(
    db: AsyncSession,
    quarter_label: str,
    year: int,
    quarter_number: int,
    metrics: dict,
    department_id: Optional[int] = None,
    snapshot_type: SnapshotType | str = SnapshotType.QUARTER_END,
    captured_by_user_id: Optional[int] = None,
    notes: Optional[str] = None,
    captured_at: datetime | None = None,
) -> QuarterlyMetricSnapshot:
    """
    Save a quarterly metric snapshot to the database.

    Uses a nested savepoint around INSERT so concurrent captures for the same
    quarter/scope (including global ``department_id IS NULL`` rows enforced by
    ``ux_quarterly_snapshot_global_quarter``) safely converge to an update
    without poisoning the caller's transaction.

    Args:
        db: Database session
        quarter_label: Quarter label like '2026-Q1'
        year: Year
        quarter_number: Quarter number (1-4)
        metrics: Dictionary of metric values
        department_id: Optional department ID (None = global)
        snapshot_type: Type of snapshot
        captured_by_user_id: Optional user ID who triggered capture
        notes: Optional notes
        captured_at: Optional explicit observation time; defaults to the capture time

    Returns:
        Created or updated snapshot
    """
    if not isinstance(snapshot_type, SnapshotType):
        if isinstance(snapshot_type, str):
            normalized_snapshot_type = snapshot_type.strip().lower()
            snapshot_type = SnapshotType(normalized_snapshot_type)
        else:
            raise ValueError("Invalid snapshot type")

    snapshot_captured_at = coerce_utc(captured_at) or utc_now()

    snapshot = await _select_quarter_snapshot(db, quarter_label, department_id)
    if snapshot is not None:
        _apply_snapshot_update(
            snapshot,
            metrics=metrics,
            captured_at=snapshot_captured_at,
            snapshot_type=snapshot_type,
            captured_by_user_id=captured_by_user_id,
            notes=notes,
        )
        await db.flush()
        return snapshot

    new_snapshot = QuarterlyMetricSnapshot(
        quarter=quarter_label,
        year=year,
        quarter_number=quarter_number,
        snapshot_type=snapshot_type,
        department_id=department_id,
        metrics=metrics,
        captured_at=snapshot_captured_at,
        captured_by_user_id=captured_by_user_id,
        notes=notes,
    )
    try:
        async with db.begin_nested():
            db.add(new_snapshot)
            await db.flush()
        return new_snapshot
    except IntegrityError:
        existing = await _select_quarter_snapshot(db, quarter_label, department_id)
        if existing is None:
            raise
        _apply_snapshot_update(
            existing,
            metrics=metrics,
            captured_at=snapshot_captured_at,
            snapshot_type=snapshot_type,
            captured_by_user_id=captured_by_user_id,
            notes=notes,
        )
        await db.flush()
        return existing


async def get_quarter_snapshot(
    db: AsyncSession,
    quarter_label: str,
    department_id: Optional[int] = None,
) -> Optional[QuarterlyMetricSnapshot]:
    """
    Retrieve a quarterly metric snapshot.

    Args:
        db: Database session
        quarter_label: Quarter label like '2026-Q1'
        department_id: Optional department ID (None = global)

    Returns:
        Snapshot if found, None otherwise
    """
    return await _select_quarter_snapshot(db, quarter_label, department_id)


async def capture_current_quarter_snapshot(
    db: AsyncSession,
    department_ids: Optional[list[int]] = None,
    captured_by_user_id: Optional[int] = None,
    notes: Optional[str] = None,
    *,
    now: datetime | None = None,
) -> QuarterlyMetricSnapshot:
    """
    Capture a snapshot for the current quarter.

    Args:
        db: Database session
        department_ids: Optional department IDs for scoped capture
        captured_by_user_id: Optional user ID who triggered capture
        notes: Optional notes
        now: Optional shared capture timestamp to ensure consistent quarter assignment

    Returns:
        Created snapshot
    """
    snapshot_now = coerce_utc(now) or utc_now()
    snapshot_context = build_current_quarter_snapshot_context(
        now=snapshot_now,
        department_ids=department_ids,
        notes=notes,
    )

    # Capture metrics
    metrics = await capture_snapshot_metrics(db, department_ids)
    stored_metrics = {
        **metrics,
        SNAPSHOT_METRIC_DEFINITIONS_KEY: dict(SNAPSHOT_METRIC_DEFINITION_IDS),
    }

    # Save snapshot
    return await save_quarter_snapshot(
        db=db,
        quarter_label=snapshot_context.quarter_label,
        year=snapshot_context.year,
        quarter_number=snapshot_context.quarter_number,
        metrics=stored_metrics,
        department_id=snapshot_context.department_id,
        snapshot_type=snapshot_context.snapshot_type,
        captured_by_user_id=captured_by_user_id,
        notes=notes,
        captured_at=snapshot_now,
    )


async def capture_current_quarter_snapshots_for_committee(
    db: AsyncSession,
    captured_by_user_id: Optional[int] = None,
    notes: Optional[str] = None,
) -> QuarterlyMetricSnapshot:
    """
    Capture the global current-quarter snapshot plus one snapshot per active department.

    The returned snapshot is the global snapshot to preserve the admin endpoint response contract.
    """
    snapshot_now = utc_now()
    global_snapshot = await capture_current_quarter_snapshot(
        db=db,
        department_ids=None,
        captured_by_user_id=captured_by_user_id,
        notes=notes,
        now=snapshot_now,
    )

    department_ids = (
        (
            await db.execute(
                select(Department.id)
                .where(Department.is_active.is_(True))
                .order_by(Department.id)
            )
        )
        .scalars()
        .all()
    )
    for department_id in department_ids:
        await capture_current_quarter_snapshot(
            db=db,
            department_ids=[department_id],
            captured_by_user_id=captured_by_user_id,
            notes=notes,
            now=snapshot_now,
        )

    return global_snapshot
