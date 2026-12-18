from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_logger import log_activity
from app.db.session import get_db
from app.models import User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.schemas.admin import SnapshotListItem, SnapshotResponse
from app.services.transaction_boundary import commit_service_transaction

from ._deps import require_platform_admin

if TYPE_CHECKING:
    from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot

router = APIRouter()


def _snapshot_response(snapshot: QuarterlyMetricSnapshot, *, message: str) -> SnapshotResponse:
    return SnapshotResponse(
        quarter=snapshot.quarter,
        year=snapshot.year,
        quarter_number=snapshot.quarter_number,
        captured_at=snapshot.captured_at.isoformat(),
        metrics=snapshot.metrics,
        message=message,
    )


@router.post("/snapshots/capture", response_model=SnapshotResponse)
async def capture_quarterly_snapshot(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
    notes: str | None = Query(default=None, max_length=500),
) -> SnapshotResponse:
    """
    Manually capture a quarterly metric snapshot for the current quarter.
    Admin only.

    This endpoint should be called at the end of each quarter to capture
    point-in-time state metrics for accurate historical comparisons.
    """
    from app.core.snapshot_service import capture_current_quarter_snapshots_for_committee

    # Capture global snapshot plus scoped department snapshots; return the global snapshot for API compatibility.
    snapshot = await capture_current_quarter_snapshots_for_committee(
        db=db,
        captured_by_user_id=admin_user.id,
        notes=notes or f"Manual capture by {admin_user.name}",
    )

    await log_activity(
        db,
        entity_type=ActivityEntityType.CONFIG,
        entity_id=snapshot.id,
        entity_name=f"Quarterly Snapshot {snapshot.quarter}",
        safe_entity_label=f"Quarterly Snapshot {snapshot.quarter}",
        action=ActivityAction.CREATE,
        actor=admin_user,
        changes={"trigger_type": "manual"},
        description=f"Captured quarterly metric snapshot for {snapshot.quarter}",
    )

    await commit_service_transaction(db)

    return _snapshot_response(snapshot, message=f"Successfully captured snapshot for {snapshot.quarter}")


@router.get("/snapshots", response_model=list[SnapshotListItem])
async def list_quarterly_snapshots(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
    skip: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
) -> list[SnapshotListItem]:
    """
    List all stored quarterly metric snapshots.
    Admin only.
    """
    from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot

    result = await db.execute(
        select(QuarterlyMetricSnapshot)
        .where(QuarterlyMetricSnapshot.department_id.is_(None))
        .order_by(
            QuarterlyMetricSnapshot.year.desc(),
            QuarterlyMetricSnapshot.quarter_number.desc(),
        )
        .offset(skip)
        .limit(limit)
    )
    snapshots = result.scalars().all()

    return [
        SnapshotListItem(
            id=s.id,
            quarter=s.quarter,
            year=s.year,
            quarter_number=s.quarter_number,
            captured_at=s.captured_at.isoformat(),
            snapshot_type=s.snapshot_type.value,
            has_metrics=bool(s.metrics),
        )
        for s in snapshots
    ]


@router.get("/snapshots/{quarter}", response_model=SnapshotResponse)
async def get_quarterly_snapshot(
    quarter: str,
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
) -> SnapshotResponse:
    """
    Get a specific quarterly metric snapshot.
    Admin only.

    Args:
        quarter: Quarter label like '2026-Q1'
    """
    from app.core.snapshot_service import get_quarter_snapshot as get_snapshot

    snapshot = await get_snapshot(db, quarter)

    if not snapshot:
        raise HTTPException(status_code=404, detail=f"No snapshot found for {quarter}")

    return _snapshot_response(snapshot, message=f"Snapshot for {snapshot.quarter}")
