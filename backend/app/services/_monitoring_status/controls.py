from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import event, func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import NO_VALUE

from app.core.datetime_utils import coerce_utc, utc_now
from app.models.control import Control
from app.models.control_execution import ControlExecution, ExecutionResult

from .types import (
    ControlMonitoringConfig,
    ControlMonitoringFacts,
    ControlMonitoringReason,
    ControlMonitoringSnapshot,
    ControlMonitoringStatus,
)

_PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR = "_precomputed_control_monitoring_facts"


def clear_precomputed_control_monitoring_facts(control: Control | None) -> None:
    """Remove transient precomputed execution summaries attached to a Control ORM instance."""
    if control is not None and hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR):
        delattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)


@event.listens_for(Control, "expire")
def _clear_precomputed_facts_on_control_expire(target: Control, _attrs: object) -> None:
    clear_precomputed_control_monitoring_facts(target)


@event.listens_for(Control, "refresh")
def _clear_precomputed_facts_on_control_refresh(target: Control, _context: object, _attrs: object) -> None:
    clear_precomputed_control_monitoring_facts(target)


def _fallback_utc_datetime() -> datetime:
    return datetime.min.replace(tzinfo=UTC)


def _latest_execution(executions: Iterable[ControlExecution]) -> ControlExecution | None:
    latest: ControlExecution | None = None
    latest_at = _fallback_utc_datetime()
    for execution in executions:
        executed_at = coerce_utc(execution.executed_at) or _fallback_utc_datetime()
        if latest is None or executed_at > latest_at:
            latest = execution
            latest_at = executed_at
    return latest


async def load_control_execution_summaries(
    db: AsyncSession,
    control_ids: Iterable[int],
) -> dict[int, ControlMonitoringFacts]:
    """Load latest execution result, timestamp, and count per control in one SQL query.

    Uses window functions partitioned by ``control_id`` ordered by
    ``(executed_at DESC, id DESC)`` so ``ix_control_executions_control_executed_id``
    serves the query without materializing historical ``ControlExecution`` rows.
    """
    unique_ids = sorted({int(control_id) for control_id in control_ids if control_id is not None})
    if not unique_ids:
        return {}

    ranked = (
        select(
            ControlExecution.control_id.label("control_id"),
            ControlExecution.result.label("result"),
            ControlExecution.executed_at.label("executed_at"),
            func.row_number()
            .over(
                partition_by=ControlExecution.control_id,
                order_by=(
                    ControlExecution.executed_at.desc(),
                    ControlExecution.id.desc(),
                ),
            )
            .label("row_num"),
            func.count(ControlExecution.id)
            .over(partition_by=ControlExecution.control_id)
            .label("execution_count"),
        )
        .where(ControlExecution.control_id.in_(unique_ids))
        .subquery()
    )
    rows = (
        await db.execute(
            select(
                ranked.c.control_id,
                ranked.c.result,
                ranked.c.executed_at,
                ranked.c.execution_count,
            ).where(ranked.c.row_num == 1)
        )
    ).all()

    summaries: dict[int, ControlMonitoringFacts] = {
        control_id: ControlMonitoringFacts(
            created_at=None,
            latest_execution_result=None,
            latest_executed_at=None,
            execution_log_count=0,
        )
        for control_id in unique_ids
    }
    for control_id, result_value, executed_at, execution_count in rows:
        summaries[int(control_id)] = ControlMonitoringFacts(
            created_at=None,
            latest_execution_result=result_value,
            latest_executed_at=coerce_utc(executed_at),
            execution_log_count=int(execution_count or 0),
        )
    return summaries


async def preload_control_execution_summaries(
    db: AsyncSession,
    controls: Iterable[Control | None],
) -> dict[int, ControlMonitoringFacts]:
    """Batch-load SQL execution summaries and attach them to ``Control`` instances."""
    control_list = [control for control in controls if control is not None]
    if not control_list:
        return {}

    summaries = await load_control_execution_summaries(
        db,
        (control.id for control in control_list if control.id is not None),
    )
    empty_summary = ControlMonitoringFacts(
        created_at=None,
        latest_execution_result=None,
        latest_executed_at=None,
        execution_log_count=0,
    )
    for control in control_list:
        summary = summaries.get(control.id, empty_summary)
        setattr(
            control,
            _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR,
            ControlMonitoringFacts(
                created_at=coerce_utc(control.created_at),
                latest_execution_result=summary.latest_execution_result,
                latest_executed_at=summary.latest_executed_at,
                execution_log_count=summary.execution_log_count,
            ),
        )
    return summaries


def build_control_monitoring_facts(
    control: Control,
    *,
    precomputed_facts: ControlMonitoringFacts | None = None,
) -> ControlMonitoringFacts:
    summary = precomputed_facts
    if summary is None:
        attached = getattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR, None)
        if isinstance(attached, ControlMonitoringFacts):
            summary = attached
    if summary is not None:
        return ControlMonitoringFacts(
            created_at=summary.created_at if summary.created_at is not None else coerce_utc(control.created_at),
            latest_execution_result=summary.latest_execution_result,
            latest_executed_at=coerce_utc(summary.latest_executed_at),
            execution_log_count=summary.execution_log_count,
        )

    executions_attr = sa_inspect(control).attrs.executions.loaded_value
    executions = [] if executions_attr is NO_VALUE else list(executions_attr or [])
    latest_execution = _latest_execution(executions)
    return ControlMonitoringFacts(
        created_at=coerce_utc(control.created_at),
        latest_execution_result=latest_execution.result if latest_execution else None,
        latest_executed_at=coerce_utc(latest_execution.executed_at) if latest_execution else None,
        execution_log_count=len(executions),
    )


def _elapsed_days(*, start: datetime | None, end: datetime) -> int | None:
    start_utc = coerce_utc(start)
    if start_utc is None:
        return None
    return max((end.date() - start_utc.date()).days, 0)


def derive_control_monitoring_snapshot(
    facts: ControlMonitoringFacts,
    config: ControlMonitoringConfig,
    *,
    now: datetime | None = None,
) -> ControlMonitoringSnapshot:
    current_time = coerce_utc(now) or utc_now()
    execution_log_count = max(int(facts.execution_log_count), 0)
    latest_executed_at = coerce_utc(facts.latest_executed_at)
    latest_execution_result = facts.latest_execution_result
    has_execution_history = (
        execution_log_count > 0 or latest_executed_at is not None or latest_execution_result is not None
    )
    days_since_last_execution = _elapsed_days(start=latest_executed_at, end=current_time)

    if not has_execution_history:
        control_age_days = _elapsed_days(start=facts.created_at, end=current_time) or 0
        if control_age_days > config.execution_stale_days:
            return ControlMonitoringSnapshot(
                monitoring_status=ControlMonitoringStatus.needs_review,
                monitoring_status_reason=ControlMonitoringReason.no_execution_logs_stale,
                latest_execution_result=None,
                latest_executed_at=None,
                days_since_last_execution=None,
                execution_log_count=0,
            )
        return ControlMonitoringSnapshot(
            monitoring_status=ControlMonitoringStatus.new,
            monitoring_status_reason=ControlMonitoringReason.no_execution_logs_recent,
            latest_execution_result=None,
            latest_executed_at=None,
            days_since_last_execution=None,
            execution_log_count=0,
        )

    if days_since_last_execution is not None and days_since_last_execution > config.execution_stale_days:
        return ControlMonitoringSnapshot(
            monitoring_status=ControlMonitoringStatus.needs_review,
            monitoring_status_reason=ControlMonitoringReason.latest_execution_stale,
            latest_execution_result=latest_execution_result,
            latest_executed_at=latest_executed_at,
            days_since_last_execution=days_since_last_execution,
            execution_log_count=max(execution_log_count, 1),
        )

    if latest_execution_result == ExecutionResult.passed.value:
        return ControlMonitoringSnapshot(
            monitoring_status=ControlMonitoringStatus.passed,
            monitoring_status_reason=ControlMonitoringReason.latest_execution_passed,
            latest_execution_result=latest_execution_result,
            latest_executed_at=latest_executed_at,
            days_since_last_execution=days_since_last_execution,
            execution_log_count=max(execution_log_count, 1),
        )

    return ControlMonitoringSnapshot(
        monitoring_status=ControlMonitoringStatus.failed,
        monitoring_status_reason=ControlMonitoringReason.latest_execution_non_passed,
        latest_execution_result=latest_execution_result,
        latest_executed_at=latest_executed_at,
        days_since_last_execution=days_since_last_execution,
        execution_log_count=max(execution_log_count, 1),
    )
