from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.activity_logger import log_activity
from app.core.audit.control import control_display_name
from app.core.audit.risk import risk_display_name
from app.models import Control, ControlRiskLink, Risk, User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.services._monitoring_status import preload_control_execution_summaries
from app.services.transaction_boundary import commit_service_boundary, rollback_service_boundary_after_failure


async def load_link(
    db: AsyncSession,
    *,
    control_id: int,
    risk_id: int,
) -> ControlRiskLink:
    link = (
        await db.execute(
            select(ControlRiskLink)
            .where(ControlRiskLink.control_id == control_id)
            .where(ControlRiskLink.risk_id == risk_id)
        )
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(status_code=404, detail="Link not found")
    return link


async def reload_link_for_control_response(db: AsyncSession, link_id: int) -> ControlRiskLink:
    link = (
        await db.execute(
            select(ControlRiskLink)
            .options(
                selectinload(ControlRiskLink.risk),
                selectinload(ControlRiskLink.control),
            )
            .where(ControlRiskLink.id == link_id)
        )
    ).scalar_one()
    await preload_control_execution_summaries(db, [link.control])
    return link


async def reload_link_for_risk_response(db: AsyncSession, link_id: int) -> ControlRiskLink:
    link = (
        await db.execute(
            select(ControlRiskLink)
            .options(
                selectinload(ControlRiskLink.control),
                selectinload(ControlRiskLink.risk),
            )
            .where(ControlRiskLink.id == link_id)
        )
    ).scalar_one()
    await preload_control_execution_summaries(db, [link.control])
    return link


async def assert_link_does_not_exist(db: AsyncSession, *, control_id: int, risk_id: int) -> None:
    existing = await db.execute(
        select(ControlRiskLink)
        .where(ControlRiskLink.control_id == control_id)
        .where(ControlRiskLink.risk_id == risk_id)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Link already exists")


async def create_control_risk_link_outcome(
    db: AsyncSession,
    *,
    control_id: int,
    risk_id: int,
    effectiveness: str,
    notes: str | None,
    response_owner: Literal["control", "risk"],
    actor: User | None = None,
    control: Control | None = None,
    risk: Risk | None = None,
) -> ControlRiskLink:
    await assert_link_does_not_exist(db, control_id=control_id, risk_id=risk_id)
    link = ControlRiskLink(control_id=control_id, risk_id=risk_id, effectiveness=effectiveness, notes=notes)
    try:
        db.add(link)
        await db.flush()
        control_label = control_display_name(control) if control is not None else f"Control #{control_id}"
        risk_label = risk_display_name(risk) if risk is not None else f"Risk #{risk_id}"
        department_id = (
            (risk.department_id if risk is not None else None)
            or (control.department_id if control is not None else None)
        )
        await log_activity(
            db,
            entity_type=ActivityEntityType.CONTROL_RISK_LINK,
            entity_id=link.id,
            entity_name=f"{control_label} <-> {risk_label}",
            action=ActivityAction.LINK,
            actor=actor,
            department_id=department_id,
            changes={
                "control_id": {"old": None, "new": control_id},
                "risk_id": {"old": None, "new": risk_id},
                "effectiveness": {"old": None, "new": effectiveness},
            },
            description=f"Linked control {control_label} to risk {risk_label}",
        )
        await commit_service_boundary(db, boundary="control_execution.link_create")
    except Exception:
        await rollback_service_boundary_after_failure(db, boundary="control_execution.link_create")
        raise
    await db.refresh(link)
    if response_owner == "control":
        return await reload_link_for_control_response(db, link.id)
    return await reload_link_for_risk_response(db, link.id)


async def delete_control_risk_link_plan(
    db: AsyncSession,
    link: ControlRiskLink,
    *,
    actor: User | None = None,
    control: Control | None = None,
    risk: Risk | None = None,
) -> None:
    link_id = link.id
    control_id = link.control_id
    risk_id = link.risk_id
    effectiveness = link.effectiveness
    try:
        await db.delete(link)
        control_label = control_display_name(control) if control is not None else f"Control #{control_id}"
        risk_label = risk_display_name(risk) if risk is not None else f"Risk #{risk_id}"
        department_id = (
            (risk.department_id if risk is not None else None)
            or (control.department_id if control is not None else None)
        )
        await log_activity(
            db,
            entity_type=ActivityEntityType.CONTROL_RISK_LINK,
            entity_id=link_id,
            entity_name=f"{control_label} <-> {risk_label}",
            action=ActivityAction.UNLINK,
            actor=actor,
            department_id=department_id,
            changes={
                "control_id": {"old": control_id, "new": None},
                "risk_id": {"old": risk_id, "new": None},
                "effectiveness": {"old": effectiveness, "new": None},
            },
            description=f"Unlinked control {control_label} from risk {risk_label}",
        )
        await commit_service_boundary(db, boundary="control_execution.link_delete")
    except Exception:
        await rollback_service_boundary_after_failure(db, boundary="control_execution.link_delete")
        raise
