from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC
from typing import Literal

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.activity_logger import log_activity
from app.core.audit.control import control_display_name
from app.core.audit.kri import kri_display_name
from app.core.audit.risk import risk_display_name
from app.core.audit.types import AuditLogActivity
from app.core.audit.vendor import vendor_link_created, vendor_link_deleted
from app.core.datetime_utils import utc_now
from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError
from app.core.permissions import (
    can_read_control_id,
    can_read_kri_id,
    can_read_risk_id,
    can_read_vendor,
    is_vendor_owner,
    visible_control_ids,
    visible_kri_ids,
    visible_risk_ids,
)
from app.models import (
    Control,
    KeyRiskIndicator,
    Risk,
    User,
    Vendor,
    VendorControlLink,
    VendorKRILink,
    VendorRiskLink,
)
from app.schemas.control import ControlStatusEnum as ControlReadStatusEnum
from app.schemas.vendor_links import LinkedControlRead, LinkedKRIRead, LinkedRiskRead
from app.services._authorization_capabilities import has_capability, require_capability
from app.services._monitoring_response import (
    load_monitoring_response_context,
    serialize_control_brief_for_link,
    serialize_kri_response,
)
from app.services._vendor_governance import (
    VendorLinkField,
    VendorLinkModel,
    create_vendor_link,
    delete_vendor_link,
    require_vendor_access,
)
from app.services.transaction_boundary import commit_service_boundary, rollback_service_boundary_after_failure

VendorLinkKind = Literal["risk", "control", "kri"]


@dataclass(frozen=True)
class VendorLinkTarget:
    kind: VendorLinkKind
    link_model: VendorLinkModel
    entity_field: VendorLinkField
    entity_permission: str
    not_found_detail: str


def vendor_link_target(kind: VendorLinkKind) -> VendorLinkTarget:
    if kind == "risk":
        return VendorLinkTarget(
            kind=kind,
            link_model=VendorRiskLink,
            entity_field="risk_id",
            entity_permission="risks",
            not_found_detail="Risk not found",
        )
    if kind == "control":
        return VendorLinkTarget(
            kind=kind,
            link_model=VendorControlLink,
            entity_field="control_id",
            entity_permission="controls",
            not_found_detail="Control not found",
        )
    return VendorLinkTarget(
        kind=kind,
        link_model=VendorKRILink,
        entity_field="kri_id",
        entity_permission="risks",
        not_found_detail="KRI not found",
    )


async def _can_read_risk(db: AsyncSession, current_user: User, risk_id: int) -> bool:
    return await can_read_risk_id(db, current_user, risk_id)


async def _can_read_control(db: AsyncSession, current_user: User, control: Control) -> bool:
    return await can_read_control_id(db, current_user, control.id)


async def _can_read_kri(db: AsyncSession, current_user: User, kri_id: int) -> bool:
    return await can_read_kri_id(db, current_user, kri_id)


async def _ensure_visible_target(
    db: AsyncSession,
    current_user: User,
    target: VendorLinkTarget,
    entity_id: int,
    *,
    require_live: bool = False,
) -> Risk | Control | KeyRiskIndicator:
    if target.kind == "risk":
        risk_result = await db.execute(select(Risk).where(Risk.id == entity_id))
        entity: Risk | Control | KeyRiskIndicator | None = risk_result.scalar_one_or_none()
        if not entity or not await _can_read_risk(db, current_user, entity_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=target.not_found_detail)
    elif target.kind == "control":
        control_result = await db.execute(
            select(Control).options(selectinload(Control.department)).where(Control.id == entity_id)
        )
        entity = control_result.scalar_one_or_none()
        if not entity or not await _can_read_control(db, current_user, entity):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=target.not_found_detail)
    else:
        kri_result = await db.execute(
            select(KeyRiskIndicator)
            .options(selectinload(KeyRiskIndicator.risk))
            .where(KeyRiskIndicator.id == entity_id)
        )
        entity = kri_result.scalar_one_or_none()
        if not entity or not await _can_read_kri(db, current_user, entity_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=target.not_found_detail)

    if require_live and entity.is_archived:
        raise ConflictError(f"Cannot link archived {target.kind}")
    if (
        require_live
        and isinstance(entity, KeyRiskIndicator)
        and entity.risk is not None
        and entity.risk.is_archived
    ):
        raise ConflictError("Cannot link KRI on archived risk")
    return entity


def vendor_link_entity_label(
    entity: Risk | Control | KeyRiskIndicator,
) -> str:
    if isinstance(entity, Risk):
        return risk_display_name(entity)
    if isinstance(entity, Control):
        return control_display_name(entity)
    return kri_display_name(entity)


async def visible_vendor_link_target_label(
    db: AsyncSession,
    *,
    current_user: User,
    target: VendorLinkTarget,
    entity_id: int,
    require_live: bool = False,
) -> str:
    entity = await _ensure_visible_target(
        db,
        current_user,
        target,
        entity_id,
        require_live=require_live,
    )
    return vendor_link_entity_label(entity)


async def _prepare_vendor_link_mutation(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    kind: VendorLinkKind,
    entity_id: int,
    require_live_target: bool = False,
) -> tuple[VendorLinkTarget, Vendor, str]:
    target = vendor_link_target(kind)
    vendor = await require_vendor_access(
        db,
        vendor_id,
        current_user,
        entity_permission=target.entity_permission,
        require_write=True,
    )
    entity_name = await visible_vendor_link_target_label(
        db,
        current_user=current_user,
        target=target,
        entity_id=entity_id,
        require_live=require_live_target,
    )
    return target, vendor, entity_name


async def list_vendor_linked_risks(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
) -> list[LinkedRiskRead]:
    await require_vendor_access(db, vendor_id, current_user, entity_permission="risks")

    result = await db.execute(
        select(VendorRiskLink)
        .options(selectinload(VendorRiskLink.risk).selectinload(Risk.department))
        .where(VendorRiskLink.vendor_id == vendor_id)
    )
    links = list(result.scalars().all())
    readable_risk_ids = await visible_risk_ids(
        db,
        current_user,
        (link.risk.id for link in links if link.risk is not None),
    )

    visible: list[LinkedRiskRead] = []
    for link in links:
        if link.risk and link.risk.id in readable_risk_ids:
            risk = link.risk
            visible.append(
                LinkedRiskRead(
                    id=risk.id,
                    risk_id_code=risk.risk_id_code,
                    name=risk.name,
                    process=risk.process,
                    risk_type=risk.risk_type,
                    category=risk.category,
                    gross_score=risk.gross_score,
                    net_score=risk.net_score,
                    is_priority=risk.is_priority,
                    department_id=risk.department_id,
                    department_name=risk.department.name if getattr(risk, "department", None) else None,
                    status=getattr(risk, "status", None),
                    is_archived=bool(risk.is_archived),
                )
            )
    return visible


async def list_vendor_linked_controls(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
) -> list[LinkedControlRead]:
    await require_vendor_access(db, vendor_id, current_user, entity_permission="controls")

    result = await db.execute(
        select(VendorControlLink)
        .options(
            selectinload(VendorControlLink.control).selectinload(Control.department),
            selectinload(VendorControlLink.control).selectinload(Control.executions),
        )
        .where(VendorControlLink.vendor_id == vendor_id)
    )
    links = list(result.scalars().all())
    readable_control_ids = await visible_control_ids(
        db,
        current_user,
        (link.control.id for link in links if link.control is not None),
    )
    now = utc_now()
    context = await load_monitoring_response_context(db, now=now, today=now.astimezone(UTC).date())

    visible: list[LinkedControlRead] = []
    for link in links:
        if link.control and link.control.id in readable_control_ids:
            control = link.control
            control_brief = serialize_control_brief_for_link(control, context)
            visible.append(
                LinkedControlRead(
                    id=control_brief.id,
                    name=control_brief.name,
                    frequency=control_brief.frequency,
                    risk_level=control_brief.risk_level,
                    department_id=control.department_id,
                    department_name=control.department.name if getattr(control, "department", None) else None,
                    status=ControlReadStatusEnum(control_brief.status.value),
                    is_archived=bool(control.is_archived),
                    monitoring_status=control_brief.monitoring_status,
                    monitoring_status_reason=control_brief.monitoring_status_reason,
                    latest_execution_result=control_brief.latest_execution_result,
                    latest_executed_at=control_brief.latest_executed_at,
                    days_since_last_execution=control_brief.days_since_last_execution,
                    execution_log_count=control_brief.execution_log_count,
                )
            )
    return visible


async def list_vendor_linked_kris(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
) -> list[LinkedKRIRead]:
    await require_vendor_access(db, vendor_id, current_user, entity_permission="risks")

    result = await db.execute(
        select(VendorKRILink)
        .options(
            selectinload(VendorKRILink.kri).selectinload(KeyRiskIndicator.risk).selectinload(Risk.department),
            selectinload(VendorKRILink.kri).selectinload(KeyRiskIndicator.reporting_owner),
        )
        .where(VendorKRILink.vendor_id == vendor_id)
    )
    links = list(result.scalars().all())
    readable_kri_ids = await visible_kri_ids(
        db,
        current_user,
        (link.kri.id for link in links if link.kri is not None),
    )
    now = utc_now()
    context = await load_monitoring_response_context(db, now=now, today=now.astimezone(UTC).date())

    visible: list[LinkedKRIRead] = []
    for link in links:
        kri = link.kri
        if kri is None or kri.id not in readable_kri_ids:
            continue
        brief = serialize_kri_response(kri, context)
        visible.append(
            LinkedKRIRead(
                id=brief.id,
                risk_id=brief.risk_id,
                metric_name=brief.metric_name,
                description=brief.description,
                current_value=brief.current_value,
                lower_limit=brief.lower_limit,
                upper_limit=brief.upper_limit,
                unit=brief.unit,
                frequency=brief.frequency.value if hasattr(brief.frequency, "value") else str(brief.frequency),
                monitoring_status=(
                    brief.monitoring_status.value
                    if hasattr(brief.monitoring_status, "value")
                    else (str(brief.monitoring_status) if brief.monitoring_status is not None else None)
                ),
                monitoring_status_reason=(
                    brief.monitoring_status_reason.value
                    if hasattr(brief.monitoring_status_reason, "value")
                    else (str(brief.monitoring_status_reason) if brief.monitoring_status_reason is not None else None)
                ),
                is_submitted_for_required_period=brief.is_submitted_for_required_period,
                required_period_end=brief.required_period_end,
                required_due_date=brief.required_due_date,
                days_overdue=brief.days_overdue,
                warning_upper_margin_ratio=brief.warning_upper_margin_ratio,
                risk_name=brief.risk_name,
                risk_process=brief.risk_process,
                risk_department_name=brief.risk_department_name,
                is_archived=brief.is_archived,
            )
        )
    return visible


async def link_vendor_target(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    kind: VendorLinkKind,
    entity_id: int,
    request_reason: str | None = None,
    log_activity_func: AuditLogActivity = log_activity,
) -> dict[str, str] | JSONResponse:
    target, vendor, entity_name = await _prepare_vendor_link_mutation(
        db,
        vendor_id=vendor_id,
        current_user=current_user,
        kind=kind,
        entity_id=entity_id,
        require_live_target=True,
    )
    try:
        from app.services._governed_mutations import (
            submit_vendor_relationship_mutation_if_required,
        )

        queued = await submit_vendor_relationship_mutation_if_required(
            db=db,
            vendor=vendor,
            mutation_kind=f"vendor.link.{kind}.add",
            entity_id=entity_id,
            entity_name=entity_name,
            current_user=current_user,
            request_reason=request_reason,
        )
        if queued is not None:
            return queued
        result = await _link_vendor_target_prepared_no_commit(
            db,
            vendor_id=vendor_id,
            current_user=current_user,
            kind=kind,
            entity_id=entity_id,
            target=target,
            vendor=vendor,
            entity_name=entity_name,
            log_activity_func=log_activity_func,
            advance_version=True,
        )
        await commit_service_boundary(db, boundary=f"vendor_link.{kind}.create")
        return result
    except Exception:
        # Keep the relationship mutation and the audit record atomic.
        await rollback_service_boundary_after_failure(
            db,
            boundary=f"vendor_link.{kind}.create",
        )
        raise


async def link_vendor_target_no_commit(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    audit_actor: User | None = None,
    kind: VendorLinkKind,
    entity_id: int,
    log_activity_func: AuditLogActivity = log_activity,
) -> dict[str, str]:
    target, vendor, entity_name = await _prepare_vendor_link_mutation(
        db,
        vendor_id=vendor_id,
        current_user=current_user,
        kind=kind,
        entity_id=entity_id,
        require_live_target=True,
    )
    return await _link_vendor_target_prepared_no_commit(
        db,
        vendor_id=vendor_id,
        current_user=audit_actor or current_user,
        kind=kind,
        entity_id=entity_id,
        target=target,
        vendor=vendor,
        entity_name=entity_name,
        log_activity_func=log_activity_func,
    )


async def _link_vendor_target_prepared_no_commit(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    kind: VendorLinkKind,
    entity_id: int,
    target: VendorLinkTarget,
    vendor: Vendor,
    entity_name: str,
    log_activity_func: AuditLogActivity = log_activity,
    advance_version: bool = False,
) -> dict[str, str]:
    result = await create_vendor_link(
        db, target.link_model, vendor_id, target.entity_field, entity_id,
        version_owner=vendor if advance_version else None,
    )
    await vendor_link_created(
        db,
        actor=current_user,
        vendor=vendor,
        link_kind=kind,
        target_label=entity_name,
        log_activity_func=log_activity_func,
    )
    return result


async def unlink_vendor_target(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    kind: VendorLinkKind,
    entity_id: int,
    request_reason: str | None = None,
    log_activity_func: AuditLogActivity = log_activity,
) -> JSONResponse | None:
    target, vendor, entity_name = await _prepare_vendor_link_mutation(
        db,
        vendor_id=vendor_id,
        current_user=current_user,
        kind=kind,
        entity_id=entity_id,
    )
    try:
        from app.services._governed_mutations import (
            submit_vendor_relationship_mutation_if_required,
        )

        queued = await submit_vendor_relationship_mutation_if_required(
            db=db,
            vendor=vendor,
            mutation_kind=f"vendor.link.{kind}.remove",
            entity_id=entity_id,
            entity_name=entity_name,
            current_user=current_user,
            request_reason=request_reason,
        )
        if queued is not None:
            return queued
        await _unlink_vendor_target_prepared_no_commit(
            db,
            vendor_id=vendor_id,
            current_user=current_user,
            kind=kind,
            entity_id=entity_id,
            target=target,
            vendor=vendor,
            entity_name=entity_name,
            log_activity_func=log_activity_func,
            advance_version=True,
        )
        await db.commit()
        return None
    except Exception:
        # Keep the relationship mutation and the audit record atomic.
        await db.rollback()
        raise


async def _prepare_archived_vendor_unlink_mutation(
    db: AsyncSession,
    *,
    vendor: Vendor,
    current_user: User,
    kind: VendorLinkKind,
    entity_id: int,
) -> tuple[VendorLinkTarget, Vendor, str]:
    target = vendor_link_target(kind)
    require_capability(current_user, "vendors", "read")
    require_capability(current_user, target.entity_permission, "read")
    if not can_read_vendor(vendor, current_user):
        raise NotFoundError("Vendor not found")
    if not (has_capability(current_user, "vendors", "write") or is_vendor_owner(vendor, current_user)):
        raise AuthorizationError("Permission denied: vendors:write")
    entity_name = await visible_vendor_link_target_label(
        db,
        current_user=current_user,
        target=target,
        entity_id=entity_id,
        require_live=False,
    )
    return target, vendor, entity_name


async def unlink_vendor_target_no_commit(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    audit_actor: User | None = None,
    kind: VendorLinkKind,
    entity_id: int,
    log_activity_func: AuditLogActivity = log_activity,
    allow_archived_vendor: bool = False,
) -> None:
    if allow_archived_vendor:
        archived_candidate = (await db.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one_or_none()
        if archived_candidate is not None and archived_candidate.is_archived:
            target, vendor, entity_name = await _prepare_archived_vendor_unlink_mutation(
                db,
                vendor=archived_candidate,
                current_user=current_user,
                kind=kind,
                entity_id=entity_id,
            )
        else:
            target, vendor, entity_name = await _prepare_vendor_link_mutation(
                db,
                vendor_id=vendor_id,
                current_user=current_user,
                kind=kind,
                entity_id=entity_id,
            )
    else:
        target, vendor, entity_name = await _prepare_vendor_link_mutation(
            db,
            vendor_id=vendor_id,
            current_user=current_user,
            kind=kind,
            entity_id=entity_id,
        )
    await _unlink_vendor_target_prepared_no_commit(
        db,
        vendor_id=vendor_id,
        current_user=audit_actor or current_user,
        kind=kind,
        entity_id=entity_id,
        target=target,
        vendor=vendor,
        entity_name=entity_name,
        log_activity_func=log_activity_func,
    )


async def _unlink_vendor_target_prepared_no_commit(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    kind: VendorLinkKind,
    entity_id: int,
    target: VendorLinkTarget,
    vendor: Vendor,
    entity_name: str,
    log_activity_func: AuditLogActivity = log_activity,
    advance_version: bool = False,
) -> None:
    await delete_vendor_link(
        db, target.link_model, vendor_id, target.entity_field, entity_id,
        version_owner=vendor if advance_version else None,
    )
    await vendor_link_deleted(
        db,
        actor=current_user,
        vendor=vendor,
        link_kind=kind,
        target_label=entity_name,
        log_activity_func=log_activity_func,
    )


async def apply_vendor_target_relationship_no_commit(
    db: AsyncSession,
    *,
    vendor_id: int,
    current_user: User,
    audit_actor: User,
    kind: VendorLinkKind,
    entity_id: int,
    action: Literal["add", "remove"],
) -> None:
    """Replay a versioned Vendor relationship through its existing state owner.

    The raw link/unlink no-commit adapters used by KRI reconciliation remain
    version-neutral. Direct and approved aggregate mutations advance inside
    the same create/delete state method, after its existing flush succeeds.
    """
    target, vendor, entity_name = await _prepare_vendor_link_mutation(
        db,
        vendor_id=vendor_id,
        current_user=current_user,
        kind=kind,
        entity_id=entity_id,
        require_live_target=action == "add",
    )
    apply = _link_vendor_target_prepared_no_commit if action == "add" else _unlink_vendor_target_prepared_no_commit
    await apply(
        db,
        vendor_id=vendor_id,
        current_user=audit_actor,
        kind=kind,
        entity_id=entity_id,
        target=target,
        vendor=vendor,
        entity_name=entity_name,
        advance_version=True,
    )
