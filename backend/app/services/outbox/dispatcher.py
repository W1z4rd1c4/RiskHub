"""Dispatch claimed outbox events using isolated transactions."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.datetime_utils import coerce_utc, utc_now
from app.core.logging import get_logger
from app.core.scheduler_registry import SCHEDULER_RUNTIME_JOB_NAME
from app.core.scheduler_runtime import runtime_state
from app.models import OutboxEvent
from app.models.scheduler_job_run import SchedulerJobRun
from app.services.outbox.errors import FatalOutboxError, RetryableOutboxError
from app.services.outbox.payloads import ValidationError, get_outbox_payload_model
from app.services.outbox.registry import OUTBOX_EVENT_HANDLERS
from app.services.outbox.store import OUTBOX_BATCH_SIZE, OutboxService

logger = get_logger("outbox")

OUTBOX_RETENTION_DAYS_ENV = "OUTBOX_RETENTION_DAYS"
DEFAULT_OUTBOX_RETENTION_DAYS = 30
OUTBOX_RETENTION_BATCH_SIZE = 1000


def resolve_outbox_retention_days() -> int:
    raw_value = os.getenv(OUTBOX_RETENTION_DAYS_ENV, "").strip()
    if not raw_value:
        return DEFAULT_OUTBOX_RETENTION_DAYS
    try:
        parsed = int(raw_value)
    except ValueError:
        logger.warning(
            "outbox_retention_days_invalid",
            configured_value=raw_value,
            selected_retention_days=DEFAULT_OUTBOX_RETENTION_DAYS,
        )
        return DEFAULT_OUTBOX_RETENTION_DAYS
    if parsed < 1:
        logger.warning(
            "outbox_retention_days_invalid",
            configured_value=raw_value,
            selected_retention_days=DEFAULT_OUTBOX_RETENTION_DAYS,
        )
        return DEFAULT_OUTBOX_RETENTION_DAYS
    return parsed


async def _record_dispatch_run_start(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    started_at: datetime | None = None,
) -> str:
    async with sessionmaker() as session:
        async with session.begin():
            run = SchedulerJobRun(
                job_name="outbox_dispatch",
                run_id=str(uuid4()),
                status="running",
                trigger_type="dispatch",
                instance_id=runtime_state.process_instance_id,
                started_at=started_at or utc_now(),
            )
            session.add(run)
            await session.flush()
            return run.id


async def _record_dispatch_run_failed(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    started_at: datetime,
    error_message: str,
) -> None:
    finished_at = utc_now()
    coerced_started_at = coerce_utc(started_at) or finished_at
    async with sessionmaker() as session:
        async with session.begin():
            run = SchedulerJobRun(
                job_name="outbox_dispatch",
                run_id=str(uuid4()),
                status="failed",
                trigger_type="dispatch",
                instance_id=runtime_state.process_instance_id,
                started_at=coerced_started_at,
                finished_at=finished_at,
                duration_ms=int((finished_at - coerced_started_at).total_seconds() * 1000),
                error_message=error_message,
            )
            session.add(run)


async def _record_dispatch_run_finish(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    scheduler_run_id: str,
    status: str,
    events_processed: int | None = None,
    error_message: str | None = None,
) -> None:
    async with sessionmaker() as session:
        async with session.begin():
            run = await session.get(SchedulerJobRun, scheduler_run_id)
            if run is None:
                return

            finished_at = utc_now()
            started_at = coerce_utc(run.started_at) or finished_at
            run.status = status
            run.finished_at = finished_at
            run.duration_ms = int((finished_at - started_at).total_seconds() * 1000)
            run.result_json = {"events_processed": events_processed} if events_processed is not None else None
            run.error_message = error_message


async def prune_outbox_and_scheduler_runs(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    retention_days: int | None = None,
    batch_size: int = OUTBOX_RETENTION_BATCH_SIZE,
) -> dict[str, int]:
    """Prune aged succeeded outbox events and completed scheduler job runs in bounded batches.

    Preserves all pending, processing, and dead-letter outbox rows, active running
    scheduler rows, and the ``__scheduler_runtime__`` ownership ledger.
    """
    effective_days = max(int(retention_days), 1) if retention_days is not None else resolve_outbox_retention_days()
    effective_batch = max(int(batch_size), 1)
    cutoff = utc_now() - timedelta(days=effective_days)

    outbox_deleted = 0
    while True:
        async with sessionmaker() as session:
            async with session.begin():
                stale_event_ids = (
                    (
                        await session.execute(
                            select(OutboxEvent.id)
                            .where(
                                OutboxEvent.status == "succeeded",
                                func.coalesce(OutboxEvent.processed_at, OutboxEvent.created_at) < cutoff,
                            )
                            .limit(effective_batch)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not stale_event_ids:
                    break
                delete_result = await session.execute(delete(OutboxEvent).where(OutboxEvent.id.in_(stale_event_ids)))
                outbox_deleted += int(getattr(delete_result, "rowcount", 0) or 0)
                if len(stale_event_ids) < effective_batch:
                    break

    runs_deleted = 0
    while True:
        async with sessionmaker() as session:
            async with session.begin():
                stale_run_ids = (
                    (
                        await session.execute(
                            select(SchedulerJobRun.id)
                            .where(
                                SchedulerJobRun.job_name != SCHEDULER_RUNTIME_JOB_NAME,
                                SchedulerJobRun.status != "running",
                                func.coalesce(SchedulerJobRun.finished_at, SchedulerJobRun.started_at) < cutoff,
                            )
                            .limit(effective_batch)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not stale_run_ids:
                    break
                delete_result = await session.execute(
                    delete(SchedulerJobRun).where(SchedulerJobRun.id.in_(stale_run_ids))
                )
                runs_deleted += int(getattr(delete_result, "rowcount", 0) or 0)
                if len(stale_run_ids) < effective_batch:
                    break

    if outbox_deleted or runs_deleted:
        logger.info(
            "outbox_retention_pruned",
            retention_days=effective_days,
            outbox_events_deleted=outbox_deleted,
            scheduler_job_runs_deleted=runs_deleted,
        )
    return {
        "retention_days": effective_days,
        "outbox_events_deleted": outbox_deleted,
        "scheduler_job_runs_deleted": runs_deleted,
    }


async def dispatch_pending_outbox_events(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    batch_size: int = OUTBOX_BATCH_SIZE,
    lock_owner: str = "scheduler",
) -> int:
    """Claim a batch of outbox events and process them with isolated transactions."""
    started_at = utc_now()
    scheduler_run_id: str | None = None
    processed = 0
    try:
        async with sessionmaker() as claim_session:
            async with claim_session.begin():
                from app.services._local_auth.delivery import purge_expired_delivery_secrets

                await purge_expired_delivery_secrets(claim_session)
                claimed_ids = await OutboxService.claim_batch(
                    claim_session,
                    batch_size=batch_size,
                    lock_owner=lock_owner,
                )

        # Idle polls leave the scheduler run ledger clean; in-memory outbox_dispatch_state
        # tracks poll freshness without inserting ~6.3M empty rows/year.
        if not claimed_ids:
            return 0

        scheduler_run_id = await _record_dispatch_run_start(sessionmaker, started_at=started_at)

        for event_id in claimed_ids:
            event_type = "unknown"
            idempotency_key = None
            event_succeeded = False
            try:
                async with sessionmaker() as session:
                    async with session.begin():
                        event = await session.get(OutboxEvent, event_id)
                        if event is None or event.status != "processing":
                            continue

                        event_type = event.event_type
                        idempotency_key = event.idempotency_key
                        payload_model = get_outbox_payload_model(event.event_type)
                        handler = OUTBOX_EVENT_HANDLERS.get(event.event_type)
                        if payload_model is None or handler is None:
                            await OutboxService.mark_dead_letter(
                                session,
                                event_id,
                                error_message=f"Unknown outbox event type: {event.event_type}",
                            )
                            continue

                        try:
                            payload = payload_model.model_validate(event.payload)
                        except ValidationError as exc:
                            await OutboxService.mark_dead_letter(
                                session,
                                event_id,
                                error_message=f"Invalid outbox payload for {event.event_type}: {exc}",
                            )
                            continue

                        await handler(session, payload)
                        await OutboxService.mark_succeeded(session, event_id)
                        event_succeeded = True
                if event_succeeded:
                    processed += 1
            except RetryableOutboxError as exc:
                async with sessionmaker() as retry_session:
                    async with retry_session.begin():
                        await OutboxService.mark_retry(retry_session, event_id, error_message=str(exc))
                logger.exception(
                    "outbox_event_failed",
                    error_category="retryable_handler_execution",
                    outbox_event_id=event_id,
                    event_type=event_type,
                    idempotency_key=idempotency_key,
                    error_message=str(exc),
                )
            except FatalOutboxError as exc:
                async with sessionmaker() as dead_letter_session:
                    async with dead_letter_session.begin():
                        await OutboxService.mark_dead_letter(
                            dead_letter_session,
                            event_id,
                            error_message=str(exc),
                        )
                logger.exception(
                    "outbox_event_failed",
                    error_category="fatal_handler_execution",
                    outbox_event_id=event_id,
                    event_type=event_type,
                    idempotency_key=idempotency_key,
                    error_message=str(exc),
                )
            except Exception as exc:
                async with sessionmaker() as dead_letter_session:
                    async with dead_letter_session.begin():
                        await OutboxService.mark_dead_letter(
                            dead_letter_session,
                            event_id,
                            error_message=str(exc),
                        )
                logger.exception(
                    "outbox_event_failed",
                    error_category="unclassified_handler_execution",
                    outbox_event_id=event_id,
                    event_type=event_type,
                    idempotency_key=idempotency_key,
                    error_message=str(exc),
                )
    except Exception as exc:
        if scheduler_run_id is not None:
            await _record_dispatch_run_finish(
                sessionmaker,
                scheduler_run_id=scheduler_run_id,
                status="failed",
                error_message=str(exc)[:1024],
            )
        else:
            await _record_dispatch_run_failed(
                sessionmaker,
                started_at=started_at,
                error_message=str(exc)[:1024],
            )
        raise

    await _record_dispatch_run_finish(
        sessionmaker,
        scheduler_run_id=scheduler_run_id,
        status="succeeded",
        events_processed=processed,
    )

    if processed:
        logger.info("outbox_batch_processed", processed=processed)
    return processed
