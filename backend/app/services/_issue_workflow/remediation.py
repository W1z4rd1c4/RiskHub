from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_logger import build_change_set
from app.core.audit.issue import (
    issue_remediation_status_changed,
    issue_remediation_updated,
    issue_status_changed,
)
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.exceptions import ValidationError
from app.models import Issue, User
from app.models.issue import IssueRemediationStatus, IssueStatus

from .transitions import (
    _completion_updates,
    _conflict,
    _ensure_issue_transition,
    _ensure_remediation_transition,
    _get_or_init_remediation,
    _normalized_note,
    _reopening_updates,
    is_remediation_complete,
    status_value,
)


async def start_remediation(
    db: AsyncSession,
    *,
    issue: Issue,
    actor: User,
    target_date: datetime | None = None,
) -> Issue:
    if issue.status not in {IssueStatus.open.value, IssueStatus.triaged.value}:
        _conflict(f"Issue must be open or triaged to start remediation (current={issue.status})")

    remediation = _get_or_init_remediation(issue)
    target_date = coerce_utc(target_date) or remediation.target_date or issue.due_at

    _ensure_issue_transition(issue.status, IssueStatus.in_progress.value)
    issue_updates = {"status": IssueStatus.in_progress.value}
    issue_changes = build_change_set(issue, issue_updates)
    issue.status = IssueStatus.in_progress

    remediation_updates = {
        "status": IssueRemediationStatus.active.value,
        "target_date": target_date,
    }
    remediation_changes = build_change_set(remediation, remediation_updates)
    remediation.status = IssueRemediationStatus.active
    remediation.target_date = target_date

    db.add(issue)
    db.add(remediation)

    await issue_status_changed(
        db,
        actor=actor,
        issue=issue,
        changes=issue_changes,
        description=f"Started remediation for issue {issue.title}",
    )
    await issue_remediation_status_changed(
        db,
        actor=actor,
        issue=issue,
        plan=remediation,
        changes=remediation_changes,
    )
    return issue


async def update_progress(
    db: AsyncSession,
    *,
    issue: Issue,
    actor: User,
    progress_percent: int | None = None,
    remediation_status: str | None = None,
    blocker_reason: str | None = None,
    completion_notes: str | None = None,
) -> Issue:
    remediation = _get_or_init_remediation(issue)
    if issue.status not in {IssueStatus.in_progress.value, IssueStatus.ready_for_validation.value}:
        _conflict(f"Issue must be in progress to update remediation (current={issue.status})")

    remediation_updates: dict[str, object] = {}
    target_status = status_value(remediation_status) if remediation_status is not None else None
    current_remediation_status = status_value(remediation.status)
    if progress_percent is not None:
        if progress_percent < 0 or progress_percent > 100:
            raise ValidationError("progress_percent must be between 0 and 100")
        remediation_updates["progress_percent"] = progress_percent

    effective_progress = progress_percent if progress_percent is not None else int(remediation.progress_percent or 0)
    if effective_progress == 100 and target_status in {
        IssueRemediationStatus.active.value,
        IssueRemediationStatus.blocked.value,
    }:
        _conflict("Cannot mark remediation active or blocked with 100% progress")
    if (
        target_status == IssueRemediationStatus.completed.value
        and progress_percent is not None
        and progress_percent < 100
    ):
        _conflict("Completed remediation requires 100% progress")

    if target_status is not None:
        reactivating_ready_issue = (
            status_value(issue.status) == IssueStatus.ready_for_validation.value
            and current_remediation_status == IssueRemediationStatus.completed.value
            and target_status in {IssueRemediationStatus.active.value, IssueRemediationStatus.blocked.value}
        )
        if not reactivating_ready_issue:
            _ensure_remediation_transition(remediation.status, target_status)
        if (
            current_remediation_status == IssueRemediationStatus.completed.value
            and target_status != IssueRemediationStatus.completed.value
        ):
            remediation_updates.update(_reopening_updates(remediation, target_status=target_status))
        else:
            remediation_updates["status"] = target_status
    elif (
        current_remediation_status == IssueRemediationStatus.completed.value
        and progress_percent is not None
        and progress_percent < 100
    ):
        remediation_updates.update(
            _reopening_updates(remediation, target_status=IssueRemediationStatus.active.value)
        )
    if blocker_reason is not None:
        remediation_updates["blocker_reason"] = _normalized_note(blocker_reason)
    if completion_notes is not None:
        remediation_updates["completion_notes"] = _normalized_note(completion_notes)

    if target_status == IssueRemediationStatus.completed.value or progress_percent == 100:
        now = utc_now()
        remediation_updates.update(_completion_updates(remediation, now))

    remediation_changes = build_change_set(remediation, remediation_updates)
    for key, value in remediation_updates.items():
        setattr(remediation, key, value)

    issue_updates: dict[str, object] = {}
    if (
        is_remediation_complete(remediation)
        and status_value(issue.status) != IssueStatus.ready_for_validation.value
    ):
        _ensure_issue_transition(issue.status, IssueStatus.ready_for_validation.value)
        issue_updates["status"] = IssueStatus.ready_for_validation.value
    elif (
        not is_remediation_complete(remediation)
        and status_value(issue.status) == IssueStatus.ready_for_validation.value
    ):
        _ensure_issue_transition(issue.status, IssueStatus.in_progress.value)
        issue_updates["status"] = IssueStatus.in_progress.value

    issue_changes = build_change_set(issue, issue_updates)
    for key, value in issue_updates.items():
        setattr(issue, key, value)

    db.add(issue)
    db.add(remediation)

    await issue_remediation_updated(
        db,
        actor=actor,
        issue=issue,
        plan=remediation,
        changes=remediation_changes,
        description=f"Updated remediation progress for issue {issue.title}",
    )
    if issue_changes:
        await issue_status_changed(db, actor=actor, issue=issue, changes=issue_changes)
    return issue
