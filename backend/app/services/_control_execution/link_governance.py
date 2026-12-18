from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.datetime_utils import utc_now
from app.core.permissions import can_read_control_id, can_read_risk_id
from app.core.security import check_permission
from app.models import Control, ControlRiskLink, User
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
from app.services._monitoring_status import preload_control_execution_summaries


async def _ctx(db: AsyncSession) -> MonitoringResponseContext:
    now = utc_now()
    return await load_monitoring_response_context(db, now=now, today=now.date())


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
                    selectinload(ControlRiskLink.control),
                )
                .where(ControlRiskLink.control_id == control_id)
            )
        )
        .scalars()
        .all()
    )
    visible_links = await redact_links_for_visible_risks(db, current_user=current_user, links=links)
    await preload_control_execution_summaries(db, (link.control for link in visible_links))
    context = await _ctx(db)
    return [ControlRiskLinkOutcome(link=link, monitoring_context=context) for link in visible_links]


def _assert_control_and_risk_live_for_link(*, control: Control, risk) -> None:
    if control.is_archived:
        raise HTTPException(status_code=409, detail="Cannot mutate links for archived control")
    if risk.is_archived:
        raise HTTPException(status_code=409, detail="Cannot mutate links for archived risk")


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

    if not await can_read_risk_id(db, current_user, risk_id):
        raise HTTPException(status_code=404, detail="Risk not found")
    risk = await load_risk_for_link(risk_id, db)
    await assert_risk_writable_for_link(db, current_user=current_user, risk=risk, allow_direct_owner=True)
    _assert_control_and_risk_live_for_link(control=control, risk=risk)

    link = await create_control_risk_link_outcome(
        db,
        control_id=control_id,
        risk_id=risk_id,
        effectiveness=effectiveness,
        notes=notes,
        response_owner="control",
        actor=current_user,
        control=control,
        risk=risk,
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

    if not await can_read_risk_id(db, current_user, risk_id):
        raise HTTPException(status_code=404, detail="Risk not found")
    risk = await load_risk_for_link(risk_id, db)
    await assert_risk_writable_for_link(db, current_user=current_user, risk=risk, allow_direct_owner=True)
    _assert_control_and_risk_live_for_link(control=control, risk=risk)

    link = await load_link(db, control_id=control_id, risk_id=risk_id)
    await delete_control_risk_link_plan(db, link, actor=current_user, control=control, risk=risk)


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
                    selectinload(ControlRiskLink.control),
                    selectinload(ControlRiskLink.risk),
                )
                .where(ControlRiskLink.risk_id == risk_id)
            )
        )
        .scalars()
        .all()
    )
    visible_links = await visible_risk_control_links(db, current_user=current_user, links=links)
    await preload_control_execution_summaries(db, (link.control for link in visible_links))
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

    if not await can_read_control_id(db, current_user, control_id):
        raise HTTPException(status_code=404, detail="Control not found")
    control = await load_control_for_link(control_id, db)
    await assert_control_writable_for_link(db, current_user=current_user, control=control)
    _assert_control_and_risk_live_for_link(control=control, risk=risk)

    link = await create_control_risk_link_outcome(
        db,
        control_id=control_id,
        risk_id=risk_id,
        effectiveness=effectiveness,
        notes=notes,
        response_owner="risk",
        actor=current_user,
        control=control,
        risk=risk,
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

    if not await can_read_control_id(db, current_user, control_id):
        raise HTTPException(status_code=404, detail="Control not found")
    control = await load_control_for_link(control_id, db)
    await assert_control_writable_for_link(db, current_user=current_user, control=control)
    _assert_control_and_risk_live_for_link(control=control, risk=risk)

    link = await load_link(db, control_id=control_id, risk_id=risk_id)
    await delete_control_risk_link_plan(db, link, actor=current_user, control=control, risk=risk)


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
