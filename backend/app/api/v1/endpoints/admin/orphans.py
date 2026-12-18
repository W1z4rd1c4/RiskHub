from __future__ import annotations

from collections.abc import Iterable

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models import Control, ControlRiskLink, KeyRiskIndicator, OrphanedItem, Risk, User
from app.schemas.admin import OrphanFixRequest, OrphanFixResponse, OrphanFixResult, OrphanStatsResponse
from app.services._orphaned_items import (
    GOVERNED_ACCOUNTABILITY_ITEM_TYPES,
    OrphanResolutionConflict,
    OrphanResolutionRequest,
    build_resolution_plan,
)
from app.services._orphaned_items import resolve_orphan as resolve_orphan_record
from app.services.transaction_boundary import (
    commit_service_boundary,
    rollback_service_boundary_after_failure,
)

from ._deps import require_platform_admin

router = APIRouter()


def governed_refusal_detail(item_types: Iterable[str]) -> str:
    """Build the 400 detail refusing accountability-bearing types in an admin batch."""
    return (
        "Accountability-bearing orphan types cannot be repaired via the admin "
        f"batch endpoint (request contains: {', '.join(sorted(item_types))}). "
        "Resolve each item through the governed reassignment workflow "
        "(POST /api/v1/orphaned-items/{orphan_id}/resolve), which requires "
        "a written reason and independent approval."
    )


@router.get("/orphan-stats", response_model=OrphanStatsResponse)
async def get_orphan_stats(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
) -> OrphanStatsResponse:
    """
    Get statistics about orphaned entities (KRIs without risks, controls without links).
    Admin only.
    """
    # Note: KRIs cannot be orphaned in current schema (risk_id is NOT NULL)
    # But just in case the schema changes:
    orphan_kris_result = await db.execute(
        select(func.count()).select_from(KeyRiskIndicator).where(KeyRiskIndicator.risk_id.is_(None))
    )
    orphan_kris = orphan_kris_result.scalar() or 0

    # Controls without any risk links
    controls_without_links_result = await db.execute(
        select(func.count()).select_from(Control).where(~Control.id.in_(select(ControlRiskLink.control_id).distinct()))
    )
    controls_without_links = controls_without_links_result.scalar() or 0

    # Totals
    total_risks = (await db.execute(select(func.count()).select_from(Risk))).scalar() or 0
    total_controls = (await db.execute(select(func.count()).select_from(Control))).scalar() or 0
    total_kris = (await db.execute(select(func.count()).select_from(KeyRiskIndicator))).scalar() or 0
    total_links = (await db.execute(select(func.count()).select_from(ControlRiskLink))).scalar() or 0

    return OrphanStatsResponse(
        orphan_kris=orphan_kris,
        controls_without_links=controls_without_links,
        total_risks=total_risks,
        total_controls=total_controls,
        total_kris=total_kris,
        total_links=total_links,
    )


@router.post("/fix-orphans", response_model=OrphanFixResponse)
async def fix_orphan_mappings(
    payload: OrphanFixRequest,
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
) -> OrphanFixResponse:
    """
    Fix orphaned items using explicit admin-supplied resolution targets.

    Refuses accountability-bearing item types (Process, Asset, Vendor, Threat)
    in both dry-run and execution modes; those repairs must go through the
    governed reassignment workflow.
    """
    governed_types = list(
        (
            await db.execute(
                select(OrphanedItem.item_type)
                .distinct()
                .where(
                    OrphanedItem.id.in_({resolution.orphan_id for resolution in payload.resolutions}),
                    OrphanedItem.item_type.in_(GOVERNED_ACCOUNTABILITY_ITEM_TYPES),
                )
            )
        ).scalars()
    )
    if governed_types:
        raise HTTPException(status_code=400, detail=governed_refusal_detail(governed_types))

    plans = []
    results = []
    risks_fixed = 0
    controls_fixed = 0
    kris_fixed = 0
    seen_orphan_ids: set[int] = set()

    for resolution in payload.resolutions:
        if resolution.orphan_id in seen_orphan_ids:
            raise HTTPException(status_code=400, detail=f"Duplicate orphan_id in request: {resolution.orphan_id}")
        seen_orphan_ids.add(resolution.orphan_id)
        try:
            plan = await build_resolution_plan(
                db,
                OrphanResolutionRequest(
                    orphan_id=resolution.orphan_id,
                    new_owner_id=resolution.new_owner_id,
                    department_id=resolution.department_id,
                    target_risk_id=resolution.target_risk_id,
                ),
            )
        except OrphanResolutionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Fail-closed re-check: an orphan committed after the upfront guard's
        # SELECT must still never reach the ungoverned resolve path.
        if plan.item_type in GOVERNED_ACCOUNTABILITY_ITEM_TYPES:
            raise HTTPException(status_code=400, detail=governed_refusal_detail([plan.item_type]))

        plans.append(plan)

        results.append(
            OrphanFixResult(
                orphan_id=plan.orphan.id,
                item_type=plan.item_type,
                item_id=plan.item_id,
                applied=not payload.dry_run,
                new_owner_id=plan.new_owner_id,
                department_id=plan.department_id,
                target_risk_id=plan.target_risk_id,
            )
        )

        if plan.item_type == "risk":
            risks_fixed += 1
        elif plan.item_type == "control":
            controls_fixed += 1
        elif plan.item_type == "kri":
            kris_fixed += 1

    if not payload.dry_run:
        batch_orphan_ids = sorted(plan.request.orphan_id for plan in plans)
        item_type_rank = {"risk": 0, "kri": 1, "control": 2}
        ordered_plans = sorted(
            plans,
            key=lambda plan: (
                item_type_rank.get(plan.item_type, len(item_type_rank)),
                plan.item_type,
                plan.item_id,
                plan.request.orphan_id,
            ),
        )
        try:
            if batch_orphan_ids:
                await db.execute(
                    select(OrphanedItem.id)
                    .where(OrphanedItem.id.in_(batch_orphan_ids))
                    .order_by(OrphanedItem.id)
                    .with_for_update()
                )
            for plan in ordered_plans:
                await resolve_orphan_record(
                    db=db,
                    orphan_id=plan.request.orphan_id,
                    new_owner_id=plan.request.new_owner_id,
                    resolved_by_id=admin_user.id,
                    department_id=plan.request.department_id,
                    target_risk_id=plan.request.target_risk_id,
                    commit=False,
                )
            await commit_service_boundary(db, boundary="orphaned_items.resolve_batch")
        except OrphanResolutionConflict as exc:
            await rollback_service_boundary_after_failure(
                db, boundary="orphaned_items.resolve_batch"
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            await rollback_service_boundary_after_failure(
                db, boundary="orphaned_items.resolve_batch"
            )
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return OrphanFixResponse(
        message="Validated orphan remediation plan" if payload.dry_run else "Applied orphan remediation plan",
        dry_run=payload.dry_run,
        resolved_count=len(results),
        risks_fixed=risks_fixed,
        kris_fixed=kris_fixed,
        controls_fixed=controls_fixed,
        results=results,
    )
