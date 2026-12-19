"""Approval-related outbox handlers."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.approval_display import approval_resource_label
from app.models import ApprovalRequest, ApprovalStatus, Notification, NotificationType, User
from app.services._governed_mutations import (
    InvalidGovernedProcessNotificationIdentity,
    strict_governed_process_notification_identity,
)
from app.services._notification_approval_helpers import eligible_approval_notification_recipients
from app.services.approval_scenario_policy import approval_privilege_tier
from app.services.notification_service import NotificationService
from app.services.outbox.handlers.common import run_notification_operation
from app.services.outbox.payloads import (
    ApprovalRequestCancelledPayload,
    ApprovalRequestCreatedPayload,
    ApprovalRequestExpiredPayload,
    ApprovalRequestResolvedPayload,
)


async def _load_approval(db: AsyncSession, approval_id: int) -> ApprovalRequest | None:
    result = await db.execute(
        select(ApprovalRequest)
        .options(
            selectinload(ApprovalRequest.requested_by),
            selectinload(ApprovalRequest.resolved_by),
            selectinload(ApprovalRequest.primary_approver),
            selectinload(ApprovalRequest.governed_mutation_proposal),
        )
        .where(ApprovalRequest.id == approval_id)
    )
    return result.scalar_one_or_none()


def _proposal_dispatch_kind(approval: ApprovalRequest) -> str:
    proposal = approval.governed_mutation_proposal
    if proposal is None:
        return "legacy"
    try:
        identity = strict_governed_process_notification_identity(proposal)
    except InvalidGovernedProcessNotificationIdentity:
        return "invalid"
    return "governed" if identity is not None else "unsupported"


async def handle_approval_request_created(db: AsyncSession, payload: ApprovalRequestCreatedPayload) -> None:
    approval = await _load_approval(db, payload.approval_id)
    if approval is None:
        return

    dispatch_kind = _proposal_dispatch_kind(approval)
    if dispatch_kind == "governed":
        await run_notification_operation(
            NotificationService.notify_governed_action_required(
                db,
                approval,
                event="submitted",
                strict_errors=True,
            )
        )
        return
    if dispatch_kind != "legacy":
        return

    action_label = "delete" if approval.action_type.value == "delete" else "edit"
    resource_label = approval_resource_label(approval)
    if approval.status == ApprovalStatus.PENDING_PRIVILEGED:
        recipients, _skipped = await eligible_approval_notification_recipients(
            db,
            approval,
            exclude_user_id=approval.requested_by_id,
        )
        escalation_title = f"Privileged {action_label} approval required"
        escalation_message = (
            f"{approval.resource_type.value.upper()} {action_label} request for "
            f"'{resource_label}' requires privileged approval."
        )
        for approver in recipients:
            tier = approval_privilege_tier(approver, approval)
            if not tier.is_privileged or tier.privileged_scenario_match is False:
                continue
            existing = (
                await db.execute(
                    select(Notification.id)
                    .where(
                        Notification.user_id == approver.id,
                        Notification.type == NotificationType.APPROVAL_PENDING,
                        Notification.resource_type == "approval",
                        Notification.resource_id == approval.id,
                        Notification.title == escalation_title,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing is not None:
                continue
            await run_notification_operation(
                NotificationService.create_notification(
                    db=db,
                    user_id=approver.id,
                    notification_type=NotificationType.APPROVAL_PENDING,
                    title=escalation_title,
                    message=escalation_message,
                    resource_type="approval",
                    resource_id=approval.id,
                )
            )
        return

    if approval.primary_approver_id and approval.primary_approver_id != approval.requested_by_id:
        await run_notification_operation(
            NotificationService.create_notification_once(
                db=db,
                user_id=approval.primary_approver_id,
                notification_type=NotificationType.APPROVAL_PENDING,
                title=f"{approval.resource_type.value.upper()} {action_label.capitalize()} Request",
                message=f"{resource_label} requires your approval.",
                resource_type="approval",
                resource_id=approval.id,
            )
        )

    await run_notification_operation(NotificationService.notify_approvers(db, approval, strict_errors=True))


async def handle_approval_request_resolved(db: AsyncSession, payload: ApprovalRequestResolvedPayload) -> None:
    approval = await _load_approval(db, payload.approval_id)
    if approval is None:
        return
    dispatch_kind = _proposal_dispatch_kind(approval)
    if dispatch_kind == "governed":
        await run_notification_operation(
            NotificationService.notify_governed_request_update(
                db,
                approval,
                outcome="approved" if payload.approved else "rejected",
                strict_errors=True,
            )
        )
        return
    if dispatch_kind != "legacy":
        return
    await run_notification_operation(
        NotificationService.notify_requester_resolved(db, approval, approved=payload.approved, strict_errors=True)
    )


async def handle_approval_request_cancelled(db: AsyncSession, payload: ApprovalRequestCancelledPayload) -> None:
    approval = await _load_approval(db, payload.approval_id)
    if approval is None:
        return
    dispatch_kind = _proposal_dispatch_kind(approval)
    if dispatch_kind == "governed":
        await run_notification_operation(
            NotificationService.notify_governed_action_required(
                db,
                approval,
                event="cancelled",
                strict_errors=True,
            )
        )
        await run_notification_operation(
            NotificationService.notify_governed_request_update(
                db,
                approval,
                outcome="cancelled",
                strict_errors=True,
            )
        )
        return
    if dispatch_kind != "legacy":
        return
    cancelled_by = await db.get(User, payload.cancelled_by_user_id)
    if cancelled_by is None:
        return
    await run_notification_operation(
        NotificationService.notify_approvers_cancelled(
            db=db,
            approval=approval,
            cancelled_by_user=cancelled_by,
            strict_errors=True,
        )
    )


async def handle_approval_request_expired(db: AsyncSession, payload: ApprovalRequestExpiredPayload) -> None:
    approval = await _load_approval(db, payload.approval_id)
    if approval is None or _proposal_dispatch_kind(approval) != "governed":
        return
    await run_notification_operation(
        NotificationService.notify_governed_action_required(
            db,
            approval,
            event="expired",
            strict_errors=True,
        )
    )
    await run_notification_operation(
        NotificationService.notify_governed_request_update(
            db,
            approval,
            outcome="expired",
            strict_errors=True,
        )
    )
