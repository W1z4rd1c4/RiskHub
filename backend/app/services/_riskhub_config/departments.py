"""Department configuration policy and serialization helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import overload

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.exceptions import NotFoundError
from app.models import (
    Asset,
    Control,
    Issue,
    IssueStatus,
    KeyRiskIndicator,
    OrphanedItem,
    Process,
    Risk,
    User,
    Vendor,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.department import Department
from app.schemas.riskhub import DepartmentHubRead
from app.services._authorization_capabilities import department_capabilities
from app.services._org_chart import validate_department_manager_membership

from .lifecycle import ConfigAuditPlan, build_config_audit_plan


@dataclass(frozen=True)
class DepartmentDependencyCounts:
    users: int = 0
    risks: int = 0
    controls: int = 0
    kris: int = 0
    vendors: int = 0
    pending_orphans: int = 0
    processes: int = 0
    assets: int = 0
    issues: int = 0

    @property
    def blocks_delete(self) -> bool:
        return any(
            count > 0
            for count in (
                self.users,
                self.risks,
                self.controls,
                self.kris,
                self.vendors,
                self.pending_orphans,
                self.processes,
                self.assets,
                self.issues,
            )
        )


def department_to_read(department: Department, counts: DepartmentDependencyCounts) -> DepartmentHubRead:
    return DepartmentHubRead(
        id=department.id,
        name=department.name,
        code=department.code if hasattr(department, "code") else None,
        manager_id=department.manager_id,
        manager_name=department.manager.name if department.manager else None,
        is_active=department.is_active,
        user_count=counts.users,
        risk_count=counts.risks,
        control_count=counts.controls,
        kri_count=counts.kris,
        vendor_count=counts.vendors,
        pending_orphan_count=counts.pending_orphans,
        capabilities=department_capabilities(department, counts),
    )


def _department_audit_plan(
    department: Department,
    *,
    action: ActivityAction,
    verb: str,
    safe_description: str | None = None,
) -> ConfigAuditPlan:
    return build_config_audit_plan(
        action=action,
        entity_type=ActivityEntityType.DEPARTMENT,
        entity_id=department.id,
        entity_name=department.name,
        safe_entity_label=department.code or department.name,
        safe_description=safe_description,
        safe_description_siem=safe_description,
        description=f"{verb} department: {department.name}",
    )


def department_create_audit_plan(department: Department) -> ConfigAuditPlan:
    return _department_audit_plan(department, action=ActivityAction.CREATE, verb="Created")


def department_update_audit_plan(department: Department) -> ConfigAuditPlan:
    return _department_audit_plan(department, action=ActivityAction.UPDATE, verb="Updated")


def department_delete_audit_plan(department: Department) -> ConfigAuditPlan:
    return _department_audit_plan(department, action=ActivityAction.DELETE, verb="Deleted")


def department_restore_audit_plan(department: Department) -> ConfigAuditPlan:
    return _department_audit_plan(
        department,
        action=ActivityAction.UPDATE,
        verb="Restored",
        safe_description="Restored department",
    )


async def load_department_for_update(db: AsyncSession, department_id: int) -> Department:
    result = await db.execute(
        select(Department)
        .options(selectinload(Department.manager), selectinload(Department.users))
        .where(Department.id == department_id)
        .with_for_update()
    )
    department = result.scalar_one_or_none()
    if not department:
        raise NotFoundError("Department not found")
    return department


async def validate_department_manager(
    db: AsyncSession,
    manager_id: int | None,
    *,
    department_id: int | None = None,
) -> None:
    await validate_department_manager_membership(db, department_id=department_id, manager_id=manager_id)


async def _batch_department_dependency_counts(
    db: AsyncSession,
    department_ids: Sequence[int],
) -> dict[int, DepartmentDependencyCounts]:
    dept_ids = sorted(set(department_ids))
    if not dept_ids:
        return {}

    async def _grouped_counts(stmt) -> dict[int, int]:
        rows = (await db.execute(stmt)).all()
        return {int(dept_id): int(count) for dept_id, count in rows if dept_id is not None}

    users = await _grouped_counts(
        select(User.department_id, func.count(User.id))
        .where(User.department_id.in_(dept_ids), User.is_active.is_(True))
        .group_by(User.department_id)
    )
    risks = await _grouped_counts(
        select(Risk.department_id, func.count(Risk.id))
        .where(Risk.department_id.in_(dept_ids))
        .group_by(Risk.department_id)
    )
    controls = await _grouped_counts(
        select(Control.department_id, func.count(Control.id))
        .where(Control.department_id.in_(dept_ids))
        .group_by(Control.department_id)
    )
    kris = await _grouped_counts(
        select(Risk.department_id, func.count(KeyRiskIndicator.id))
        .join(Risk, Risk.id == KeyRiskIndicator.risk_id)
        .where(Risk.department_id.in_(dept_ids))
        .group_by(Risk.department_id)
    )
    vendors = await _grouped_counts(
        select(Vendor.department_id, func.count(Vendor.id))
        .where(Vendor.department_id.in_(dept_ids))
        .group_by(Vendor.department_id)
    )
    processes = await _grouped_counts(
        select(Process.owning_department_id, func.count(Process.id))
        .where(Process.owning_department_id.in_(dept_ids), Process.is_archived.is_(False))
        .group_by(Process.owning_department_id)
    )
    assets = await _grouped_counts(
        select(Asset.owning_department_id, func.count(Asset.id))
        .where(Asset.owning_department_id.in_(dept_ids), Asset.is_archived.is_(False))
        .group_by(Asset.owning_department_id)
    )
    issues = await _grouped_counts(
        select(Issue.department_id, func.count(Issue.id))
        .where(Issue.department_id.in_(dept_ids), Issue.status != IssueStatus.closed)
        .group_by(Issue.department_id)
    )
    orphan_risk = aliased(Risk)
    orphan_kri_risk = aliased(Risk)
    orphan_dept_col = func.coalesce(
        orphan_risk.department_id,
        Control.department_id,
        orphan_kri_risk.department_id,
        Process.owning_department_id,
        Asset.owning_department_id,
        Vendor.department_id,
    )
    pending_orphans = await _grouped_counts(
        select(orphan_dept_col, func.count(OrphanedItem.id))
        .outerjoin(
            orphan_risk,
            (OrphanedItem.item_type == "risk") & (orphan_risk.id == OrphanedItem.item_id),
        )
        .outerjoin(
            Control,
            (OrphanedItem.item_type == "control") & (Control.id == OrphanedItem.item_id),
        )
        .outerjoin(
            KeyRiskIndicator,
            (OrphanedItem.item_type == "kri") & (KeyRiskIndicator.id == OrphanedItem.item_id),
        )
        .outerjoin(orphan_kri_risk, orphan_kri_risk.id == KeyRiskIndicator.risk_id)
        .outerjoin(
            Process,
            (OrphanedItem.item_type == "process") & (Process.id == OrphanedItem.item_id),
        )
        .outerjoin(
            Asset,
            (OrphanedItem.item_type == "asset") & (Asset.id == OrphanedItem.item_id),
        )
        .outerjoin(
            Vendor,
            (OrphanedItem.item_type == "vendor") & (Vendor.id == OrphanedItem.item_id),
        )
        .where(OrphanedItem.status == "pending")
        .where(orphan_dept_col.in_(dept_ids))
        .group_by(orphan_dept_col)
    )
    return {
        dept_id: DepartmentDependencyCounts(
            users=users.get(dept_id, 0),
            risks=risks.get(dept_id, 0),
            controls=controls.get(dept_id, 0),
            kris=kris.get(dept_id, 0),
            vendors=vendors.get(dept_id, 0),
            pending_orphans=pending_orphans.get(dept_id, 0),
            processes=processes.get(dept_id, 0),
            assets=assets.get(dept_id, 0),
            issues=issues.get(dept_id, 0),
        )
        for dept_id in dept_ids
    }


@overload
async def get_department_dependency_counts(
    db: AsyncSession, department_id: int
) -> DepartmentDependencyCounts: ...


@overload
async def get_department_dependency_counts(
    db: AsyncSession, department_id: Sequence[int]
) -> dict[int, DepartmentDependencyCounts]: ...


async def get_department_dependency_counts(
    db: AsyncSession,
    department_id: int | Sequence[int],
) -> DepartmentDependencyCounts | dict[int, DepartmentDependencyCounts]:
    if isinstance(department_id, int):
        counts_by_dept = await _batch_department_dependency_counts(db, [department_id])
        return counts_by_dept.get(department_id, DepartmentDependencyCounts())
    return await _batch_department_dependency_counts(db, department_id)
