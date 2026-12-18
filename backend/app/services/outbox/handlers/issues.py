"""Issue-related outbox handlers."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.permissions import can_read_issue_id, get_user_department_ids, has_permission
from app.core.user_query_options import user_selectinload_options
from app.models import (
    Control,
    ControlExecution,
    ControlRiskLink,
    Issue,
    IssueLink,
    KeyRiskIndicator,
    NotificationType,
    Permission,
    Risk,
    Role,
    RolePermission,
    User,
)
from app.models.user import AccessScope
from app.services.notification_service import NotificationService
from app.services.outbox.handlers.common import get_active_user_with_permissions, run_notification_operation
from app.services.outbox.payloads import (
    IssueAssignedPayload,
    IssueExceptionApprovedPayload,
    IssueExceptionRequestedPayload,
)


async def _create_issue_notification(**kwargs) -> None:
    await run_notification_operation(NotificationService.create_notification(**kwargs))


async def _load_issue(db: AsyncSession, issue_id: int) -> Issue | None:
    result = await db.execute(
        select(Issue).options(selectinload(Issue.owner), selectinload(Issue.created_by)).where(Issue.id == issue_id)
    )
    return result.scalar_one_or_none()


async def _load_readable_issue_recipients(
    db: AsyncSession,
    *,
    issue: Issue,
    candidate_user_ids: Iterable[int],
) -> list[User]:
    """Batch-load active recipients with permissions and filter to those who can read ``issue``."""
    target_ids = sorted({user_id for user_id in candidate_user_ids if user_id is not None})
    if not target_ids:
        return []

    users = list(
        (
            await db.execute(
                select(User)
                .options(*user_selectinload_options(include_permissions=True))
                .where(User.id.in_(target_ids), User.is_active.is_(True))
                .order_by(User.id)
            )
        )
        .scalars()
        .all()
    )

    directly_visible_ids: set[int] = set()
    needs_link_check: list[User] = []
    for user in users:
        if not has_permission(user, "issues", "read"):
            continue
        dept_ids = get_user_department_ids(user)
        if dept_ids is None or issue.owner_user_id == user.id or (dept_ids and issue.department_id in dept_ids):
            directly_visible_ids.add(user.id)
        else:
            needs_link_check.append(user)

    linked_owner_ids: set[int] = set()
    if needs_link_check:
        unresolved_ids = {user.id for user in needs_link_check}
        linked_owner_query = union(
            select(Risk.owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(Risk, IssueLink.risk_id == Risk.id)
            .where(IssueLink.issue_id == issue.id, Risk.owner_id.in_(unresolved_ids)),
            select(KeyRiskIndicator.reporting_owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(KeyRiskIndicator, KeyRiskIndicator.risk_id == IssueLink.risk_id)
            .where(
                IssueLink.issue_id == issue.id,
                KeyRiskIndicator.is_archived.is_(False),
                KeyRiskIndicator.reporting_owner_id.in_(unresolved_ids),
            ),
            select(Control.control_owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(ControlRiskLink, ControlRiskLink.risk_id == IssueLink.risk_id)
            .join(Control, Control.id == ControlRiskLink.control_id)
            .where(IssueLink.issue_id == issue.id, Control.control_owner_id.in_(unresolved_ids)),
            select(Control.control_owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(Control, IssueLink.control_id == Control.id)
            .where(IssueLink.issue_id == issue.id, Control.control_owner_id.in_(unresolved_ids)),
            select(Control.control_owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(ControlExecution, IssueLink.execution_id == ControlExecution.id)
            .join(Control, ControlExecution.control_id == Control.id)
            .where(IssueLink.issue_id == issue.id, Control.control_owner_id.in_(unresolved_ids)),
            select(Risk.owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(KeyRiskIndicator, IssueLink.kri_id == KeyRiskIndicator.id)
            .join(Risk, KeyRiskIndicator.risk_id == Risk.id)
            .where(IssueLink.issue_id == issue.id, Risk.owner_id.in_(unresolved_ids)),
            select(KeyRiskIndicator.reporting_owner_id.label("user_id"))
            .select_from(IssueLink)
            .join(KeyRiskIndicator, IssueLink.kri_id == KeyRiskIndicator.id)
            .where(IssueLink.issue_id == issue.id, KeyRiskIndicator.reporting_owner_id.in_(unresolved_ids)),
        )
        linked_owner_ids = {
            int(uid)
            for uid in (await db.execute(linked_owner_query)).scalars().all()
            if uid is not None
        }

    readable_ids = directly_visible_ids | linked_owner_ids
    return [user for user in users if user.id in readable_ids]


async def handle_issue_assigned(db: AsyncSession, payload: IssueAssignedPayload) -> None:
    issue = await _load_issue(db, payload.issue_id)
    if issue is None or payload.owner_user_id == payload.actor_user_id:
        return

    recipient = await get_active_user_with_permissions(db, payload.owner_user_id)
    if recipient is None or not await can_read_issue_id(db, recipient, issue.id):
        return

    await _create_issue_notification(
        db=db,
        user_id=payload.owner_user_id,
        notification_type=NotificationType.ISSUE_ASSIGNED,
        title=f"Issue assigned: {issue.title}",
        message=f"You have been assigned issue '{issue.title}'.",
        resource_type="issue",
        resource_id=issue.id,
    )


async def handle_issue_exception_requested(db: AsyncSession, payload: IssueExceptionRequestedPayload) -> None:
    issue = await _load_issue(db, payload.issue_id)
    actor = await db.get(User, payload.actor_user_id)
    if issue is None or actor is None:
        return

    permission_load = (
        select(User.id)
        .join(Role, User.role_id == Role.id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .join(Permission, RolePermission.permission_id == Permission.id)
        .where(
            User.is_active.is_(True),
            User.access_scope == AccessScope.GLOBAL,
            Permission.resource.in_(("issues", "*")),
            Permission.action.in_(("approve", "*")),
        )
        .distinct()
    )
    recipient_ids = set((await db.execute(permission_load)).scalars().all())
    if issue.owner_user_id is not None:
        recipient_ids.add(issue.owner_user_id)
    recipient_ids.discard(actor.id)

    recipients = await _load_readable_issue_recipients(db, issue=issue, candidate_user_ids=recipient_ids)
    for recipient in recipients:
        await _create_issue_notification(
            db=db,
            user_id=recipient.id,
            notification_type=NotificationType.ISSUE_EXCEPTION_REQUESTED,
            title=f"Exception requested: {issue.title}",
            message=f"{actor.name} requested an exception for issue '{issue.title}'.",
            resource_type="issue",
            resource_id=issue.id,
        )


async def handle_issue_exception_approved(db: AsyncSession, payload: IssueExceptionApprovedPayload) -> None:
    issue = await _load_issue(db, payload.issue_id)
    actor = await db.get(User, payload.actor_user_id)
    if issue is None or actor is None:
        return

    recipient_ids = {
        user_id
        for user_id in (payload.requested_by_id, payload.owner_user_id)
        if user_id is not None and user_id != actor.id
    }
    recipients = await _load_readable_issue_recipients(db, issue=issue, candidate_user_ids=recipient_ids)
    for recipient in recipients:
        await _create_issue_notification(
            db=db,
            user_id=recipient.id,
            notification_type=NotificationType.ISSUE_EXCEPTION_APPROVED,
            title=f"Exception approved: {issue.title}",
            message=f"An exception for issue '{issue.title}' was approved by {actor.name}.",
            resource_type="issue",
            resource_id=issue.id,
        )
