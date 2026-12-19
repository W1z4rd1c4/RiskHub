from __future__ import annotations

from collections import defaultdict
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.permissions import get_user_department_ids
from app.models.asset import Asset
from app.models.control import Control
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.orphaned_item import OrphanedItem
from app.models.process import Process
from app.models.risk import Risk
from app.models.threat import Threat
from app.models.user import User
from app.models.vendor import Vendor

from .core import _get_item_details
from .governance import (
    OrphanDisplayProjection,
    orphan_item_definition,
    project_orphan_request_reason_requirements,
)
from .workflow import can_view_orphan, orphan_capabilities


async def _batch_load_orphan_targets(
    db: AsyncSession,
    orphans: list[OrphanedItem],
) -> tuple[dict[tuple[str, int], tuple[int | None, OrphanDisplayProjection]], dict[int, KeyRiskIndicator]]:
    """Batch-load department_id and display fields per item_type in one query per type."""
    ids_by_type: dict[str, set[int]] = defaultdict(set)
    for orphan in orphans:
        ids_by_type[orphan.item_type].add(orphan.item_id)

    loaded: dict[tuple[str, int], tuple[int | None, OrphanDisplayProjection]] = {}
    kris_by_id: dict[int, KeyRiskIndicator] = {}

    if risk_ids := ids_by_type.get("risk"):
        definition = orphan_item_definition("risk")
        risks = (
            await db.execute(select(Risk).options(selectinload(Risk.department)).where(Risk.id.in_(risk_ids)))
        ).scalars().all()
        for risk in risks:
            loaded[("risk", risk.id)] = (
                risk.department_id,
                OrphanDisplayProjection(
                    item_name=risk.name or definition.unknown_label,
                    item_description=risk.description,
                    item_identifier=risk.risk_id_code,
                    department_name=risk.department.name if risk.department else None,
                ),
            )

    if control_ids := ids_by_type.get("control"):
        definition = orphan_item_definition("control")
        controls = (
            await db.execute(
                select(Control).options(selectinload(Control.department)).where(Control.id.in_(control_ids))
            )
        ).scalars().all()
        for control in controls:
            loaded[("control", control.id)] = (
                control.department_id,
                OrphanDisplayProjection(
                    item_name=control.name or definition.unknown_label,
                    item_description=control.description,
                    item_identifier=None,
                    department_name=control.department.name if control.department else None,
                ),
            )

    if kri_ids := ids_by_type.get("kri"):
        definition = orphan_item_definition("kri")
        kris = (
            await db.execute(
                select(KeyRiskIndicator)
                .options(selectinload(KeyRiskIndicator.risk).selectinload(Risk.department))
                .where(KeyRiskIndicator.id.in_(kri_ids))
            )
        ).scalars().all()
        for kri in kris:
            kris_by_id[kri.id] = kri
            risk = kri.risk
            loaded[("kri", kri.id)] = (
                risk.department_id if risk is not None else None,
                OrphanDisplayProjection(
                    item_name=kri.metric_name or definition.unknown_label,
                    item_description=kri.description,
                    item_identifier=None,
                    department_name=risk.department.name if risk and risk.department else None,
                ),
            )

    if threat_ids := ids_by_type.get("threat"):
        definition = orphan_item_definition("threat")
        threats = (await db.execute(select(Threat).where(Threat.id.in_(threat_ids)))).scalars().all()
        for threat in threats:
            loaded[("threat", threat.id)] = (
                None,
                OrphanDisplayProjection(
                    item_name=threat.name or definition.unknown_label,
                    item_description=threat.description,
                    item_identifier=None,
                    department_name=None,
                ),
            )

    if process_ids := ids_by_type.get("process"):
        definition = orphan_item_definition("process")
        processes = (
            await db.execute(
                select(Process).options(selectinload(Process.owning_department)).where(Process.id.in_(process_ids))
            )
        ).scalars().all()
        for process in processes:
            loaded[("process", process.id)] = (
                process.owning_department_id,
                OrphanDisplayProjection(
                    item_name=process.l1_process or definition.unknown_label,
                    item_description=process.notes,
                    item_identifier=process.f_code,
                    department_name=process.owning_department.name if process.owning_department is not None else None,
                ),
            )

    if asset_ids := ids_by_type.get("asset"):
        definition = orphan_item_definition("asset")
        assets = (
            await db.execute(
                select(Asset).options(selectinload(Asset.owning_department)).where(Asset.id.in_(asset_ids))
            )
        ).scalars().all()
        for asset in assets:
            loaded[("asset", asset.id)] = (
                asset.owning_department_id,
                OrphanDisplayProjection(
                    item_name=asset.name or definition.unknown_label,
                    item_description=asset.description,
                    item_identifier=None,
                    department_name=asset.owning_department.name if asset.owning_department is not None else None,
                ),
            )

    if vendor_ids := ids_by_type.get("vendor"):
        definition = orphan_item_definition("vendor")
        vendors = (
            await db.execute(select(Vendor).options(selectinload(Vendor.department)).where(Vendor.id.in_(vendor_ids)))
        ).scalars().all()
        for vendor in vendors:
            loaded[("vendor", vendor.id)] = (
                vendor.department_id,
                OrphanDisplayProjection(
                    item_name=vendor.name or definition.unknown_label,
                    item_description=vendor.description,
                    item_identifier=vendor.registration_id,
                    department_name=vendor.department.name if vendor.department is not None else None,
                ),
            )

    return loaded, kris_by_id


async def get_pending_orphans_with_details(
    db: AsyncSession,
    item_type: Optional[str] = None,
    status: str = "pending",
    current_user: User | None = None,
) -> list[dict]:
    """
    Get orphaned items with full details including item names and owner info.

    Returns list of dicts matching OrphanedItemDetail schema.
    """
    query = select(OrphanedItem).options(selectinload(OrphanedItem.previous_owner))

    if status:
        query = query.where(OrphanedItem.status == status)
    if item_type:
        query = query.where(OrphanedItem.item_type == item_type)

    query = query.order_by(OrphanedItem.orphaned_at.desc())

    result = await db.execute(query)
    orphans = list(result.scalars().all())
    if not orphans:
        return []

    dept_ids = get_user_department_ids(current_user) if current_user is not None else None
    if current_user is not None and dept_ids is not None and not dept_ids:
        return []
    allowed_dept_ids = set(dept_ids) if dept_ids is not None else None

    loaded_targets, kris_by_id = await _batch_load_orphan_targets(db, orphans)

    visible_orphans: list[OrphanedItem] = []
    for orphan in orphans:
        if allowed_dept_ids is not None:
            target = loaded_targets.get((orphan.item_type, orphan.item_id))
            item_dept_id = target[0] if target is not None else None
            if item_dept_id not in allowed_dept_ids:
                continue
        visible_orphans.append(orphan)

    if not visible_orphans:
        return []

    reason_requirements = await project_orphan_request_reason_requirements(
        db,
        visible_orphans,
    )

    details = []
    for orphan in visible_orphans:
        target = loaded_targets.get((orphan.item_type, orphan.item_id))
        if target is not None:
            projection = target[1]
        else:
            definition = orphan_item_definition(orphan.item_type)
            projection = OrphanDisplayProjection(
                item_name=definition.unknown_label,
                item_description=None,
                item_identifier=None,
                department_name=None,
            )

        details.append(
            {
                "id": orphan.id,
                "item_type": orphan.item_type,
                "item_id": orphan.item_id,
                "responsibility_role": orphan.responsibility_role,
                "item_name": projection.item_name,
                "item_description": projection.item_description,
                "item_identifier": projection.item_identifier,
                "department_name": projection.department_name,
                "previous_owner_name": orphan.previous_owner.name if orphan.previous_owner else "Unknown",
                "previous_owner_email": orphan.previous_owner.email if orphan.previous_owner else "unknown@example.com",
                "orphaned_at": orphan.orphaned_at,
                "status": orphan.status,
                "request_reason_required": reason_requirements[orphan.id],
                "capabilities": orphan_capabilities(
                    orphan,
                    kri=kris_by_id.get(orphan.item_id) if orphan.item_type == "kri" else None,
                ),
            }
        )

    return details


async def get_orphan_detail(db: AsyncSession, orphan_id: int, current_user: User | None = None) -> dict | None:
    """
    Get detailed information about a single orphaned item.
    """
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(OrphanedItem).options(selectinload(OrphanedItem.previous_owner)).where(OrphanedItem.id == orphan_id)
    )
    orphan = result.scalar_one_or_none()

    if not orphan:
        return None
    if current_user is not None and not await can_view_orphan(db, current_user, orphan):
        return None
    reason_requirements = await project_orphan_request_reason_requirements(
        db,
        [orphan],
    )

    item_name, item_description, item_identifier, department_name = await _get_item_details(
        db,
        orphan.item_type,
        orphan.item_id,
    )
    kri_target: KeyRiskIndicator | None = None
    if orphan.item_type == "kri":
        kri_target = (
            await db.execute(
                select(KeyRiskIndicator)
                .options(selectinload(KeyRiskIndicator.risk).selectinload(Risk.department))
                .where(KeyRiskIndicator.id == orphan.item_id)
            )
        ).scalar_one_or_none()

    return {
        "id": orphan.id,
        "item_type": orphan.item_type,
        "item_id": orphan.item_id,
        "responsibility_role": orphan.responsibility_role,
        "item_name": item_name,
        "item_description": item_description,
        "item_identifier": item_identifier,
        "department_name": department_name,
        "previous_owner_name": orphan.previous_owner.name if orphan.previous_owner else "Unknown",
        "previous_owner_email": orphan.previous_owner.email if orphan.previous_owner else "unknown@example.com",
        "orphaned_at": orphan.orphaned_at,
        "status": orphan.status,
        "request_reason_required": reason_requirements[orphan.id],
        "capabilities": orphan_capabilities(orphan, kri=kri_target),
    }
