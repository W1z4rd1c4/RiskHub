from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import activity_logger
from app.core.audit.kri import kri_updated, kri_value_created
from app.models import KeyRiskIndicator, Risk, User
from app.models.kri_history import KRIValueHistory
from app.services.outbox.payloads import KriBreachDetectedPayload
from app.services.outbox.store import OutboxService

from .direct_application import _kri_breach_transition
from .governance import (
    build_kri_value_mutation_changes,
    capture_kri_value_mutation_snapshot,
    describe_kri_limit_breach,
)
from .service import KRIHistoryService


async def apply_approved_kri_value_submission(
    *,
    db: AsyncSession,
    kri: KeyRiskIndicator,
    value: float,
    old_value: float | None,
    recorded_by: User,
    recorded_at: datetime | None,
    period_end: date,
    approval_id: int,
) -> None:
    mutation_snapshot = capture_kri_value_mutation_snapshot(kri)
    history_entry = await KRIHistoryService.record_value(
        db=db,
        kri=kri,
        value=value,
        recorded_by_id=recorded_by.id,
        recorded_at=recorded_at,
        period_end=period_end,
        is_privileged=False,
        validation_date=recorded_at.date() if recorded_at else None,
    )

    await kri_value_created(
        db,
        kri=kri,
        history_entry=history_entry,
        value=value,
        old_value=old_value,
        actor=recorded_by,
        description=f"Recorded via approval #{approval_id}",
        log_activity_func=activity_logger.log_activity,
    )

    kri_changes = build_kri_value_mutation_changes(kri, mutation_snapshot)
    if kri_changes:
        await kri_updated(
            db,
            actor=recorded_by,
            kri=kri,
            changes=kri_changes,
            description=f"Updated via approval #{approval_id} (value submission)",
            log_activity_func=activity_logger.log_activity,
        )


async def record_approved_kri_current_value_edit(
    *,
    db: AsyncSession,
    kri: KeyRiskIndicator,
    value: float,
    old_value: float | None,
    recorded_by: User,
    approval_id: int,
) -> dict[str, dict[str, object]]:
    mutation_snapshot = capture_kri_value_mutation_snapshot(kri)
    history_entry = await KRIHistoryService.record_value(
        db=db,
        kri=kri,
        value=value,
        recorded_by_id=recorded_by.id,
        is_privileged=True,
    )

    await kri_value_created(
        db,
        kri=kri,
        history_entry=history_entry,
        value=value,
        old_value=old_value,
        actor=recorded_by,
        description=f"Recorded via approval #{approval_id}",
        log_activity_func=activity_logger.log_activity,
    )

    return build_kri_value_mutation_changes(kri, mutation_snapshot)


async def apply_approved_kri_history_correction(
    *,
    db: AsyncSession,
    kri: KeyRiskIndicator,
    entry: KRIValueHistory,
    new_value: float,
    corrected_by: User,
    approval_id: int,
) -> None:
    mutation_snapshot = capture_kri_value_mutation_snapshot(kri)
    previous_transition = (
        _kri_breach_transition(
            value=mutation_snapshot.current_value,
            lower_limit=kri.lower_limit,
            upper_limit=kri.upper_limit,
        )
        if mutation_snapshot.current_value is not None
        else None
    )
    # apply_history_correction records the value-correction audit entry itself;
    # old_value was already staleness-checked against the entry upstream.
    updated_entry = await KRIHistoryService.apply_history_correction(
        db=db,
        entry_id=entry.id,
        new_value=new_value,
        corrected_by_id=corrected_by.id,
        description=f"Corrected via approval #{approval_id}",
    )

    kri_changes = build_kri_value_mutation_changes(kri, mutation_snapshot)
    if kri_changes:
        await kri_updated(
            db,
            actor=corrected_by,
            kri=kri,
            changes=kri_changes,
            description=f"Updated via approval #{approval_id} (history correction)",
            log_activity_func=activity_logger.log_activity,
        )

    if "current_value" in kri_changes and kri.current_value is not None:
        breach_msg = describe_kri_limit_breach(
            value=kri.current_value,
            lower_limit=kri.lower_limit,
            upper_limit=kri.upper_limit,
        )
        new_transition = _kri_breach_transition(
            value=kri.current_value,
            lower_limit=kri.lower_limit,
            upper_limit=kri.upper_limit,
        )
        if breach_msg is not None and new_transition is not None and new_transition != previous_transition:
            period_end = updated_entry.period_end if updated_entry is not None else entry.period_end
            period_context = f"for period ending {period_end.isoformat()}"
            kri_state = sa_inspect(kri, raiseerr=False)
            risk = (
                await db.get(Risk, kri.risk_id)
                if kri_state is not None and "risk" in kri_state.unloaded
                else kri.risk
            )
            recipients: list[tuple[int, str, str]] = []
            if kri.reporting_owner_id:
                recipients.append(
                    (
                        kri.reporting_owner_id,
                        "KRI Breach Detected",
                        f"KRI '{kri.metric_name}' breached limits {period_context}! {breach_msg}",
                    )
                )
            if risk and risk.owner_id and risk.owner_id != kri.reporting_owner_id:
                recipients.append(
                    (
                        risk.owner_id,
                        "Risk KRI Breach",
                        (
                            f"KRI for your risk '{risk.risk_id_code}' breached limits "
                            f"{period_context}! {breach_msg}"
                        ),
                    )
                )
            for recipient_user_id, title, message in recipients:
                await OutboxService.enqueue(
                    db,
                    event_type="kri.breach_detected",
                    aggregate_type="kri",
                    aggregate_id=kri.id,
                    idempotency_key=(
                        f"kri.breach.correction.approval:{approval_id}:{kri.id}:{period_end.isoformat()}:"
                        f"{recipient_user_id}:{new_transition}"
                    ),
                    payload=KriBreachDetectedPayload(
                        kri_id=kri.id,
                        recipient_user_id=recipient_user_id,
                        period_end=period_end,
                        breach_transition=new_transition,
                        title=title,
                        message=message,
                    ),
                )
