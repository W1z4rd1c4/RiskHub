from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_logger import build_change_set
from app.core.audit.issue import (
    issue_exception_approved,
    issue_exception_created,
    issue_exception_status_changed,
    issue_status_changed,
)
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.models import Issue, IssueException, User
from app.models.issue import IssueExceptionStatus, IssueStatus

from .transitions import _conflict, ensure_issue_not_closed, is_remediation_complete, status_value


async def request_exception(
    db: AsyncSession,
    *,
    issue: Issue,
    reason: str,
    actor: User,
) -> IssueException:
    ensure_issue_not_closed(issue, "request an exception for")

    now = utc_now()
    for existing_exception in issue.exceptions:
        expires_at = coerce_utc(existing_exception.expires_at)
        if (
            existing_exception.status == IssueExceptionStatus.approved.value
            and expires_at is not None
            and expires_at > now
        ):
            _conflict("Issue already has an active approved exception")

    exception = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.requested.value,
        reason=reason,
        requested_by_id=actor.id,
        requested_at=now,
    )
    db.add(exception)
    await db.flush()

    await issue_exception_created(
        db,
        actor=actor,
        issue=issue,
        exception=exception,
        changes={"status": {"old": None, "new": IssueExceptionStatus.requested.value}},
        description=f"Requested exception for issue {issue.title}",
    )
    return exception


async def approve_exception(
    db: AsyncSession,
    *,
    issue: Issue,
    exception: IssueException,
    expires_at: datetime,
    actor: User,
) -> IssueException:
    # Serialize concurrent exception approvals per issue and reload fresh state under lock.
    locked_issue = (
        await db.execute(
            select(Issue)
            .where(Issue.id == issue.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked_issue is None:
        raise NotFoundError("Issue not found")
    issue = locked_issue

    locked_exception = (
        await db.execute(
            select(IssueException)
            .where(
                IssueException.id == exception.id,
                IssueException.issue_id == issue.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked_exception is None:
        raise NotFoundError("Requested exception not found")
    exception = locked_exception

    ensure_issue_not_closed(issue, "approve an exception for")

    if exception.status != IssueExceptionStatus.requested.value:
        _conflict(f"Only requested exceptions can be approved (current={exception.status})")

    if exception.requested_by_id is not None and exception.requested_by_id == actor.id:
        raise AuthorizationError("Users cannot approve their own exception requests")

    coerced_expires_at = coerce_utc(expires_at)
    if coerced_expires_at is None:
        raise ValidationError("expires_at is required")
    now = utc_now()
    if coerced_expires_at <= now:
        raise ValidationError("expires_at must be in the future")

    existing_approved = (
        await db.execute(
            select(IssueException)
            .where(
                IssueException.issue_id == issue.id,
                IssueException.status == IssueExceptionStatus.approved.value,
            )
            .order_by(IssueException.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    expired_prior = False
    for existing in existing_approved:
        if existing.id == exception.id:
            continue
        existing_expires = coerce_utc(existing.expires_at)
        if existing_expires is not None and existing_expires <= now:
            existing.status = IssueExceptionStatus.expired
            db.add(existing)
            await issue_exception_status_changed(
                db,
                actor=actor,
                issue=issue,
                exception=existing,
                changes={
                    "status": {
                        "old": IssueExceptionStatus.approved.value,
                        "new": IssueExceptionStatus.expired.value,
                    }
                },
                description=f"Expired prior exception for issue {issue.title}",
            )
            expired_prior = True
        else:
            _conflict("Issue already has an active approved exception")
    if expired_prior:
        await db.flush()

    updates = {
        "status": IssueExceptionStatus.approved.value,
        "approved_by_id": actor.id,
        "approved_at": now,
        "expires_at": coerced_expires_at,
    }
    changes = build_change_set(exception, updates)
    for key, exception_value in updates.items():
        setattr(exception, key, exception_value)
    db.add(exception)

    await issue_exception_approved(db, actor=actor, issue=issue, exception=exception, changes=changes)
    return exception


async def revoke_exception(
    db: AsyncSession,
    *,
    issue: Issue,
    exception: IssueException,
    actor: User,
) -> IssueException:
    if exception.status != IssueExceptionStatus.approved.value:
        _conflict(f"Only approved exceptions can be revoked (current={exception.status})")

    expires_at = coerce_utc(exception.expires_at)
    if expires_at is None or expires_at <= utc_now():
        _conflict("Cannot revoke an expired exception")

    updates = {
        "status": IssueExceptionStatus.revoked.value,
    }
    changes = build_change_set(exception, updates)
    for key, exception_value in updates.items():
        setattr(exception, key, exception_value)
    db.add(exception)

    await issue_exception_status_changed(
        db,
        actor=actor,
        issue=issue,
        exception=exception,
        changes=changes,
        description=f"Revoked exception for issue {issue.title}",
    )

    if status_value(issue.status) == IssueStatus.closed.value and not is_remediation_complete(issue.remediation_plan):
        issue_updates = {
            "status": IssueStatus.in_progress.value,
            "closed_at": None,
        }
        issue_changes = build_change_set(issue, issue_updates)
        for key, issue_value in issue_updates.items():
            setattr(issue, key, issue_value)
        db.add(issue)

        await issue_status_changed(
            db,
            actor=actor,
            issue=issue,
            changes=issue_changes,
            description=f"Re-opened issue after exception revocation: {issue.title}",
        )

    return exception
