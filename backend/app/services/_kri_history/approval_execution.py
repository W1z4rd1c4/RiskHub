from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import activity_logger
from app.core.audit.kri import kri_updated, kri_value_created
from app.models import KeyRiskIndicator, Risk, User
from app.models.kri_history import KRIValueHistory
from app.services.outbox.payloads import KriBreachDetectedPayload
from app.services.outbox.store import OutboxService

from .governance import (
    build_kri_value_mutation_changes,
    capture_kri_value_mutation_snapshot,
    describe_kri_limit_breach,
)
from .service import KRIHistoryService


def _kri_breach_transition(
    *,
    value: float,
    lower_limit: float,
    upper_limit: float,
) -> Literal["lower", "upper"] | None:
    if value < lower_limit:
        return "lower"
    if value > upper_limit:
        return "upper"
    return None


async def _enqueue_kri_breach_alerts(
    db: AsyncSession,
    *,
    kri: KeyRiskIndicator,
    value: float,
    lower_limit: float | None,
    upper_limit: float | None,
    period_end: date,
    idempotency_scope: str,
) -> None:
    if lower_limit is None or upper_limit is None:
        return
    breach_msg = describe_kri_limit_breach(
        value=value,
        lower_limit=lower_limit,
        upper_limit=upper_limit,
    )
    if breach_msg is None:
        return
    breach_transition = _kri_breach_transition(
        value=value,
        lower_limit=lower_limit,
        upper_limit=upper_limit,
    )
    if breach_transition is None:
        return

    risk = kri.__dict__.get("risk")
    risk_id = getattr(kri, "risk_id", None)
    if risk is None and risk_id is not None:
        risk = await db.get(Risk, risk_id)

    period_context = f"for period ending {period_end.isoformat()}"
    notification_payloads: list[tuple[int, KriBreachDetectedPayload]] = []
    reporting_owner_id = getattr(kri, "reporting_owner_id", None)
    if reporting_owner_id:
        notification_payloads.append(
            (
                reporting_owner_id,
                KriBreachDetectedPayload(
                    kri_id=kri.id,
                    recipient_user_id=reporting_owner_id,
                    period_end=period_end,
                    breach_transition=breach_transition,
                    title="KRI Breach Detected",
                    message=f"KRI '{kri.metric_name}' breached limits {period_context}! {breach_msg}",
                ),
            )
        )

    if risk is not None and risk.owner_id and risk.owner_id != reporting_owner_id:
        risk_owner_id = risk.owner_id
        notification_payloads.append(
            (
                risk_owner_id,
                KriBreachDetectedPayload(
                    kri_id=kri.id,
                    recipient_user_id=risk_owner_id,
                    period_end=period_end,
                    breach_transition=breach_transition,
                    title="Risk KRI Breach",
                    message=(
                        f"KRI for your risk '{risk.risk_id_code}' breached limits "
                        f"{period_context}! {breach_msg}"
                    ),
                ),
            )
        )

    for recipient_user_id, payload in notification_payloads:
        await OutboxService.enqueue(
            db,
            event_type="kri.breach_detected",
            aggregate_type="kri",
            aggregate_id=kri.id,
            idempotency_key=(
                f"kri.breach:{kri.id}:{payload.period_end.isoformat()}:"
                f"{idempotency_scope}:{recipient_user_id}:{payload.breach_transition}"
            ),
            payload=payload,
        )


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

    await _enqueue_kri_breach_alerts(
        db,
        kri=kri,
        value=value,
        lower_limit=getattr(kri, "lower_limit", None),
        upper_limit=getattr(kri, "upper_limit", None),
        period_end=history_entry.period_end,
        idempotency_scope=f"approval:{approval_id}:entry:{history_entry.id}",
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

    await _enqueue_kri_breach_alerts(
        db,
        kri=kri,
        value=value,
        lower_limit=getattr(kri, "lower_limit", None),
        upper_limit=getattr(kri, "upper_limit", None),
        period_end=history_entry.period_end,
        idempotency_scope=f"approval:{approval_id}:entry:{history_entry.id}",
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
    # apply_history_correction records the value-correction audit entry itself;
    # old_value was already staleness-checked against the entry upstream.
    await KRIHistoryService.apply_history_correction(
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
