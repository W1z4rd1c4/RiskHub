from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.activity_logger import log_activity
from app.core.audit.labels import safe_entity_label
from app.core.datetime_utils import utc_now
from app.core.permissions import can_read_control_id, can_read_risk_id
from app.core.security import check_permission
from app.models import Control, ControlRiskLink, Risk, User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.services._control_execution.access import (
    ControlRiskAccessDecision,
    assert_control_readable_for_link,
    assert_control_writable_for_link,
    assert_risk_writable_for_link,
    load_control_for_link,
    load_risk_for_link,
)
from app.services._control_execution.link_policy import (
    create_control_risk_link_outcome,
    delete_control_risk_link_plan,
    load_link,
)
from app.services._control_execution.projection import (
    ControlExecutionListOutcome,
    ControlExecutionProjection,
    ControlRiskLinkOutcome,
    create_control_execution_projection,
    list_control_execution_projections,
    read_control_execution_projection,
    redact_links_for_visible_risks,
    visible_risk_control_links,
)
from app.services._monitoring_response import MonitoringResponseContext, load_monitoring_response_context


async def _ctx(db: AsyncSession) -> MonitoringResponseContext:
    now = utc_now()
    return await load_monitoring_response_context(db, now=now, today=now.date())


async def _audit_control_risk_link(
    db: AsyncSession,
    *,
    link: ControlRiskLink,
    control: Control,
    risk: Risk,
    actor: User,
    action: ActivityAction,
    department_id: int | None,
) -> None:
    verb = "Linked" if action == ActivityAction.CREATE else "Unlinked"
    changes = (
        {
            "control_id": {"old": None, "new": control.id},
            "risk_id": {"old": None, "new": risk.id},
        }
        if action == ActivityAction.CREATE
        else {
            "control_id": {"old": control.id, "new": None},
            "risk_id": {"old": risk.id, "new": None},
        }
    )
    await log_activity(
        db,
        entity_type=ActivityEntityType.CONTROL_RISK_LINK,
        entity_id=link.id,
        entity_name=f"{control.name} <-> {risk.risk_id_code}: {risk.name}",
        safe_entity_label=safe_entity_label("CTRL-RISK-LINK", link.id),
        action=action,
        actor=actor,
        department_id=department_id,
        changes=changes,
        description=f"{verb} control {control.name} and risk {risk.risk_id_code}",
    )


async def list_control_risk_links(
    db: AsyncSession,
    *,
    control_id: int,
    current_user: User,
) -> list[ControlRiskLinkOutcome]:
    control = await load_control_for_link(control_id, db)
    await assert_control_readable_for_link(db, current_user=current_user, control=control)

    links = list(
        (
            await db.execute(
                select(ControlRiskLink)
                .options(
                    selectinload(ControlRiskLink.risk),
                    selectinload(ControlRiskLink.control).selectinload(Control.executions),
                )
                .where(ControlRiskLink.control_id == control_id)
            )
        )
        .scalars()
        .all()
    )
    visible_links = await redact_links_for_visible_risks(db, current_user=current_user, links=links)
    context = await _ctx(db)
    return [ControlRiskLinkOutcome(link=link, monitoring_context=context) for link in visible_links]


async def create_control_risk_link(
    db: AsyncSession,
    *,
    control_id: int,
    risk_id: int,
    effectiveness: str,
    notes: str | None,
    current_user: User,
) -> ControlRiskLinkOutcome:
    control = await load_control_for_link(control_id, db)
    await assert_control_writable_for_link(db, current_user=current_user, control=control)
    if control.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot link archived control")

    if not await can_read_risk_id(db, current_user, risk_id):
        raise HTTPException(status_code=404, detail="Risk not found")
    risk = await load_risk_for_link(risk_id, db)
    await assert_risk_writable_for_link(db, current_user=current_user, risk=risk, allow_direct_owner=True)
    if risk.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot link archived risk")

    async def _log_created(created_link: ControlRiskLink) -> None:
        await _audit_control_risk_link(
            db,
            link=created_link,
            control=control,
            risk=risk,
            actor=current_user,
            action=ActivityAction.CREATE,
            department_id=control.department_id if control.department_id is not None else risk.department_id,
        )

    link = await create_control_risk_link_outcome(
        db,
        control_id=control_id,
        risk_id=risk_id,
        effectiveness=effectiveness,
        notes=notes,
        response_owner="control",
        before_commit=_log_created,
    )
    return ControlRiskLinkOutcome(
        link=link,
        monitoring_context=await _ctx(db),
    )


async def delete_control_risk_link(
    db: AsyncSession,
    *,
    control_id: int,
    risk_id: int,
    current_user: User,
) -> None:
    control = await load_control_for_link(control_id, db)
    await assert_control_writable_for_link(db, current_user=current_user, control=control)
    if control.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot unlink archived control")

    if not await can_read_risk_id(db, current_user, risk_id):
        raise HTTPException(status_code=404, detail="Risk not found")
    risk = await load_risk_for_link(risk_id, db)
    await assert_risk_writable_for_link(db, current_user=current_user, risk=risk, allow_direct_owner=True)
    if risk.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot unlink archived risk")

    link = await load_link(db, control_id=control_id, risk_id=risk_id)

    async def _log_deleted(deleted_link: ControlRiskLink) -> None:
        await _audit_control_risk_link(
            db,
            link=deleted_link,
            control=control,
            risk=risk,
            actor=current_user,
            action=ActivityAction.DELETE,
            department_id=control.department_id if control.department_id is not None else risk.department_id,
        )

    await delete_control_risk_link_plan(db, link, before_commit=_log_deleted)


async def list_risk_control_links(
    db: AsyncSession,
    *,
    risk_id: int,
    current_user: User,
) -> list[ControlRiskLinkOutcome]:
    if not check_permission(current_user, "controls", "read"):
        raise HTTPException(status_code=403, detail="Permission denied: controls:read")
    if not await can_read_risk_id(db, current_user, risk_id):
        raise HTTPException(status_code=404, detail="Risk not found")

    links = list(
        (
            await db.execute(
                select(ControlRiskLink)
                .options(
                    selectinload(ControlRiskLink.control).selectinload(Control.executions),
                    selectinload(ControlRiskLink.risk),
                )
                .where(ControlRiskLink.risk_id == risk_id)
            )
        )
        .scalars()
        .all()
    )
    visible_links = await visible_risk_control_links(db, current_user=current_user, links=links)
    context = await _ctx(db)
    return [ControlRiskLinkOutcome(link=link, monitoring_context=context) for link in visible_links]


async def create_risk_control_link(
    db: AsyncSession,
    *,
    risk_id: int,
    control_id: int,
    effectiveness: str,
    notes: str | None,
    current_user: User,
) -> ControlRiskLinkOutcome:
    risk = await load_risk_for_link(risk_id, db)
    await assert_risk_writable_for_link(db, current_user=current_user, risk=risk, allow_direct_owner=False)
    if risk.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot link archived risk")

    if not await can_read_control_id(db, current_user, control_id):
        raise HTTPException(status_code=404, detail="Control not found")
    control = await load_control_for_link(control_id, db)
    await assert_control_writable_for_link(db, current_user=current_user, control=control)
    if control.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot link archived control")

    async def _log_created(created_link: ControlRiskLink) -> None:
        await _audit_control_risk_link(
            db,
            link=created_link,
            control=control,
            risk=risk,
            actor=current_user,
            action=ActivityAction.CREATE,
            department_id=risk.department_id if risk.department_id is not None else control.department_id,
        )

    link = await create_control_risk_link_outcome(
        db,
        control_id=control_id,
        risk_id=risk_id,
        effectiveness=effectiveness,
        notes=notes,
        response_owner="risk",
        before_commit=_log_created,
    )
    return ControlRiskLinkOutcome(
        link=link,
        monitoring_context=await _ctx(db),
    )


async def delete_risk_control_link(
    db: AsyncSession,
    *,
    risk_id: int,
    control_id: int,
    current_user: User,
) -> None:
    risk = await load_risk_for_link(risk_id, db)
    await assert_risk_writable_for_link(db, current_user=current_user, risk=risk, allow_direct_owner=False)
    if risk.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot unlink archived risk")

    if not await can_read_control_id(db, current_user, control_id):
        raise HTTPException(status_code=404, detail="Control not found")
    control = await load_control_for_link(control_id, db)
    await assert_control_writable_for_link(db, current_user=current_user, control=control)
    if control.is_archived:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot unlink archived control")

    link = await load_link(db, control_id=control_id, risk_id=risk_id)

    async def _log_deleted(deleted_link: ControlRiskLink) -> None:
        await _audit_control_risk_link(
            db,
            link=deleted_link,
            control=control,
            risk=risk,
            actor=current_user,
            action=ActivityAction.DELETE,
            department_id=risk.department_id if risk.department_id is not None else control.department_id,
        )

    await delete_control_risk_link_plan(db, link, before_commit=_log_deleted)


__all__ = [
    "ControlExecutionListOutcome",
    "ControlExecutionProjection",
    "ControlRiskAccessDecision",
    "ControlRiskLinkOutcome",
    "create_control_execution_projection",
    "create_control_risk_link",
    "create_risk_control_link",
    "delete_control_risk_link",
    "delete_risk_control_link",
    "list_control_execution_projections",
    "list_control_risk_links",
    "list_risk_control_links",
    "read_control_execution_projection",
]
