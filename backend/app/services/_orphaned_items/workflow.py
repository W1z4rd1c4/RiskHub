from __future__ import annotations

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import get_user_department_ids
from app.models.asset import Asset
from app.models.control import Control
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.orphaned_item import OrphanedItem
from app.models.process import Process
from app.models.risk import ControlRiskLink, Risk
from app.models.threat import Threat
from app.models.user import User
from app.models.vendor import Vendor

from .governance import orphan_capability_flags


class OrphanResolutionConflict(ValueError):
    """Raised when an orphan resolution no longer matches current state."""


async def _uncategorised_department_id(db: AsyncSession) -> int | None:
    from app.models.department import Department

    return (await db.execute(select(Department.id).where(Department.code == "UNCAT"))).scalar_one_or_none()


async def get_orphan_item_department_id(db: AsyncSession, orphan: OrphanedItem) -> int | None:
    if orphan.item_type == "risk":
        return (await db.execute(select(Risk.department_id).where(Risk.id == orphan.item_id))).scalar_one_or_none()
    if orphan.item_type == "control":
        return (
            await db.execute(select(Control.department_id).where(Control.id == orphan.item_id))
        ).scalar_one_or_none()
    if orphan.item_type == "kri":
        return (
            await db.execute(
                select(Risk.department_id)
                .select_from(KeyRiskIndicator)
                .join(Risk, Risk.id == KeyRiskIndicator.risk_id)
                .where(KeyRiskIndicator.id == orphan.item_id)
            )
        ).scalar_one_or_none()
    if orphan.item_type == "threat":
        return None
    if orphan.item_type == "process":
        return (
            await db.execute(
                select(Process.owning_department_id).where(Process.id == orphan.item_id)
            )
        ).scalar_one_or_none()
    if orphan.item_type == "asset":
        return (
            await db.execute(
                select(Asset.owning_department_id).where(Asset.id == orphan.item_id)
            )
        ).scalar_one_or_none()
    if orphan.item_type == "vendor":
        return (
            await db.execute(
                select(Vendor.department_id).where(Vendor.id == orphan.item_id)
            )
        ).scalar_one_or_none()
    return None


async def can_view_orphan(db: AsyncSession, current_user: User, orphan: OrphanedItem) -> bool:
    dept_ids = get_user_department_ids(current_user)
    if dept_ids is None:
        return True
    if not dept_ids:
        return False
    return await get_orphan_item_department_id(db, orphan) in set(dept_ids)


def is_kri_reporting_owner_orphan(
    orphan: OrphanedItem,
    kri: KeyRiskIndicator | None,
    *,
    uncat_dept_id: int | None = None,
    previous_owner_active: bool | None = None,
) -> bool:
    """Return True when a KRI orphan targets a deactivated reporting_owner_id."""
    if orphan.item_type != "kri" or kri is None:
        return False
    if kri.reporting_owner_id is None or kri.reporting_owner_id != orphan.previous_owner_id:
        return False
    risk = kri.__dict__.get("risk")
    is_uncat = False
    if risk is not None:
        if uncat_dept_id is not None:
            is_uncat = risk.department_id == uncat_dept_id
        else:
            dept = risk.__dict__.get("department")
            if dept is not None:
                is_uncat = dept.code == "UNCAT"
    if is_uncat:
        if previous_owner_active is None:
            prev_owner = orphan.__dict__.get("previous_owner")
            if prev_owner is not None:
                previous_owner_active = bool(prev_owner.is_active)
        if previous_owner_active is not False:
            return False
    return True


def orphan_capabilities(
    orphan: OrphanedItem,
    *,
    kri: KeyRiskIndicator | None = None,
) -> dict[str, bool]:
    return orphan_capability_flags(
        orphan.item_type,
        is_pending=orphan.status == "pending",
        kri_reporting_owner=is_kri_reporting_owner_orphan(orphan, kri),
    )


async def assert_orphan_still_matches_target_state(
    db: AsyncSession,
    *,
    orphan: OrphanedItem,
    target_entity: Risk | Control | KeyRiskIndicator | Threat | Process | Asset | Vendor,
    kri_reporting_owner: bool | None = None,
) -> None:
    uncat_dept_id = await _uncategorised_department_id(db)

    if orphan.item_type == "risk":
        risk = target_entity
        if not isinstance(risk, Risk):
            raise AssertionError("Expected risk to be a Risk")
        if risk.owner_id in {None, orphan.previous_owner_id} or risk.department_id == uncat_dept_id:
            return
        raise OrphanResolutionConflict(f"Orphaned item {orphan.id} no longer matches current risk state")

    if orphan.item_type == "control":
        control = target_entity
        if not isinstance(control, Control):
            raise AssertionError("Expected control to be a Control")
        has_link = await db.scalar(select(exists().where(ControlRiskLink.control_id == control.id)))
        if (
            control.control_owner_id in {None, orphan.previous_owner_id}
            or control.department_id == uncat_dept_id
            or not has_link
        ):
            return
        raise OrphanResolutionConflict(f"Orphaned item {orphan.id} no longer matches current control state")

    if orphan.item_type == "kri":
        kri = target_entity
        if not isinstance(kri, KeyRiskIndicator):
            raise AssertionError("Expected kri to be a KeyRiskIndicator")
        if kri_reporting_owner is True:
            if kri.reporting_owner_id in {None, orphan.previous_owner_id}:
                return
            owner_is_active = await db.scalar(select(User.is_active).where(User.id == kri.reporting_owner_id))
            if owner_is_active is not True:
                return
            raise OrphanResolutionConflict(f"Orphaned item {orphan.id} no longer matches current KRI state")
        risk_department_id = (
            await db.execute(select(Risk.department_id).where(Risk.id == kri.risk_id))
        ).scalar_one_or_none()
        if risk_department_id == uncat_dept_id:
            return
        if kri_reporting_owner is None:
            if kri.reporting_owner_id is not None and kri.reporting_owner_id == orphan.previous_owner_id:
                return
            if kri.reporting_owner_id is not None:
                owner_is_active = await db.scalar(select(User.is_active).where(User.id == kri.reporting_owner_id))
                if owner_is_active is not True:
                    return
        raise OrphanResolutionConflict(f"Orphaned item {orphan.id} no longer matches current KRI state")

    if orphan.item_type == "threat":
        threat = target_entity
        if not isinstance(threat, Threat):
            raise AssertionError("Expected threat to be a Threat")
        if threat.threat_steward_user_id in {None, orphan.previous_owner_id}:
            return
        raise OrphanResolutionConflict(f"Orphaned item {orphan.id} no longer matches current threat state")

    if orphan.item_type == "process":
        process = target_entity
        if not isinstance(process, Process):
            raise AssertionError("Expected process to be a Process")
        if process.process_owner_user_id in {None, orphan.previous_owner_id}:
            return
        raise OrphanResolutionConflict(
            f"Orphaned item {orphan.id} no longer matches current process state"
        )

    if orphan.item_type == "asset":
        asset = target_entity
        if not isinstance(asset, Asset):
            raise AssertionError("Expected asset to be a Asset")
        if orphan.responsibility_role == "business_owner":
            current_owner_id = asset.business_owner_user_id
        elif orphan.responsibility_role == "ict_owner":
            current_owner_id = asset.ict_owner_user_id
        else:
            raise OrphanResolutionConflict(
                f"Orphaned Asset item {orphan.id} has no responsibility role"
            )
        if current_owner_id in {None, orphan.previous_owner_id}:
            return
        raise OrphanResolutionConflict(
            f"Orphaned item {orphan.id} no longer matches current asset state"
        )

    if orphan.item_type == "vendor":
        vendor = target_entity
        if not isinstance(vendor, Vendor):
            raise AssertionError("Expected vendor to be a Vendor")
        if vendor.outsourcing_owner_user_id in {None, orphan.previous_owner_id}:
            return
        raise OrphanResolutionConflict(
            f"Orphaned item {orphan.id} no longer matches current vendor state"
        )
