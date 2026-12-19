from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.control import Control
from app.models.department import Department
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.orphaned_item import OrphanedItem
from app.models.risk import Risk
from app.models.threat import Threat
from app.services._asset_owner_lock import (
    acquire_asset_owner_identity_lock,
    lock_assets_for_owner_deactivation,
)
from app.services._process_owner_lock import (
    acquire_process_owner_identity_lock,
    lock_processes_for_owner_deactivation,
)
from app.services._vendor_owner_lock import (
    acquire_vendor_owner_identity_lock,
    lock_vendors_for_owner_deactivation,
)
from app.services.transaction_boundary import commit_service_boundary

from .core import _already_flagged, _create_orphan, _create_orphan_idempotent
from .logging import logger
from .resolution import _get_fallback_owner_id


async def flag_orphaned_items(db: AsyncSession, user_id: int) -> list[OrphanedItem]:
    """
    Flag all items owned by a user as orphaned.

    Called when a user is being deactivated.

    Args:
        db: Database session
        user_id: ID of user being deactivated

    Returns:
        List of created OrphanedItem records
    """
    # Every full deactivation path enters the Process ownership protocol here,
    # even if its caller already acquired the transaction advisory lock.
    await acquire_process_owner_identity_lock(db, user_id=user_id)
    await acquire_asset_owner_identity_lock(db, user_id=user_id)
    await acquire_vendor_owner_identity_lock(db, user_id=user_id)
    created_records = []

    # Find live risks owned by this user
    risks_result = await db.execute(select(Risk).where(Risk.owner_id == user_id, Risk.live()))
    risks = risks_result.scalars().all()

    for risk in risks:
        if await _already_flagged(db, "risk", risk.id):
            continue
        orphan = await _create_orphan(db, "risk", risk.id, user_id)
        created_records.append(orphan)

    # Find live controls owned by this user
    controls_result = await db.execute(select(Control).where(Control.control_owner_id == user_id, Control.live()))
    controls = controls_result.scalars().all()

    for control in controls:
        if await _already_flagged(db, "control", control.id):
            continue
        orphan = await _create_orphan(db, "control", control.id, user_id)
        created_records.append(orphan)

    # Find live KRIs on live risks whose reporting owner is this user
    kris_result = await db.execute(
        select(KeyRiskIndicator)
        .join(Risk, Risk.id == KeyRiskIndicator.risk_id)
        .where(
            KeyRiskIndicator.reporting_owner_id == user_id,
            KeyRiskIndicator.live(),
            Risk.live(),
        )
    )
    kris = kris_result.scalars().all()

    for kri in kris:
        if await _already_flagged(db, "kri", kri.id):
            continue
        orphan = await _create_orphan(db, "kri", kri.id, user_id)
        created_records.append(orphan)

    threat_records, threat_count = await _flag_orphaned_threats(db, user_id=user_id)
    created_records.extend(threat_records)

    process_records, process_count = await _flag_orphaned_processes(db, user_id=user_id)
    created_records.extend(process_records)

    asset_records, asset_count = await _flag_orphaned_assets(db, user_id=user_id)
    created_records.extend(asset_records)

    vendor_records, vendor_count = await _flag_orphaned_vendors(db, user_id=user_id)
    created_records.extend(vendor_records)

    await db.flush()

    logger.info(
        f"Flagged {len(created_records)} orphaned items for user {user_id}: "
        f"{len(risks)} risks, {len(controls)} controls, {len(kris)} kris, {threat_count} threats, "
        f"{process_count} processes, {asset_count} asset responsibilities, "
        f"{vendor_count} vendors"
    )

    return created_records


async def _flag_orphaned_vendors(
    db: AsyncSession,
    *,
    user_id: int,
) -> tuple[list[OrphanedItem], int]:
    vendors = await lock_vendors_for_owner_deactivation(db, user_id=user_id)
    created_records: list[OrphanedItem] = []
    for vendor in vendors:
        if await _already_flagged(
            db,
            "vendor",
            vendor.id,
            responsibility_role="outsourcing_owner",
        ):
            continue
        created_records.append(
            await _create_orphan(
                db,
                "vendor",
                vendor.id,
                user_id,
                responsibility_role="outsourcing_owner",
            )
        )
    return created_records, len(vendors)


async def _flag_orphaned_assets(
    db: AsyncSession,
    *,
    user_id: int,
) -> tuple[list[OrphanedItem], int]:
    assets = await lock_assets_for_owner_deactivation(db, user_id=user_id)
    created_records: list[OrphanedItem] = []
    for asset in assets:
        roles = []
        if asset.business_owner_user_id == user_id:
            roles.append("business_owner")
        if asset.ict_owner_user_id == user_id:
            roles.append("ict_owner")
        for responsibility_role in roles:
            if await _already_flagged(
                db,
                "asset",
                asset.id,
                responsibility_role=responsibility_role,
            ):
                continue
            created_records.append(
                await _create_orphan(
                    db,
                    "asset",
                    asset.id,
                    user_id,
                    responsibility_role=responsibility_role,
                )
            )
    return created_records, len(created_records)


async def _flag_orphaned_processes(
    db: AsyncSession,
    *,
    user_id: int,
) -> tuple[list[OrphanedItem], int]:
    processes = await lock_processes_for_owner_deactivation(db, user_id=user_id)
    created_records = []
    for process in processes:
        if await _already_flagged(db, "process", process.id):
            continue
        created_records.append(await _create_orphan(db, "process", process.id, user_id))
    return created_records, len(processes)


async def _flag_orphaned_threats(
    db: AsyncSession,
    *,
    user_id: int,
) -> tuple[list[OrphanedItem], int]:
    threats_result = await db.execute(
        select(Threat).where(Threat.threat_steward_user_id == user_id, Threat.live())
    )
    threats = threats_result.scalars().all()
    created_records = []
    for threat in threats:
        if await _already_flagged(db, "threat", threat.id):
            continue
        created_records.append(await _create_orphan(db, "threat", threat.id, user_id))
    return created_records, len(threats)


async def flag_orphaned_threats(
    db: AsyncSession,
    user_id: int,
) -> list[OrphanedItem]:
    """Flag only Threat stewardship lost by an active CISO role transition."""
    created_records, threat_count = await _flag_orphaned_threats(db, user_id=user_id)
    await db.flush()
    logger.info(
        "Flagged %s orphaned threats for former CISO user %s from %s stewarded threats",
        len(created_records),
        user_id,
        threat_count,
    )
    return created_records


async def scan_uncategorised_items(db: AsyncSession) -> int:
    """
    Scan for items in 'Uncategorised' department and flag them as orphans.

    Returns number of newly flagged items.
    """
    # Find Uncategorised department
    uncat_result = await db.execute(select(Department).where(Department.code == "UNCAT"))
    uncat_dept = uncat_result.scalar_one_or_none()

    if not uncat_dept:
        return 0

    new_orphans_count = 0
    fallback_owner_id = await _get_fallback_owner_id(db)

    processed_risk_ids = set()
    processed_control_ids = set()

    # 1. Scan Risks
    # Find risks in UNCAT that are NOT in orphaned_items (pending)

    pending_risk_ids_stmt = select(OrphanedItem.item_id).where(
        OrphanedItem.item_type == "risk",
        OrphanedItem.status == "pending",
    )

    risk_stmt = (
        select(Risk)
        .where(Risk.department_id == uncat_dept.id, Risk.live())
        .where(Risk.id.not_in(pending_risk_ids_stmt))
    )

    risk_result = await db.execute(risk_stmt)
    uncat_risks = risk_result.scalars().all()

    for risk in uncat_risks:
        # Determine previous owner
        # If owner is None, use fallback admin. If no fallback, skip (can't satisfy FK)
        prev_owner_id = risk.owner_id or fallback_owner_id

        if not prev_owner_id:
            logger.warning(f"Skipping headless Risk {risk.id} in Uncategorised - no owner or fallback admin found")
            continue

        _orphan, created = await _create_orphan_idempotent(db, "risk", risk.id, prev_owner_id)
        if created:
            new_orphans_count += 1
        processed_risk_ids.add(risk.id)

    # 2. Scan Controls
    pending_control_ids_stmt = select(OrphanedItem.item_id).where(
        OrphanedItem.item_type == "control",
        OrphanedItem.status == "pending",
    )

    control_stmt = (
        select(Control)
        .where(Control.department_id == uncat_dept.id, Control.live())
        .where(Control.id.not_in(pending_control_ids_stmt))
    )

    control_result = await db.execute(control_stmt)
    uncat_controls = control_result.scalars().all()

    for control in uncat_controls:
        # Controls have more fallback options
        prev_owner_id = control.control_owner_id or control.created_by_id or control.updated_by_id or fallback_owner_id

        if not prev_owner_id:
            logger.warning(f"Skipping headless Control {control.id} in Uncategorised - no owner found")
            continue

        _orphan, created = await _create_orphan_idempotent(db, "control", control.id, prev_owner_id)
        if created:
            new_orphans_count += 1
        processed_control_ids.add(control.id)

    # 3. Scan KRIs without Risks
    # Note: risk_id is mandatory in DB, but we might want to flag KRIs
    # that are somehow floating or in UNCAT (though they belong to Risks).
    # "KRI NOT LINKED TO A RISK" (User requirement)
    # We'll check for any KRI records that for some reason have missing Risk links
    # (unlikely due to FK) or KRIs that belong to "Uncategorised" risks.

    # For now, let's scan for KRIs whose parent RISK is in UNCAT dept
    pending_kri_ids_stmt = select(OrphanedItem.item_id).where(
        OrphanedItem.item_type == "kri",
        OrphanedItem.status == "pending",
    )

    from sqlalchemy.orm import selectinload

    kri_stmt = (
        select(KeyRiskIndicator)
        .options(selectinload(KeyRiskIndicator.risk))
        .join(Risk)
        .where(Risk.department_id == uncat_dept.id, KeyRiskIndicator.live(), Risk.live())
        .where(KeyRiskIndicator.id.not_in(pending_kri_ids_stmt))
    )

    kri_result = await db.execute(kri_stmt)
    uncat_kris = kri_result.scalars().all()

    for kri in uncat_kris:
        # KRIs don't have separate owners, they follow the Risk owner
        # We use the Risk owner as the previous owner for the orphan record
        prev_owner_id = kri.risk.owner_id or fallback_owner_id

        if not prev_owner_id:
            continue

        _orphan, created = await _create_orphan_idempotent(db, "kri", kri.id, prev_owner_id)
        if created:
            new_orphans_count += 1

    # 4. Scan Controls without Risk Linkage

    # "CONTROLS: NO DEPARTMENT, NO OWNER OR NO RISK LINKAGE"
    from app.models.risk import ControlRiskLink

    # Controls with NO risk links
    linked_control_ids = select(ControlRiskLink.control_id).distinct()

    unlinked_control_stmt = (
        select(Control)
        .where(Control.live())
        .where(Control.id.not_in(linked_control_ids))
        .where(Control.id.not_in(pending_control_ids_stmt))
    )

    unlinked_control_result = await db.execute(unlinked_control_stmt)
    unlinked_controls = unlinked_control_result.scalars().all()

    for control in unlinked_controls:
        if control.id in processed_control_ids:
            continue

        prev_owner_id = control.control_owner_id or control.created_by_id or fallback_owner_id
        if not prev_owner_id:
            continue

        _orphan, created = await _create_orphan_idempotent(db, "control", control.id, prev_owner_id)
        if created:
            new_orphans_count += 1

    if new_orphans_count > 0:
        await commit_service_boundary(db, boundary="orphaned_items.flag")
        logger.info(f"Uncategorised/Orphan Sweep: Flagged {new_orphans_count} new orphaned items")

    return new_orphans_count
