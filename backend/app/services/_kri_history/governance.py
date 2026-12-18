from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models import KeyRiskIndicator, User
from app.models.kri_history import KRIValueHistory
from app.schemas.approval_request import ApprovalQueuedResponse
from app.schemas.kri import (
    KRIHistoryCapabilitiesRead,
    KRIHistoryEdit,
    KRIHistoryEntry,
    KRIHistoryListResponse,
    KRIRecordValue,
    KRIResponse,
)
from app.services.approval_scenario_policy import approval_privilege_tier


class KRIValueMutationTarget(Protocol):
    @property
    def current_value(self) -> float | None: ...

    @property
    def last_period_end(self) -> date | None: ...

    @property
    def last_reported_at(self) -> datetime | None: ...


@dataclass(frozen=True)
class KRIValueMutationSnapshot:
    current_value: float | None
    last_period_end: date | None
    last_reported_at: datetime | None


def capture_kri_value_mutation_snapshot(kri: KRIValueMutationTarget) -> KRIValueMutationSnapshot:
    return KRIValueMutationSnapshot(
        current_value=kri.current_value,
        last_period_end=kri.last_period_end,
        last_reported_at=kri.last_reported_at,
    )


def build_kri_value_mutation_changes(
    kri: KRIValueMutationTarget,
    snapshot: KRIValueMutationSnapshot,
) -> dict[str, dict[str, object]]:
    changes: dict[str, dict[str, object]] = {}
    if snapshot.current_value != kri.current_value:
        changes["current_value"] = {"old": snapshot.current_value, "new": kri.current_value}
    if snapshot.last_period_end != kri.last_period_end:
        changes["last_period_end"] = {"old": snapshot.last_period_end, "new": kri.last_period_end}
    if snapshot.last_reported_at != kri.last_reported_at:
        changes["last_reported_at"] = {"old": snapshot.last_reported_at, "new": kri.last_reported_at}
    return changes


def build_kri_value_history_activity_changes(
    *,
    old_value: object,
    new_value: object,
    period_end: date,
) -> dict[str, dict[str, object]]:
    return {
        "value": {"old": old_value, "new": new_value},
        "period_end": {"old": None, "new": period_end.isoformat()},
    }


def describe_kri_limit_breach(
    *,
    value: float,
    lower_limit: float,
    upper_limit: float,
) -> str | None:
    if value < lower_limit:
        return f"Value {value} is below lower limit {lower_limit}"
    if value > upper_limit:
        return f"Value {value} exceeds upper limit {upper_limit}"
    return None


async def record_kri_value_governance(
    *,
    db: AsyncSession,
    kri_id: int,
    data: KRIRecordValue,
    current_user: User,
) -> KRIResponse | ApprovalQueuedResponse:
    from .intake import record_kri_value_intake

    return await record_kri_value_intake(
        db=db,
        kri_id=kri_id,
        data=data,
        current_user=current_user,
    )


async def list_kri_history_projection(
    *,
    db: AsyncSession,
    kri_id: int,
    current_user: User,
    include_archived: bool,
    from_date: date | None,
    to_date: date | None,
    offset: int,
    skip: int | None,
    limit: int,
    page: int | None,
    size: int | None,
    sort_by: str,
    sort_direction: str,
) -> KRIHistoryListResponse:
    from app.services._kri_history.service import KRIHistoryService

    from .loading import _load_kri_with_risk_or_404
    from .workflow import ensure_can_read_history, history_capabilities

    kri = await _load_kri_with_risk_or_404(db, kri_id)
    if kri.is_archived and not include_archived:
        raise NotFoundError("KRI not found")
    await ensure_can_read_history(db, current_user, kri)

    effective_limit = size if size is not None else limit
    effective_offset = skip if skip is not None else offset
    if page is not None:
        effective_offset = (page - 1) * effective_limit

    entries, total = await KRIHistoryService.get_history(
        db=db,
        kri_id=kri_id,
        from_date=from_date,
        to_date=to_date,
        offset=effective_offset,
        limit=effective_limit,
        sort_by=sort_by,
        sort_direction=sort_direction,
    )
    items = []
    for entry in entries:
        item = KRIHistoryEntry.model_validate(entry)
        if entry.recorded_by:
            item.recorded_by_name = entry.recorded_by.name
        items.append(item)

    return KRIHistoryListResponse(
        items=items,
        total=total,
        offset=effective_offset,
        limit=effective_limit,
        capabilities=KRIHistoryCapabilitiesRead(**await history_capabilities(db, current_user, kri)),
    )


async def _create_kri_history_correction_approval(
    db: AsyncSession,
    *,
    kri: KeyRiskIndicator,
    entry: KRIValueHistory,
    entry_id: int,
    data: KRIHistoryEdit,
    current_user: User,
):
    from .approval_intake import create_kri_history_correction_approval

    return await create_kri_history_correction_approval(
        db,
        kri=kri,
        entry=entry,
        entry_id=entry_id,
        data=data,
        current_user=current_user,
    )


def _has_wildcard_superuser_permission(user: User) -> bool:
    role = getattr(user, "role", None)
    for rp in getattr(role, "permissions", None) or []:
        perm = getattr(rp, "permission", None)
        if perm is not None and perm.resource == "*" and perm.action == "*":
            return True
    return False


def _can_bypass_history_correction_approval(current_user: User, scenario_policy) -> bool:
    if not scenario_policy.requires_approval:
        return True
    if not approval_privilege_tier(current_user).is_privileged:
        return False
    approver_roles = scenario_policy.approver_roles or []
    if not approver_roles:
        return True
    role_name = getattr(getattr(current_user, "role", None), "name", None)
    if role_name in approver_roles:
        return True
    return _has_wildcard_superuser_permission(current_user) and "cro" in approver_roles


async def correct_kri_history_governance(
    *,
    db: AsyncSession,
    kri_id: int,
    entry_id: int,
    data: KRIHistoryEdit,
    current_user: User,
) -> KRIHistoryEntry | ApprovalQueuedResponse:
    from uuid import uuid4

    from app.core import activity_logger
    from app.core.audit.kri import kri_updated
    from app.services._kri_history.service import KRIHistoryService
    from app.services.approval_scenario_policy import load_approval_scenario_policy
    from app.services.outbox.payloads import KriBreachDetectedPayload
    from app.services.outbox.store import OutboxService

    from .direct_application import _kri_breach_transition
    from .loading import _load_kri_with_risk_or_404
    from .workflow import ensure_can_request_history_correction, is_kri_or_parent_risk_archived

    kri = await _load_kri_with_risk_or_404(db, kri_id, for_update=True)
    await ensure_can_request_history_correction(db, current_user, kri)
    if is_kri_or_parent_risk_archived(kri):
        raise ConflictError(
            "Cannot correct history for archived KRI"
            if kri.is_archived
            else "Cannot correct history for KRI of archived risk"
        )

    entry = (
        await db.execute(
            select(KRIValueHistory).where(KRIValueHistory.id == entry_id, KRIValueHistory.kri_id == kri_id)
        )
    ).scalar_one_or_none()
    if not entry:
        raise NotFoundError("History entry not found")

    scenario_policy = await load_approval_scenario_policy(
        db,
        "kri_history_correction",
        default_roles=["cro"],
    )
    if _can_bypass_history_correction_approval(current_user, scenario_policy):
        try:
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
            updated_entry = await KRIHistoryService.apply_history_correction(
                db=db,
                entry_id=entry_id,
                new_value=data.value,
                corrected_by_id=current_user.id,
            )
            kri_changes = build_kri_value_mutation_changes(kri, mutation_snapshot)
            if kri_changes:
                await kri_updated(
                    db,
                    actor=current_user,
                    kri=kri,
                    changes=kri_changes,
                    description="Updated via direct history correction",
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
                    period_context = f"for period ending {updated_entry.period_end.isoformat()}"
                    recipients: list[tuple[int, str, str]] = []
                    if kri.reporting_owner_id:
                        recipients.append(
                            (
                                kri.reporting_owner_id,
                                "KRI Breach Detected",
                                f"KRI '{kri.metric_name}' breached limits {period_context}! {breach_msg}",
                            )
                        )
                    if kri.risk and kri.risk.owner_id and kri.risk.owner_id != kri.reporting_owner_id:
                        recipients.append(
                            (
                                kri.risk.owner_id,
                                "Risk KRI Breach",
                                (
                                    f"KRI for your risk '{kri.risk.risk_id_code}' breached limits "
                                    f"{period_context}! {breach_msg}"
                                ),
                            )
                        )
                    correction_nonce = uuid4().hex
                    for recipient_user_id, title, message in recipients:
                        await OutboxService.enqueue(
                            db,
                            event_type="kri.breach_detected",
                            aggregate_type="kri",
                            aggregate_id=kri.id,
                            idempotency_key=(
                                f"kri.breach.correction:{kri.id}:{updated_entry.period_end.isoformat()}:"
                                f"{recipient_user_id}:{new_transition}:{correction_nonce}"
                            ),
                            payload=KriBreachDetectedPayload(
                                kri_id=kri.id,
                                recipient_user_id=recipient_user_id,
                                period_end=updated_entry.period_end,
                                breach_transition=new_transition,
                                title=title,
                                message=message,
                            ),
                        )
            await db.commit()
            await db.refresh(updated_entry)
            return KRIHistoryEntry.model_validate(updated_entry)
        except ValueError as exc:
            await db.rollback()
            raise ValidationError(str(exc)) from exc
        except Exception:
            await db.rollback()
            raise

    return await _create_kri_history_correction_approval(
        db,
        kri=kri,
        entry=entry,
        entry_id=entry_id,
        data=data,
        current_user=current_user,
    )
