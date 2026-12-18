from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import and_, case, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Control, Risk
from app.models.activity_log import ActivityLog
from app.models.control import ControlStatus
from app.models.control_execution import ControlExecution, ExecutionResult


def _zero_period_metrics() -> dict[str, int]:
    return {
        "new_risks": 0,
        "archived_risks": 0,
        "audit_activity": 0,
        "failed_audits": 0,
        "unaudited_controls": 0,
        "activity_volume": 0,
    }


def _execution_exists_in_window(start: datetime, end: datetime):
    return exists(
        select(literal(1)).where(
            ControlExecution.control_id == Control.id,
            ControlExecution.executed_at >= start,
            ControlExecution.executed_at < end,
        )
    )


async def get_quarter_period_metrics(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    dept_ids: Optional[list[int]],
) -> dict:
    if dept_ids is not None and not dept_ids:
        return _zero_period_metrics()

    archived_timestamp = func.coalesce(Risk.archived_at, Risk.updated_at)
    new_risk_cond = and_(Risk.created_at >= start, Risk.created_at < end)
    archived_risk_cond = and_(archived_timestamp >= start, archived_timestamp < end, Risk.archived())
    risk_query = select(
        func.coalesce(func.sum(case((new_risk_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((archived_risk_cond, 1), else_=0)), 0),
    ).where(or_(new_risk_cond, archived_risk_cond))
    if dept_ids is not None:
        risk_query = risk_query.where(Risk.department_id.in_(dept_ids))
    new_risks, archived_risks = (await db.execute(risk_query)).one()

    execution_query = select(
        func.count(ControlExecution.id),
        func.coalesce(
            func.sum(case((ControlExecution.result == ExecutionResult.failed.value, 1), else_=0)),
            0,
        ),
    ).where(
        ControlExecution.executed_at >= start,
        ControlExecution.executed_at < end,
    )
    if dept_ids is not None:
        execution_query = execution_query.join(Control, ControlExecution.control_id == Control.id).where(
            Control.department_id.in_(dept_ids)
        )
    audit_activity, failed_audits = (await db.execute(execution_query)).one()

    unaudited_controls_query = select(func.count(Control.id)).where(
        Control.status == ControlStatus.active.value,
        Control.live(),
        Control.created_at < end,
        ~_execution_exists_in_window(start, end),
    )
    if dept_ids is not None:
        unaudited_controls_query = unaudited_controls_query.where(Control.department_id.in_(dept_ids))
    unaudited_controls = await db.scalar(unaudited_controls_query)

    activity_volume_query = select(func.count(ActivityLog.id)).where(
        ActivityLog.created_at >= start,
        ActivityLog.created_at < end,
    )
    if dept_ids is not None:
        activity_volume_query = activity_volume_query.where(ActivityLog.department_id.in_(dept_ids))
    activity_volume = await db.scalar(activity_volume_query)

    return {
        "new_risks": int(new_risks or 0),
        "archived_risks": int(archived_risks or 0),
        "audit_activity": int(audit_activity or 0),
        "failed_audits": int(failed_audits or 0),
        "unaudited_controls": int(unaudited_controls or 0),
        "activity_volume": int(activity_volume or 0),
    }


async def get_quarterly_comparison_period_metrics(
    db: AsyncSession,
    *,
    current_start: datetime,
    current_end: datetime,
    compare_start: datetime,
    compare_end: datetime,
    dept_ids: Optional[list[int]],
) -> tuple[dict, dict]:
    """Compute flow metrics for both comparison windows in 4 SQL queries total."""
    if dept_ids is not None and not dept_ids:
        return _zero_period_metrics(), _zero_period_metrics()

    archived_timestamp = func.coalesce(Risk.archived_at, Risk.updated_at)
    curr_new_cond = and_(Risk.created_at >= current_start, Risk.created_at < current_end)
    curr_archived_cond = and_(archived_timestamp >= current_start, archived_timestamp < current_end, Risk.archived())
    comp_new_cond = and_(Risk.created_at >= compare_start, Risk.created_at < compare_end)
    comp_archived_cond = and_(archived_timestamp >= compare_start, archived_timestamp < compare_end, Risk.archived())
    risk_query = select(
        func.coalesce(func.sum(case((curr_new_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((curr_archived_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((comp_new_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((comp_archived_cond, 1), else_=0)), 0),
    ).where(or_(curr_new_cond, curr_archived_cond, comp_new_cond, comp_archived_cond))
    if dept_ids is not None:
        risk_query = risk_query.where(Risk.department_id.in_(dept_ids))
    curr_new, curr_archived, comp_new, comp_archived = (await db.execute(risk_query)).one()

    curr_exec_cond = and_(ControlExecution.executed_at >= current_start, ControlExecution.executed_at < current_end)
    comp_exec_cond = and_(ControlExecution.executed_at >= compare_start, ControlExecution.executed_at < compare_end)
    failed_cond = ControlExecution.result == ExecutionResult.failed.value
    execution_query = select(
        func.coalesce(func.sum(case((curr_exec_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(curr_exec_cond, failed_cond), 1), else_=0)), 0),
        func.coalesce(func.sum(case((comp_exec_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(comp_exec_cond, failed_cond), 1), else_=0)), 0),
    ).where(or_(curr_exec_cond, comp_exec_cond))
    if dept_ids is not None:
        execution_query = execution_query.join(Control, ControlExecution.control_id == Control.id).where(
            Control.department_id.in_(dept_ids)
        )
    curr_audit, curr_failed, comp_audit, comp_failed = (await db.execute(execution_query)).one()

    curr_unaudited_cond = and_(
        Control.created_at < current_end,
        ~_execution_exists_in_window(current_start, current_end),
    )
    comp_unaudited_cond = and_(
        Control.created_at < compare_end,
        ~_execution_exists_in_window(compare_start, compare_end),
    )
    unaudited_query = select(
        func.coalesce(func.sum(case((curr_unaudited_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((comp_unaudited_cond, 1), else_=0)), 0),
    ).where(
        Control.status == ControlStatus.active.value,
        Control.live(),
        Control.created_at < max(current_end, compare_end),
    )
    if dept_ids is not None:
        unaudited_query = unaudited_query.where(Control.department_id.in_(dept_ids))
    curr_unaudited, comp_unaudited = (await db.execute(unaudited_query)).one()

    curr_activity_cond = and_(ActivityLog.created_at >= current_start, ActivityLog.created_at < current_end)
    comp_activity_cond = and_(ActivityLog.created_at >= compare_start, ActivityLog.created_at < compare_end)
    activity_query = select(
        func.coalesce(func.sum(case((curr_activity_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((comp_activity_cond, 1), else_=0)), 0),
    ).where(or_(curr_activity_cond, comp_activity_cond))
    if dept_ids is not None:
        activity_query = activity_query.where(ActivityLog.department_id.in_(dept_ids))
    curr_activity, comp_activity = (await db.execute(activity_query)).one()

    return (
        {
            "new_risks": int(curr_new or 0),
            "archived_risks": int(curr_archived or 0),
            "audit_activity": int(curr_audit or 0),
            "failed_audits": int(curr_failed or 0),
            "unaudited_controls": int(curr_unaudited or 0),
            "activity_volume": int(curr_activity or 0),
        },
        {
            "new_risks": int(comp_new or 0),
            "archived_risks": int(comp_archived or 0),
            "audit_activity": int(comp_audit or 0),
            "failed_audits": int(comp_failed or 0),
            "unaudited_controls": int(comp_unaudited or 0),
            "activity_volume": int(comp_activity or 0),
        },
    )
