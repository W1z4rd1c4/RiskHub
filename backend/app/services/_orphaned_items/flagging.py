from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import utc_now
from app.models.control import Control
from app.models.department import Department
from app.models.issue import (
    Issue,
    IssueRemediationPlan,
    IssueRemediationStatus,
    IssueStatus,
)
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.orphaned_item import OrphanedItem
from app.models.risk import Risk
from app.models.risk_questionnaire import RiskQuestionnaire, RiskQuestionnaireStatus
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

from .core import _already_flagged, _create_orphan
from .logging import logger
from .resolution import _get_fallback_owner_id


async def _load_existing_pending_orphan_keys(
    db: AsyncSession,
    *,
    item_type: str | None = None,
) -> set[tuple[str, int, str | None]]:
    stmt = select(
        OrphanedItem.item_type,
        OrphanedItem.item_id,
        OrphanedItem.responsibility_role,
    ).where(OrphanedItem.status == "pending")
    if item_type is not None:
        stmt = stmt.where(OrphanedItem.item_type == item_type)
    rows = (await db.execute(stmt)).all()
    return {(row.item_type, row.item_id, row.responsibility_role) for row in rows}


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
    existing_pending_keys = await _load_existing_pending_orphan_keys(db)
    created_records = []

    # Find risks owned by this user
    risks_result = await db.execute(select(Risk).where(Risk.owner_id == user_id))
    risks = risks_result.scalars().all()

    for risk in risks:
        key = ("risk", risk.id, None)
        if key in existing_pending_keys:
            continue
        orphan = await _create_orphan(db, "risk", risk.id, user_id)
        existing_pending_keys.add(key)
        created_records.append(orphan)

    # Find controls owned by this user
    controls_result = await db.execute(select(Control).where(Control.control_owner_id == user_id))
    controls = controls_result.scalars().all()

    for control in controls:
        key = ("control", control.id, None)
        if key in existing_pending_keys:
            continue
        orphan = await _create_orphan(db, "control", control.id, user_id)
        existing_pending_keys.add(key)
        created_records.append(orphan)

    # Find KRIs where this user is the reporting owner
    kris_result = await db.execute(
        select(KeyRiskIndicator).where(KeyRiskIndicator.reporting_owner_id == user_id)
    )
    kris = kris_result.scalars().all()

    for kri in kris:
        key = ("kri", kri.id, None)
        if key in existing_pending_keys:
            continue
        orphan = await _create_orphan(db, "kri", kri.id, user_id)
        existing_pending_keys.add(key)
        created_records.append(orphan)

    # Unassign deactivated user from open Issues and non-completed Remediation Plans
    open_issues = (
        await db.execute(
            select(Issue)
            .where(Issue.owner_user_id == user_id, Issue.status != IssueStatus.closed)
            .order_by(Issue.id)
            .with_for_update()
        )
    ).scalars().all()
    for issue in open_issues:
        issue.owner_user_id = None

    open_plans = (
        await db.execute(
            select(IssueRemediationPlan)
            .where(
                IssueRemediationPlan.owner_user_id == user_id,
                IssueRemediationPlan.status != IssueRemediationStatus.completed,
            )
            .order_by(IssueRemediationPlan.id)
            .with_for_update()
        )
    ).scalars().all()
    for plan in open_plans:
        plan.owner_user_id = None

    # Reassign open RiskQuestionnaires to an active parent Risk owner when available
    open_questionnaires = (
        await db.execute(
            select(RiskQuestionnaire)
            .options(selectinload(RiskQuestionnaire.risk).selectinload(Risk.owner))
            .where(
                RiskQuestionnaire.assigned_to_user_id == user_id,
                RiskQuestionnaire.status.in_(
                    (RiskQuestionnaireStatus.sent, RiskQuestionnaireStatus.in_progress)
                ),
            )
            .order_by(RiskQuestionnaire.id)
            .with_for_update()
        )
    ).scalars().all()
    reassigned_questionnaires = 0
    unreassigned_questionnaires = 0
    for questionnaire in open_questionnaires:
        parent_risk = questionnaire.risk
        if (
            parent_risk is not None
            and parent_risk.owner_id is not None
            and parent_risk.owner_id != user_id
            and parent_risk.owner is not None
            and parent_risk.owner.is_active
        ):
            questionnaire.assigned_to_user_id = parent_risk.owner_id
            reassigned_questionnaires += 1
        else:
            unreassigned_questionnaires += 1
    if unreassigned_questionnaires:
        logger.warning(
            "User %s deactivation left %s open risk questionnaire(s) awaiting parent risk reassignment",
            user_id,
            unreassigned_questionnaires,
        )

    threat_records, threat_count = await _flag_orphaned_threats(
        db,
        user_id=user_id,
        existing_pending_keys=existing_pending_keys,
    )
    created_records.extend(threat_records)

    process_records, process_count = await _flag_orphaned_processes(
        db,
        user_id=user_id,
        existing_pending_keys=existing_pending_keys,
    )
    created_records.extend(process_records)

    asset_records, asset_count = await _flag_orphaned_assets(
        db,
        user_id=user_id,
        existing_pending_keys=existing_pending_keys,
    )
    created_records.extend(asset_records)

    vendor_records, vendor_count = await _flag_orphaned_vendors(
        db,
        user_id=user_id,
        existing_pending_keys=existing_pending_keys,
    )
    created_records.extend(vendor_records)

    await db.flush()

    logger.info(
        f"Flagged {len(created_records)} orphaned items for user {user_id}: "
        f"{len(risks)} risks, {len(controls)} controls, {len(kris)} kris, "
        f"{threat_count} threats, {process_count} processes, "
        f"{asset_count} asset responsibilities, {vendor_count} vendors "
        f"(unassigned {len(open_issues)} issues, {len(open_plans)} remediation plans; "
        f"reassigned {reassigned_questionnaires} open questionnaires)"
    )

    return created_records


async def _flag_orphaned_vendors(
    db: AsyncSession,
    *,
    user_id: int,
    existing_pending_keys: set[tuple[str, int, str | None]] | None = None,
) -> tuple[list[OrphanedItem], int]:
    vendors = await lock_vendors_for_owner_deactivation(db, user_id=user_id)
    created_records: list[OrphanedItem] = []
    for vendor in vendors:
        key: tuple[str, int, str | None] = ("vendor", vendor.id, "outsourcing_owner")
        if existing_pending_keys is not None:
            if key in existing_pending_keys:
                continue
        elif await _already_flagged(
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
        if existing_pending_keys is not None:
            existing_pending_keys.add(key)
    return created_records, len(vendors)


async def _flag_orphaned_assets(
    db: AsyncSession,
    *,
    user_id: int,
    existing_pending_keys: set[tuple[str, int, str | None]] | None = None,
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
            key: tuple[str, int, str | None] = ("asset", asset.id, responsibility_role)
            if existing_pending_keys is not None:
                if key in existing_pending_keys:
                    continue
            elif await _already_flagged(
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
            if existing_pending_keys is not None:
                existing_pending_keys.add(key)
    return created_records, len(created_records)


async def _flag_orphaned_processes(
    db: AsyncSession,
    *,
    user_id: int,
    existing_pending_keys: set[tuple[str, int, str | None]] | None = None,
) -> tuple[list[OrphanedItem], int]:
    processes = await lock_processes_for_owner_deactivation(db, user_id=user_id)
    created_records = []
    for process in processes:
        key: tuple[str, int, str | None] = ("process", process.id, None)
        if existing_pending_keys is not None:
            if key in existing_pending_keys:
                continue
        elif await _already_flagged(db, "process", process.id):
            continue
        created_records.append(await _create_orphan(db, "process", process.id, user_id))
        if existing_pending_keys is not None:
            existing_pending_keys.add(key)
    return created_records, len(processes)


async def _flag_orphaned_threats(
    db: AsyncSession,
    *,
    user_id: int,
    existing_pending_keys: set[tuple[str, int, str | None]] | None = None,
) -> tuple[list[OrphanedItem], int]:
    threats_result = await db.execute(
        select(Threat).where(Threat.threat_steward_user_id == user_id)
    )
    threats = threats_result.scalars().all()
    created_records = []
    for threat in threats:
        key: tuple[str, int, str | None] = ("threat", threat.id, None)
        if existing_pending_keys is not None:
            if key in existing_pending_keys:
                continue
        elif await _already_flagged(db, "threat", threat.id):
            continue
        created_records.append(await _create_orphan(db, "threat", threat.id, user_id))
        if existing_pending_keys is not None:
            existing_pending_keys.add(key)
    return created_records, len(threats)


async def flag_orphaned_threats(
    db: AsyncSession,
    user_id: int,
) -> list[OrphanedItem]:
    """Flag only Threat stewardship lost by an active CISO role transition."""
    existing_pending_keys = await _load_existing_pending_orphan_keys(db, item_type="threat")
    created_records, threat_count = await _flag_orphaned_threats(
        db,
        user_id=user_id,
        existing_pending_keys=existing_pending_keys,
    )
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

    risk_stmt = select(Risk).where(Risk.department_id == uncat_dept.id).where(Risk.id.not_in(pending_risk_ids_stmt))

    risk_result = await db.execute(risk_stmt)
    uncat_risks = risk_result.scalars().all()

    for risk in uncat_risks:
        # Determine previous owner
        # If owner is None, use fallback admin. If no fallback, skip (can't satisfy FK)
        prev_owner_id = risk.owner_id or fallback_owner_id

        if not prev_owner_id:
            logger.warning(f"Skipping headless Risk {risk.id} in Uncategorised - no owner or fallback admin found")
            continue

        orphan = OrphanedItem(
            item_type="risk",
            item_id=risk.id,
            previous_owner_id=prev_owner_id,
            status="pending",
            orphaned_at=utc_now(),
        )
        db.add(orphan)
        new_orphans_count += 1
        processed_risk_ids.add(risk.id)

    # 2. Scan Controls
    pending_control_ids_stmt = select(OrphanedItem.item_id).where(
        OrphanedItem.item_type == "control",
        OrphanedItem.status == "pending",
    )

    control_stmt = (
        select(Control).where(Control.department_id == uncat_dept.id).where(Control.id.not_in(pending_control_ids_stmt))
    )

    control_result = await db.execute(control_stmt)
    uncat_controls = control_result.scalars().all()

    for control in uncat_controls:
        # Controls have more fallback options
        prev_owner_id = control.control_owner_id or control.created_by_id or control.updated_by_id or fallback_owner_id

        if not prev_owner_id:
            logger.warning(f"Skipping headless Control {control.id} in Uncategorised - no owner found")
            continue

        orphan = OrphanedItem(
            item_type="control",
            item_id=control.id,
            previous_owner_id=prev_owner_id,
            status="pending",
            orphaned_at=utc_now(),
        )
        db.add(orphan)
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

    from app.models.key_risk_indicator import KeyRiskIndicator

    kri_stmt = (
        select(KeyRiskIndicator)
        .options(selectinload(KeyRiskIndicator.risk))
        .join(Risk)
        .where(Risk.department_id == uncat_dept.id)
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

        orphan = OrphanedItem(
            item_type="kri",
            item_id=kri.id,
            previous_owner_id=prev_owner_id,
            status="pending",
            orphaned_at=utc_now(),
        )
        db.add(orphan)
        new_orphans_count += 1

    # 4. Scan Controls without Risk Linkage

    # "CONTROLS: NO DEPARTMENT, NO OWNER OR NO RISK LINKAGE"
    from app.models.risk import ControlRiskLink

    # Controls with NO risk links
    linked_control_ids = select(ControlRiskLink.control_id).distinct()

    unlinked_control_stmt = (
        select(Control).where(Control.id.not_in(linked_control_ids)).where(Control.id.not_in(pending_control_ids_stmt))
    )

    unlinked_control_result = await db.execute(unlinked_control_stmt)
    unlinked_controls = unlinked_control_result.scalars().all()

    for control in unlinked_controls:
        if control.id in processed_control_ids:
            continue

        prev_owner_id = control.control_owner_id or control.created_by_id or fallback_owner_id
        if not prev_owner_id:
            continue

        orphan = OrphanedItem(
            item_type="control",
            item_id=control.id,
            previous_owner_id=prev_owner_id,
            status="pending",
            orphaned_at=utc_now(),
        )
        db.add(orphan)
        new_orphans_count += 1

    if new_orphans_count > 0:
        await commit_service_boundary(db, boundary="orphaned_items.flag")
        if db.info.get("preview_job") is not True:
            logger.info(f"Uncategorised/Orphan Sweep: Flagged {new_orphans_count} new orphaned items")

    return new_orphans_count
