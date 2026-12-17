"""BE-N7: dispatch_pending_outbox_events records a SchedulerJobRun row."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.datetime_utils import utc_now
from app.models import OutboxEvent
from app.models.scheduler_job_run import SchedulerJobRun
from app.services.outbox.dispatcher import dispatch_pending_outbox_events

pytestmark = pytest.mark.contract


def _sessionmaker(async_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_dispatch_records_running_then_succeeded(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One queued event creates one succeeded SchedulerJobRun with events_processed=1."""

    event = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=1,
        idempotency_key="approval.request_created:scheduler-run",
        payload={"approval_id": 1},
        status="pending",
        available_at=utc_now(),
    )
    db_session.add(event)
    await db_session.commit()

    async def no_op_handler(_db: AsyncSession, _payload) -> None:
        return None

    import app.services.outbox.dispatcher as dispatcher_module

    monkeypatch.setitem(dispatcher_module.OUTBOX_EVENT_HANDLERS, event.event_type, no_op_handler)

    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="test")
    assert processed == 1

    async with _sessionmaker(async_engine)() as db:
        rows = await db.execute(
            select(SchedulerJobRun)
            .where(SchedulerJobRun.job_name == "outbox_dispatch")
            .order_by(SchedulerJobRun.started_at.desc())
        )
        run = rows.scalars().first()

    assert run is not None
    assert run.status == "succeeded"
    assert run.started_at is not None
    assert run.finished_at is not None
    assert run.duration_ms is not None
    assert (run.result_json or {}).get("events_processed") == 1


@pytest.mark.asyncio
async def test_idle_dispatch_does_not_insert_scheduler_job_run(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
) -> None:
    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="test-idle")
    assert processed == 0

    async with _sessionmaker(async_engine)() as db:
        rows = (
            (
                await db.execute(
                    select(SchedulerJobRun).where(SchedulerJobRun.job_name == "outbox_dispatch")
                )
            )
            .scalars()
            .all()
        )
    assert rows == []


@pytest.mark.asyncio
async def test_failed_claim_dispatch_records_failed_scheduler_job_run(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.outbox.store import OutboxService

    async def boom_claim_batch(*args, **kwargs):
        raise RuntimeError("claim query timeout")

    monkeypatch.setattr(OutboxService, "claim_batch", boom_claim_batch)

    with pytest.raises(RuntimeError, match="claim query timeout"):
        await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="test-fail")

    async with _sessionmaker(async_engine)() as db:
        runs = (
            (
                await db.execute(
                    select(SchedulerJobRun).where(SchedulerJobRun.job_name == "outbox_dispatch")
                )
            )
            .scalars()
            .all()
        )
    assert len(runs) == 1
    assert runs[0].status == "failed"
    assert runs[0].finished_at is not None
    assert runs[0].error_message == "claim query timeout"


@pytest.mark.asyncio
async def test_prune_outbox_and_scheduler_runs_respects_retention_and_preserves_runtime(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
) -> None:
    from datetime import timedelta

    from app.core.scheduler_registry import SCHEDULER_RUNTIME_JOB_NAME
    from app.services.outbox.dispatcher import prune_outbox_and_scheduler_runs

    now = utc_now()
    old = now - timedelta(days=45)
    recent = now - timedelta(days=5)

    db_session.add_all(
        [
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=1,
                idempotency_key="prune:old-succeeded-1",
                payload={"approval_id": 1},
                status="succeeded",
                created_at=old,
                processed_at=old,
                available_at=old,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=2,
                idempotency_key="prune:old-succeeded-2",
                payload={"approval_id": 2},
                status="succeeded",
                created_at=old,
                processed_at=old,
                available_at=old,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=3,
                idempotency_key="prune:old-succeeded-3",
                payload={"approval_id": 3},
                status="succeeded",
                created_at=old,
                processed_at=old,
                available_at=old,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=4,
                idempotency_key="prune:recent-succeeded",
                payload={"approval_id": 4},
                status="succeeded",
                created_at=recent,
                processed_at=recent,
                available_at=recent,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=5,
                idempotency_key="prune:old-dead-letter",
                payload={"approval_id": 5},
                status="dead_letter",
                created_at=old,
                processed_at=old,
                available_at=old,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=6,
                idempotency_key="prune:old-pending",
                payload={"approval_id": 6},
                status="pending",
                created_at=old,
                available_at=old,
            ),
            SchedulerJobRun(
                job_name=SCHEDULER_RUNTIME_JOB_NAME,
                run_id="runtime-old",
                status="stopped",
                trigger_type="startup",
                instance_id="inst-1",
                started_at=old,
                finished_at=old,
            ),
            SchedulerJobRun(
                job_name="outbox_dispatch",
                run_id="dispatch-old-succeeded-1",
                status="succeeded",
                trigger_type="dispatch",
                instance_id="inst-1",
                started_at=old,
                finished_at=old,
            ),
            SchedulerJobRun(
                job_name="outbox_dispatch",
                run_id="dispatch-old-failed-2",
                status="failed",
                trigger_type="dispatch",
                instance_id="inst-1",
                started_at=old,
                finished_at=old,
            ),
            SchedulerJobRun(
                job_name="orphan_scan",
                run_id="orphan-old-running",
                status="running",
                trigger_type="scheduled",
                instance_id="inst-1",
                started_at=old,
            ),
            SchedulerJobRun(
                job_name="outbox_dispatch",
                run_id="dispatch-recent-succeeded",
                status="succeeded",
                trigger_type="dispatch",
                instance_id="inst-1",
                started_at=recent,
                finished_at=recent,
            ),
        ]
    )
    await db_session.commit()

    summary = await prune_outbox_and_scheduler_runs(
        _sessionmaker(async_engine),
        retention_days=30,
        batch_size=2,
    )
    assert summary == {
        "retention_days": 30,
        "outbox_events_deleted": 3,
        "scheduler_job_runs_deleted": 2,
    }

    async with _sessionmaker(async_engine)() as db:
        remaining_events = {
            row.idempotency_key
            for row in (await db.execute(select(OutboxEvent))).scalars().all()
        }
        remaining_runs = {
            row.run_id
            for row in (await db.execute(select(SchedulerJobRun))).scalars().all()
        }

    assert remaining_events == {
        "prune:recent-succeeded",
        "prune:old-dead-letter",
        "prune:old-pending",
    }
    assert remaining_runs == {
        "runtime-old",
        "orphan-old-running",
        "dispatch-recent-succeeded",
    }
