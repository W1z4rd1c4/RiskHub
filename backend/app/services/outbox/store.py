"""Persistence primitives for transactional outbox operations."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models import OutboxEvent
from app.services.outbox.payloads import OutboxPayloadModel, validate_outbox_payload

OUTBOX_DISPATCH_INTERVAL_SECONDS = 5
OUTBOX_BATCH_SIZE = 50
OUTBOX_MAX_ATTEMPTS = 10
OUTBOX_RECLAIM_AFTER = timedelta(minutes=5)
NON_POSTGRES_OUTBOX_SINGLE_WORKER_ERROR = (
    "Transactional outbox dispatch requires a single worker when the database dialect is not PostgreSQL"
)


def _claimable_events_condition(*, now: datetime, reclaim_before: datetime):
    return or_(
        (OutboxEvent.status == "pending") & (OutboxEvent.available_at <= now),
        (OutboxEvent.status == "processing")
        & (OutboxEvent.locked_at.is_not(None))
        & (OutboxEvent.locked_at <= reclaim_before)
        & (OutboxEvent.attempt_count < OUTBOX_MAX_ATTEMPTS),
    )


def _lock_owner_conditions(event_id: str, lock_owner: str | None) -> list:
    conditions: list = [OutboxEvent.id == event_id]
    if lock_owner is not None:
        conditions.extend(
            [
                OutboxEvent.status == "processing",
                OutboxEvent.locked_by == lock_owner,
            ]
        )
    return conditions


class OutboxService:
    """Persistence operations for durable outbox events."""

    @staticmethod
    async def enqueue(
        db: AsyncSession,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: int | None,
        idempotency_key: str,
        payload: OutboxPayloadModel | dict,
    ) -> OutboxEvent:
        validated_payload = validate_outbox_payload(event_type, payload)
        event = OutboxEvent(
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            idempotency_key=idempotency_key,
            payload=validated_payload.model_dump(mode="json"),
            status="pending",
            available_at=utc_now(),
            created_at=utc_now(),
        )
        db.add(event)
        await db.flush()
        return event

    @staticmethod
    async def dead_letter_exhausted_stale_events(
        db: AsyncSession,
        *,
        now: datetime | None = None,
    ) -> int:
        current_time = now or utc_now()
        reclaim_before = current_time - OUTBOX_RECLAIM_AFTER
        result = await db.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.status == "processing",
                OutboxEvent.locked_at.is_not(None),
                OutboxEvent.locked_at <= reclaim_before,
                OutboxEvent.attempt_count >= OUTBOX_MAX_ATTEMPTS,
            )
            .values(
                status="dead_letter",
                processed_at=current_time,
                locked_at=None,
                locked_by=None,
                last_error=func.coalesce(
                    OutboxEvent.last_error,
                    f"Exhausted max attempts ({OUTBOX_MAX_ATTEMPTS}) after stale processing lock",
                ),
            )
            .returning(OutboxEvent.id)
        )
        dead_lettered_ids = list(result.scalars().all())
        await db.flush()
        return len(dead_lettered_ids)

    @staticmethod
    async def _claim_batch_postgres(
        db: AsyncSession,
        *,
        batch_size: int,
        lock_owner: str,
        now: datetime,
        reclaim_before: datetime,
    ) -> list[str]:
        claimable_ids = (
            select(OutboxEvent.id)
            .where(_claimable_events_condition(now=now, reclaim_before=reclaim_before))
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .cte("claimable_outbox_ids")
        )
        result = await db.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id.in_(select(claimable_ids.c.id)))
            .values(
                status="processing",
                locked_at=now,
                locked_by=lock_owner,
                attempt_count=OutboxEvent.attempt_count + 1,
            )
            .returning(OutboxEvent.id)
        )
        return list(result.scalars().all())

    @staticmethod
    async def _claim_batch_fallback(
        db: AsyncSession,
        *,
        batch_size: int,
        lock_owner: str,
        now: datetime,
        reclaim_before: datetime,
    ) -> list[str]:
        result = await db.execute(
            select(OutboxEvent)
            .where(_claimable_events_condition(now=now, reclaim_before=reclaim_before))
            .order_by(OutboxEvent.created_at.asc())
            .limit(batch_size)
        )
        events = result.scalars().all()
        if not events:
            return []

        event_ids: list[str] = []
        for event in events:
            event.status = "processing"
            event.locked_at = now
            event.locked_by = lock_owner
            event.attempt_count += 1
            db.add(event)
            event_ids.append(event.id)
        return event_ids

    @staticmethod
    async def claim_batch(
        db: AsyncSession,
        *,
        batch_size: int = OUTBOX_BATCH_SIZE,
        lock_owner: str = "scheduler",
    ) -> list[str]:
        now = utc_now()
        reclaim_before = now - OUTBOX_RECLAIM_AFTER
        dialect_name = db.get_bind().dialect.name
        if dialect_name == "postgresql":
            event_ids = await OutboxService._claim_batch_postgres(
                db,
                batch_size=batch_size,
                lock_owner=lock_owner,
                now=now,
                reclaim_before=reclaim_before,
            )
        else:
            event_ids = await OutboxService._claim_batch_fallback(
                db,
                batch_size=batch_size,
                lock_owner=lock_owner,
                now=now,
                reclaim_before=reclaim_before,
            )
        await db.flush()
        return event_ids

    @staticmethod
    async def mark_succeeded(
        db: AsyncSession,
        event_id: str,
        *,
        lock_owner: str | None = None,
    ) -> bool:
        result = await db.execute(
            update(OutboxEvent)
            .where(*_lock_owner_conditions(event_id, lock_owner))
            .values(
                status="succeeded",
                processed_at=utc_now(),
                locked_at=None,
                locked_by=None,
                last_error=None,
            )
            .returning(OutboxEvent.id)
        )
        updated = result.scalar_one_or_none() is not None
        await db.flush()
        return updated

    @staticmethod
    async def mark_dead_letter(
        db: AsyncSession,
        event_id: str,
        *,
        error_message: str,
        lock_owner: str | None = None,
    ) -> bool:
        result = await db.execute(
            update(OutboxEvent)
            .where(*_lock_owner_conditions(event_id, lock_owner))
            .values(
                status="dead_letter",
                processed_at=utc_now(),
                locked_at=None,
                locked_by=None,
                last_error=error_message,
            )
            .returning(OutboxEvent.id)
        )
        updated = result.scalar_one_or_none() is not None
        await db.flush()
        return updated

    @staticmethod
    async def mark_retry(
        db: AsyncSession,
        event_id: str,
        *,
        error_message: str,
        lock_owner: str | None = None,
    ) -> bool:
        select_stmt = (
            select(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .execution_options(populate_existing=True)
        )
        if db.get_bind().dialect.name == "postgresql":
            select_stmt = select_stmt.with_for_update()
        event = (await db.execute(select_stmt)).scalar_one_or_none()
        if event is None:
            return False
        if lock_owner is not None and (event.status != "processing" or event.locked_by != lock_owner):
            return False

        now = utc_now()
        values: dict[str, object] = {
            "locked_at": None,
            "locked_by": None,
            "last_error": error_message,
        }
        if event.attempt_count >= OUTBOX_MAX_ATTEMPTS:
            values["status"] = "dead_letter"
            values["processed_at"] = now
        else:
            delay_seconds = min(300, 2 ** max(0, event.attempt_count - 1))
            values["status"] = "pending"
            values["available_at"] = now + timedelta(seconds=delay_seconds)

        result = await db.execute(
            update(OutboxEvent)
            .where(*_lock_owner_conditions(event_id, lock_owner))
            .values(**values)
            .returning(OutboxEvent.id)
        )
        updated = result.scalar_one_or_none() is not None
        await db.flush()
        return updated


def ensure_outbox_runtime_supported(*, dialect_name: str, worker_count: int) -> None:
    if dialect_name != "postgresql" and worker_count > 1:
        raise RuntimeError(NON_POSTGRES_OUTBOX_SINGLE_WORKER_ERROR)
