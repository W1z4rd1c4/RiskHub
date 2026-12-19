from __future__ import annotations

from typing import Literal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit.issue import issue_status_changed
from app.core.audit.kri import kri_history_corrected
from app.core.datetime_utils import utc_now
from app.models import Issue, User
from app.models.issue import IssueSourceType, IssueStatus
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.kri_history import KRIValueHistory
from app.services._monitoring_status import classify_kri_breach
from app.services.outbox.payloads import KriBreachDetectedPayload
from app.services.outbox.store import OutboxService

from .governance import describe_kri_limit_breach
from .logging import logger

AUTO_CLOSED_KRI_BREACH_NOTE = "Auto-closed because corrected KRI breach is now within limits."


def _status_value(status: IssueStatus | str) -> str:
    return status.value if isinstance(status, IssueStatus) else str(status)


async def _close_retracted_kri_breach_issues(
    db: AsyncSession,
    *,
    entry: KRIValueHistory,
    actor: User,
) -> None:
    result = await db.execute(
        select(Issue)
        .where(
            Issue.source_type == IssueSourceType.kri_breach,
            Issue.source_id == entry.id,
            Issue.status != IssueStatus.closed,
        )
        .with_for_update()
    )
    issues = list(result.scalars().all())
    if not issues:
        return

    now = utc_now()
    for issue in issues:
        old_status = _status_value(issue.status)
        old_closed_at = issue.closed_at
        old_validation_note = issue.validation_note
        issue.status = IssueStatus.closed
        issue.closed_at = now
        issue.validation_note = AUTO_CLOSED_KRI_BREACH_NOTE
        await issue_status_changed(
            db,
            actor=actor,
            issue=issue,
            changes={
                "status": {"old": old_status, "new": IssueStatus.closed.value},
                "closed_at": {"old": old_closed_at, "new": now},
                "validation_note": {"old": old_validation_note, "new": AUTO_CLOSED_KRI_BREACH_NOTE},
            },
            description=AUTO_CLOSED_KRI_BREACH_NOTE,
        )


async def apply_history_correction(
    db: AsyncSession,
    entry_id: int,
    new_value: float,
    corrected_by_id: int,
    description: str | None = None,
) -> KRIValueHistory:
    """
    Apply a correction to a historical entry.

    If the corrected entry is the latest for the KRI, also updates current_value.
    Every correction records an activity-log entry with the old and new value;
    corrections are history rewrites and must never be unaudited.

    Args:
        db: Database session
        entry_id: ID of the history entry to correct
        new_value: The corrected value
        corrected_by_id: ID of user making the correction
        description: Optional caller context for the audit record

    Returns:
        Updated KRIValueHistory entry
    """
    # Get the entry
    result = await db.execute(
        select(KRIValueHistory)
        .where(KRIValueHistory.id == entry_id)
        .options(selectinload(KRIValueHistory.kri))
        .with_for_update()
    )
    entry = result.scalar_one_or_none()

    if not entry:
        raise ValueError(f"History entry {entry_id} not found")
    kri_result = await db.execute(
        select(KeyRiskIndicator)
        .where(KeyRiskIndicator.id == entry.kri_id)
        .options(selectinload(KeyRiskIndicator.risk))
        .with_for_update()
    )
    locked_kri = kri_result.scalar_one_or_none()
    if locked_kri is None:
        raise ValueError(f"KRI {entry.kri_id} not found")

    actor = await db.get(User, corrected_by_id)
    if actor is None:
        raise ValueError(f"User {corrected_by_id} not found")
    old_value = entry.value

    breach_status = classify_kri_breach(
        current_value=new_value,
        lower_limit=entry.lower_limit,
        upper_limit=entry.upper_limit,
    )

    # Update entry
    entry.value = new_value
    entry.breach_status = breach_status
    await kri_history_corrected(
        db,
        kri=locked_kri,
        history_entry=entry,
        actor=actor,
        changes={"value": {"old": old_value, "new": new_value}},
        description=description,
    )
    if breach_status == "within":
        await _close_retracted_kri_breach_issues(db, entry=entry, actor=actor)
    else:
        breach_transition: Literal["lower", "upper"] = "lower" if breach_status == "below" else "upper"
        breach_msg = describe_kri_limit_breach(
            value=new_value,
            lower_limit=entry.lower_limit,
            upper_limit=entry.upper_limit,
        )
        if breach_msg is not None:
            period_context = f"for period ending {entry.period_end.isoformat()}"
            notification_payloads: list[tuple[int, KriBreachDetectedPayload]] = []
            if locked_kri.reporting_owner_id:
                reporting_owner_id = locked_kri.reporting_owner_id
                notification_payloads.append(
                    (
                        reporting_owner_id,
                        KriBreachDetectedPayload(
                            kri_id=locked_kri.id,
                            recipient_user_id=reporting_owner_id,
                            period_end=entry.period_end,
                            breach_transition=breach_transition,
                            title="KRI Breach Detected",
                            message=f"KRI '{locked_kri.metric_name}' breached limits {period_context}! {breach_msg}",
                        ),
                    )
                )
            if (
                locked_kri.risk
                and locked_kri.risk.owner_id
                and locked_kri.risk.owner_id != locked_kri.reporting_owner_id
            ):
                risk_owner_id = locked_kri.risk.owner_id
                notification_payloads.append(
                    (
                        risk_owner_id,
                        KriBreachDetectedPayload(
                            kri_id=locked_kri.id,
                            recipient_user_id=risk_owner_id,
                            period_end=entry.period_end,
                            breach_transition=breach_transition,
                            title="Risk KRI Breach",
                            message=(
                                f"KRI for your risk '{locked_kri.risk.risk_id_code}' breached limits "
                                f"{period_context}! {breach_msg}"
                            ),
                        ),
                    )
                )
            correction_token = uuid4().hex
            for recipient_user_id, payload in notification_payloads:
                await OutboxService.enqueue(
                    db,
                    event_type="kri.breach_detected",
                    aggregate_type="kri",
                    aggregate_id=locked_kri.id,
                    idempotency_key=(
                        f"kri.breach:{locked_kri.id}:{payload.period_end.isoformat()}:"
                        f"correction:{entry.id}:{correction_token}:{recipient_user_id}:{payload.breach_transition}"
                    ),
                    payload=payload,
                )

    # Check if this is the latest entry for the KRI
    latest_result = await db.execute(
        select(KRIValueHistory)
        .where(KRIValueHistory.kri_id == entry.kri_id)
        .order_by(
            KRIValueHistory.period_end.desc(),
            KRIValueHistory.recorded_at.desc(),
            KRIValueHistory.id.desc(),
        )
        .limit(1)
    )
    latest_entry = latest_result.scalar_one_or_none()

    if latest_entry and latest_entry.id == entry.id:
        # Update KRI current value
        locked_kri.current_value = new_value
        if locked_kri.last_period_end is None or entry.period_end >= locked_kri.last_period_end:
            locked_kri.last_period_end = entry.period_end
        logger.info(f"Updated KRI {entry.kri_id} current_value to {new_value} from history correction")

    await db.flush()
    logger.info(f"Applied correction to history entry {entry_id}: value {new_value}")

    return entry
