"""Orphaned items API endpoints for governance."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints._auth_dependencies import require_governance_operator
from app.api.v1.endpoints.users.summary import invalidate_all_shell_summaries
from app.core.permission_cache import build_permission_sensitive_cache_key
from app.core.scheduler_runtime import execute_tracked_job_with_session
from app.core.ttl_cache import TTLCache
from app.db.session import get_db
from app.models import OrphanedItem, User
from app.models.scheduler_job_run import SchedulerJobRun
from app.schemas.orphaned_item import (
    OrphanedItemDetail,
    OrphanedItemResolve,
    OrphanedItemsOverview,
    OrphanedItemStats,
    OrphanScanResponse,
)
from app.services._orphaned_items import (
    OrphanResolutionConflict,
    get_pending_orphans_with_details,
    scan_uncategorised_items,
    submit_orphan_reassignment,
)
from app.services._orphaned_items import (
    get_orphan_detail as load_orphan_detail,
)
from app.services._orphaned_items import (
    get_orphan_stats as load_orphan_stats,
)

logger = logging.getLogger(__name__)

router = APIRouter()
ORPHAN_OVERVIEW_CACHE = TTLCache[OrphanedItemsOverview](ttl_seconds=15, max_entries=500, copy_on_access=False)


def _is_isolated_config(db: AsyncSession | None) -> bool:
    info = getattr(db, "info", None)
    return isinstance(info, dict) and info.get("isolated_config") is True


def _invalidate_orphan_overview_cache(db: AsyncSession | None = None) -> None:
    if _is_isolated_config(db) and db is not None:
        db.info.setdefault("deferred_invalidations", []).append(("orphan_overview", None))
        return
    ORPHAN_OVERVIEW_CACHE.clear()


async def _get_latest_orphan_scan(db: AsyncSession) -> SchedulerJobRun | None:
    return (
        await db.execute(
            select(SchedulerJobRun)
            .where(SchedulerJobRun.job_name == "orphan_scan")
            .order_by(SchedulerJobRun.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _run_manual_orphan_scan(db: AsyncSession) -> dict[str, int]:
    return {"flagged": await scan_uncategorised_items(db)}


@router.get("/", response_model=list[OrphanedItemDetail])
async def list_orphaned_items(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_governance_operator),
    item_type: str | None = Query(None, description="Filter by item type: risk, control"),
    status: str = Query("pending", description="Filter by status: pending, resolved"),
):
    """
    List orphaned items requiring administrative attention.

    Returns orphaned risks/controls with details about the item and previous owner.
    CRO or delegated governance owner required.
    """
    orphans = await get_pending_orphans_with_details(
        db=db,
        item_type=item_type,
        status=status,
        current_user=current_user,
    )
    return orphans


@router.post("/scan", response_model=OrphanScanResponse)
async def scan_orphaned_items(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_governance_operator),
):
    """
    Refresh orphan list by scanning the Uncategorised department.

    CRO or delegated governance owner required.
    """
    if db.info.get("preview_job") is True:
        # Exercise the scan in an isolated rollback without announcing a job.
        return OrphanScanResponse(**await _run_manual_orphan_scan(db))
    result = await execute_tracked_job_with_session(
        db,
        "orphan_scan",
        lambda session: _run_manual_orphan_scan(session),
        trigger_type="manual",
    )
    _invalidate_orphan_overview_cache(db)
    invalidate_all_shell_summaries(db=db)
    flagged = int((result or {}).get("flagged", 0))
    return OrphanScanResponse(flagged=flagged)


@router.get("/overview", response_model=OrphanedItemsOverview)
async def get_orphaned_items_overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_governance_operator),
    item_type: str | None = Query(None, description="Filter by item type: risk, control, kri"),
    status: str = Query("pending", description="Filter by status: pending, resolved"),
):
    """Get governance overview payload without triggering a scan."""
    isolated = _is_isolated_config(db)
    # Approval, user deactivation, or /scan may add or resolve an orphan in
    # another worker after this actor cached the overview. Read committed
    # pending + resolved state before cache lookup; counts + max ID also catch
    # equal timestamps and out-of-order transaction commits.
    cache_key: tuple[object, ...] | None = None
    if not isolated:
        orphan_revision = (
            await db.execute(
                select(
                    func.sum(case((OrphanedItem.status == "pending", 1), else_=0)),
                    func.sum(case((OrphanedItem.status == "resolved", 1), else_=0)),
                    func.max(OrphanedItem.id),
                    func.max(OrphanedItem.orphaned_at),
                    func.max(OrphanedItem.resolved_at),
                )
            )
        ).one()
        cache_key = build_permission_sensitive_cache_key(
            current_user,
            item_type,
            status,
            tuple(orphan_revision),
        )
        cached = ORPHAN_OVERVIEW_CACHE.get(cache_key)
        if cached is not None:
            return cached

    stats = await load_orphan_stats(db, current_user=current_user)
    items = await get_pending_orphans_with_details(
        db=db,
        item_type=item_type,
        status=status,
        current_user=current_user,
    )
    last_scan = await _get_latest_orphan_scan(db)
    overview_model = OrphanedItemsOverview(
        stats=OrphanedItemStats(**stats),
        items=[
            item if isinstance(item, OrphanedItemDetail) else OrphanedItemDetail.model_validate(item)
            for item in items
        ],
        last_scan_at=last_scan.started_at if last_scan else None,
        scan_status=last_scan.status if last_scan else None,
    )
    if isolated or cache_key is None:
        return overview_model
    return ORPHAN_OVERVIEW_CACHE.set(cache_key, overview_model)


@router.get("/stats", response_model=OrphanedItemStats)
async def get_orphan_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_governance_operator),
):
    """
    Get statistics about orphaned items.

    Returns counts by type and status for dashboard widgets.
    """
    stats = await load_orphan_stats(db, current_user=current_user)
    return OrphanedItemStats(**stats)


@router.get("/{orphan_id}", response_model=OrphanedItemDetail)
async def get_orphan_detail(
    orphan_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_governance_operator),
):
    """
    Get detailed information about a specific orphaned item.

    CRO or delegated governance owner required.
    """
    orphan = await load_orphan_detail(db, orphan_id, current_user=current_user)
    if not orphan:
        raise HTTPException(status_code=404, detail="Orphaned item not found")

    return orphan


@router.post("/{orphan_id}/resolve")
async def resolve_orphan(
    orphan_id: int,
    body: OrphanedItemResolve,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_governance_operator),
):
    """
    Resolve an orphaned item by assigning a new owner.

    Updates the underlying risk/control's owner and marks the orphan as resolved.
    CRO or delegated governance owner required.
    """
    try:
        result = await submit_orphan_reassignment(
            db=db,
            orphan_id=orphan_id,
            new_owner_id=body.new_owner_id,
            resolved_by_id=current_user.id,
            department_id=body.department_id,
            target_risk_id=body.target_risk_id,
            request_reason=body.request_reason,
        )
        _invalidate_orphan_overview_cache(db)
        invalidate_all_shell_summaries(db=db)
        if not isinstance(result, OrphanedItem):
            return result

        return {
            "status": "resolved",
            "orphan_id": result.id,
            "new_owner_id": body.new_owner_id,
        }

    except OrphanResolutionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
