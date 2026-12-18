"""Dispatch claimed outbox events using isolated transactions."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.datetime_utils import coerce_utc, utc_now
from app.core.logging import get_logger
from app.core.scheduler_registry import SCHEDULER_RUNTIME_JOB_NAME
from app.core.scheduler_runtime import runtime_state
from app.models import LocalAuthDelivery, LocalAuthGrant, OutboxEvent, User
from app.models.scheduler_job_run import SchedulerJobRun
from app.services.outbox.errors import FatalOutboxError, RetryableOutboxError
from app.services.outbox.payloads import (
    LocalAuthDeliveryPayload,
    ValidationError,
    get_outbox_payload_model,
)
from app.services.outbox.registry import OUTBOX_EVENT_HANDLERS
from app.services.outbox.store import OUTBOX_BATCH_SIZE, OutboxService

if TYPE_CHECKING:
    from app.core.config import Settings

logger = get_logger("outbox")

OUTBOX_RETENTION_DAYS_ENV = "OUTBOX_RETENTION_DAYS"
DEFAULT_OUTBOX_RETENTION_DAYS = 30
OUTBOX_RETENTION_BATCH_SIZE = 1000
_DEFAULT_LOCAL_AUTH_HANDLER = OUTBOX_EVENT_HANDLERS.get("local_auth.deliver")
_POST_SMTP_FINALIZE_ATTEMPTS = 3
_POST_SMTP_FINALIZE_RETRY_BASE_SECONDS = 0.05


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


async def _prepare_local_auth_delivery(
    session: AsyncSession,
    *,
    delivery_id: str,
) -> tuple[Settings, str, dict] | None:
    """Validate and decrypt a local_auth delivery inside short TX #1 (no network I/O)."""
    from app.services._local_auth import delivery as local_auth_delivery
    from app.services.identity_installation import validate_installation_binding

    settings = local_auth_delivery.get_settings()
    row = await session.get(LocalAuthDelivery, delivery_id)
    if row is None or row.ciphertext is None or row.sent_at is not None:
        return None
    user = await session.get(User, row.user_id)
    grant = await session.get(LocalAuthGrant, row.grant_id) if row.grant_id else None
    expires = coerce_utc(row.expires_at)
    valid = (
        local_auth_delivery.native_identity_selected(settings)
        and user is not None
        and expires is not None
        and expires > utc_now()
    )
    if row.grant_id:
        valid = (
            valid
            and grant is not None
            and user is not None
            and local_auth_delivery.grant_active(grant, user, row.installation_id)
        )
    if not valid:
        row.ciphertext, row.status = None, "cancelled"
        return None
    try:
        binding = await validate_installation_binding(session, settings=settings)
        if binding.installation_id != row.installation_id:
            raise ValueError("Delivery installation mismatch")
        keys = local_auth_delivery.LocalKeyring.load(settings.local_auth_keyring_file)
        plaintext = keys.decrypt(
            "delivery",
            row.key_id,
            row.ciphertext,
            [row.installation_id, str(row.user_id), row.id, row.grant_id or "notice"],
        )
        mail_payload = json.loads(plaintext)
    except Exception:
        raise RetryableOutboxError("Local identity delivery unavailable") from None
    return settings, row.id, mail_payload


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
            pending_smtp: tuple[Settings, str, dict] | None = None
            try:
                async with sessionmaker() as session:
                    async with session.begin():
                        event = await session.get(
                            OutboxEvent,
                            event_id,
                            populate_existing=True,
                            with_for_update=True,
                        )
                        if event is None or event.status != "processing" or event.locked_by != lock_owner:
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
                                lock_owner=lock_owner,
                            )
                            continue

                        try:
                            payload = payload_model.model_validate(event.payload)
                        except ValidationError as exc:
                            await OutboxService.mark_dead_letter(
                                session,
                                event_id,
                                error_message=f"Invalid outbox payload for {event.event_type}: {exc}",
                                lock_owner=lock_owner,
                            )
                            continue

                        if (
                            event.event_type == "local_auth.deliver"
                            and handler is _DEFAULT_LOCAL_AUTH_HANDLER
                            and isinstance(payload, LocalAuthDeliveryPayload)
                        ):
                            pending_smtp = await _prepare_local_auth_delivery(
                                session,
                                delivery_id=payload.delivery_id,
                            )
                            if pending_smtp is None:
                                await OutboxService.mark_succeeded(session, event_id)
                                event_succeeded = True
                        else:
                            await handler(session, payload)
                            await OutboxService.mark_succeeded(session, event_id)
                            event_succeeded = True

                if pending_smtp is not None:
                    # Run external SMTP network I/O outside any open DB transaction.
                    from app.services._local_auth import delivery as local_auth_delivery

                    smtp_settings, delivery_id, mail_payload = pending_smtp
                    try:
                        await asyncio.to_thread(
                            local_auth_delivery.send_smtp,
                            smtp_settings,
                            delivery_id=delivery_id,
                            payload=mail_payload,
                        )
                    except Exception:
                        raise RetryableOutboxError("Local identity delivery unavailable") from None

                    finalize_error: Exception | None = None
                    for finalize_attempt in range(1, _POST_SMTP_FINALIZE_ATTEMPTS + 1):
                        try:
                            async with sessionmaker() as finalize_session:
                                async with finalize_session.begin():
                                    event = await finalize_session.get(
                                        OutboxEvent,
                                        event_id,
                                        populate_existing=True,
                                        with_for_update=True,
                                    )
                                    if (
                                        event is None
                                        or event.status != "processing"
                                        or event.locked_by != lock_owner
                                    ):
                                        logger.warning(
                                            "outbox_event_lease_lost_before_finalize",
                                            outbox_event_id=event_id,
                                            event_type=event_type,
                                            delivery_id=delivery_id,
                                            lock_owner=lock_owner,
                                            current_status=event.status if event is not None else None,
                                            current_lock_owner=event.locked_by if event is not None else None,
                                        )
                                        finalize_error = None
                                        break
                                    row = await finalize_session.get(
                                        LocalAuthDelivery,
                                        delivery_id,
                                        populate_existing=True,
                                        with_for_update=True,
                                    )
                                    if row is not None and row.sent_at is None:
                                        row.sent_at, row.status, row.ciphertext = utc_now(), "sent", None
                                        finalize_session.add(row)
                                    await OutboxService.mark_succeeded(finalize_session, event_id)
                                    event_succeeded = True
                                    finalize_error = None
                                    break
                        except Exception as exc:
                            finalize_error = exc
                            if finalize_attempt < _POST_SMTP_FINALIZE_ATTEMPTS:
                                logger.warning(
                                    "outbox_post_smtp_finalize_retry",
                                    outbox_event_id=event_id,
                                    event_type=event_type,
                                    delivery_id=delivery_id,
                                    attempt=finalize_attempt,
                                    max_attempts=_POST_SMTP_FINALIZE_ATTEMPTS,
                                    error_message=str(exc),
                                )
                                await asyncio.sleep(_POST_SMTP_FINALIZE_RETRY_BASE_SECONDS * finalize_attempt)
                    if finalize_error is not None:
                        # SMTP already succeeded; never dead-letter delivered mail as a permanent failure.
                        logger.error(
                            "outbox_post_smtp_finalize_failed",
                            error_category="post_smtp_finalize_db_error",
                            outbox_event_id=event_id,
                            event_type=event_type,
                            delivery_id=delivery_id,
                            idempotency_key=idempotency_key,
                            error_message=str(finalize_error),
                            exc_info=finalize_error,
                        )

                if event_succeeded:
                    processed += 1
            except RetryableOutboxError as exc:
                async with sessionmaker() as retry_session:
                    async with retry_session.begin():
                        await OutboxService.mark_retry(
                            retry_session,
                            event_id,
                            error_message=str(exc),
                            lock_owner=lock_owner,
                        )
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
                            lock_owner=lock_owner,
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
                            lock_owner=lock_owner,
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
