"""Issue deadline reminders, overdue escalation, and exception expiry handling."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload, selectinload

from app.core.audit.issue import issue_exception_status_changed, issue_status_changed
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.permissions import can_read_issue_id
from app.core.user_query_options import user_selectinload_options
from app.models import Issue, IssueException, IssueRemediationPlan, Role, RolePermission, User
from app.models.global_config import ConfigDefaults, get_config_int
from app.models.issue import IssueExceptionStatus, IssueStatus
from app.models.notification import NotificationType
from app.models.role import Permission, RoleType
from app.services import issue_deadline_decisions as deadline_decisions
from app.services._deadline_execution import (
    DEADLINE_DEDUPE_JITTER_BUFFER,
    DeadlineNotificationExecutionPlan,
    execute_deadline_notification_plan,
    increment_deadline_results,
    run_deadline_items,
)
from app.services._issue_workflow import is_remediation_complete, status_value

logger = logging.getLogger(__name__)


class IssueDeadlineService:
    DUE_SOON_DEFAULT_DAYS = ConfigDefaults.ADVANCE_REMINDER_DAYS
    OVERDUE_REMINDER_DEFAULT_DAYS = ConfigDefaults.DUPLICATE_LOOKBACK_DAYS
    ESCALATION_REMINDER_DEFAULT_DAYS = ConfigDefaults.DUPLICATE_LOOKBACK_DAYS

    @staticmethod
    def _active_exception(issue: Issue, now: datetime):
        approved = []
        for ex in issue.exceptions:
            expires_at = coerce_utc(ex.expires_at)
            if ex.status == IssueExceptionStatus.approved.value and expires_at is not None and expires_at > now:
                approved.append(ex)
        if not approved:
            return None
        approved.sort(
            key=lambda ex: coerce_utc(ex.approved_at) or coerce_utc(ex.created_at) or datetime.min.replace(tzinfo=UTC),
            reverse=True,
        )
        return approved[0]

    @staticmethod
    async def _load_config(db: AsyncSession) -> dict[str, int]:
        return {
            "due_soon_days": await get_config_int(
                db,
                "issue_due_soon_reminder_days",
                IssueDeadlineService.DUE_SOON_DEFAULT_DAYS,
            ),
            "overdue_reminder_days": await get_config_int(
                db,
                "issue_overdue_reminder_days",
                IssueDeadlineService.OVERDUE_REMINDER_DEFAULT_DAYS,
            ),
            "escalation_reminder_days": await get_config_int(
                db,
                "issue_escalation_reminder_days",
                IssueDeadlineService.ESCALATION_REMINDER_DEFAULT_DAYS,
            ),
        }

    @staticmethod
    async def _users_by_ids(db: AsyncSession, user_ids: set[int]) -> dict[int, User]:
        if not user_ids:
            return {}
        result = await db.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id.in_(user_ids), User.is_active.is_(True))
        )
        return {user.id: user for user in result.scalars().all()}

    @staticmethod
    async def _escalation_recipients(db: AsyncSession) -> list[User]:
        role_names = [RoleType.RISK_MANAGER.value, RoleType.CRO.value]
        has_issue_read_permission = exists(
            select(RolePermission.id)
            .join(Permission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == User.role_id)
            .where(Permission.resource.in_(("issues", "*")))
            .where(Permission.action.in_(("read", "*")))
        )
        stmt = (
            select(User)
            .join(Role, User.role_id == Role.id)
            .where(User.is_active.is_(True))
            .where(Role.name.in_(role_names))
            .where(has_issue_read_permission)
            .options(*user_selectinload_options(include_permissions=True))
        )
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def _create_issue_notification(
        db: AsyncSession,
        *,
        user: User,
        issue: Issue,
        notification_type: NotificationType,
        title: str,
        message: str,
        now: datetime,
    ) -> bool:
        return await execute_deadline_notification_plan(
            db=db,
            plan=DeadlineNotificationExecutionPlan(
                user_id=user.id,
                notification_type=notification_type,
                title=title,
                message=message,
                resource_type="issue",
                resource_id=issue.id,
                now=now,
                visibility_check=lambda: can_read_issue_id(db, user, issue.id),
            ),
        )

    @staticmethod
    async def _expire_exceptions(db: AsyncSession, issue: Issue, now: datetime) -> tuple[int, bool]:
        expired_count = 0
        reopened = False

        for ex in issue.exceptions:
            expires_at = coerce_utc(ex.expires_at)
            if ex.status != IssueExceptionStatus.approved.value or expires_at is None or expires_at > now:
                continue

            old_status = ex.status
            ex.status = IssueExceptionStatus.expired
            db.add(ex)
            expired_count += 1

            await issue_exception_status_changed(
                db,
                actor=None,
                issue=issue,
                exception=ex,
                changes={"status": {"old": old_status, "new": ex.status}},
                description=f"Issue exception expired for {issue.title}",
            )

        if expired_count:
            if (
                status_value(issue.status) == IssueStatus.closed.value
                and not is_remediation_complete(issue.remediation_plan)
                and IssueDeadlineService._active_exception(issue, now) is None
            ):
                issue.status = IssueStatus.in_progress
                issue.closed_at = None
                db.add(issue)
                reopened = True
                await issue_status_changed(
                    db,
                    actor=None,
                    issue=issue,
                    changes={"status": {"old": IssueStatus.closed.value, "new": IssueStatus.in_progress.value}},
                    description=f"Re-opened issue after exception expiry: {issue.title}",
                )

        return expired_count, reopened

    @staticmethod
    async def _process_issue_deadline(
        db: AsyncSession,
        *,
        issue: Issue,
        now: datetime,
        due_soon_cutoff: datetime,
        due_soon_backoff: datetime,
        overdue_cutoff: datetime,
        escalation_cutoff: datetime,
        users_by_id: dict[int, User],
        escalation_users: list[User],
    ) -> dict[str, int]:
        issue_results = {
            "due_soon": 0,
            "overdue": 0,
            "escalated": 0,
            "exceptions_expired": 0,
            "reopened": 0,
            "notifications_created": 0,
        }

        expired_count, reopened = await IssueDeadlineService._expire_exceptions(db, issue, now)
        if expired_count:
            increment_deadline_results(issue_results, "exceptions_expired", count=expired_count)
        if reopened:
            increment_deadline_results(issue_results, "reopened")

        # Skip deadline notifications for issues suppressed by active approved exception.
        if IssueDeadlineService._active_exception(issue, now) is not None:
            return issue_results

        if issue.status == IssueStatus.closed.value:
            return issue_results

        due_at = coerce_utc(issue.due_at)
        if due_at is None:
            return issue_results

        owner_ids = {
            uid
            for uid in {
                issue.owner_user_id,
                issue.remediation_plan.owner_user_id if issue.remediation_plan else None,
            }
            if uid is not None
        }
        recipients = [users_by_id[uid] for uid in owner_ids if uid in users_by_id]

        if deadline_decisions.should_send_issue_due_soon(
            now=now,
            due_at=due_at,
            due_soon_cutoff=due_soon_cutoff,
            due_soon_backoff=due_soon_backoff,
            last_due_soon_notified_at=issue.last_due_soon_notified_at,
        ):
            await IssueDeadlineService._fan_out_and_stamp(
                db,
                issue=issue,
                recipients=recipients,
                plan=deadline_decisions.build_issue_due_soon_notification_plan(issue=issue, due_at=due_at),
                stamp_field="last_due_soon_notified_at",
                result_key="due_soon",
                issue_results=issue_results,
                now=now,
            )

        if due_at >= now:
            return issue_results

        if deadline_decisions.should_send_issue_overdue(
            now=now,
            due_at=due_at,
            overdue_cutoff=overdue_cutoff,
            last_overdue_notified_at=issue.last_overdue_notified_at,
        ):
            await IssueDeadlineService._fan_out_and_stamp(
                db,
                issue=issue,
                recipients=recipients,
                plan=deadline_decisions.build_issue_overdue_notification_plan(issue=issue, due_at=due_at),
                stamp_field="last_overdue_notified_at",
                result_key="overdue",
                issue_results=issue_results,
                now=now,
            )

        if deadline_decisions.should_escalate_issue_overdue(
            now=now,
            due_at=due_at,
            escalation_cutoff=escalation_cutoff,
            last_escalated_at=issue.last_escalated_at,
            issue_severity=issue.severity,
        ):
            owner_recipient_ids = {user.id for user in recipients}
            escalation_recipients = [user for user in escalation_users if user.id not in owner_recipient_ids]
            await IssueDeadlineService._fan_out_and_stamp(
                db,
                issue=issue,
                recipients=escalation_recipients,
                plan=deadline_decisions.build_issue_escalation_notification_plan(issue=issue, due_at=due_at),
                stamp_field="last_escalated_at",
                result_key="escalated",
                issue_results=issue_results,
                now=now,
            )

        return issue_results

    @staticmethod
    async def _fan_out_and_stamp(
        db: AsyncSession,
        *,
        issue: Issue,
        recipients: list[User],
        plan: deadline_decisions.IssueDeadlineNotificationPlan,
        stamp_field: str,
        result_key: str,
        issue_results: dict[str, int],
        now: datetime,
    ) -> None:
        """Notify recipients; stamp the backoff field only if at least one notification landed."""
        created_count = 0
        for user in recipients:
            created = await IssueDeadlineService._create_issue_notification(
                db,
                user=user,
                issue=issue,
                notification_type=plan.notification_type,
                title=plan.title,
                message=plan.message,
                now=now,
            )
            if created:
                created_count += 1
        if created_count:
            setattr(issue, stamp_field, now)
            db.add(issue)
            increment_deadline_results(issue_results, result_key)
            increment_deadline_results(issue_results, "notifications_created", count=created_count)

    @staticmethod
    def _backoff_cutoff(now: datetime, days: int) -> datetime:
        delta = timedelta(days=days)
        if days > 0:
            delta = max(timedelta(0), delta - DEADLINE_DEDUPE_JITTER_BUFFER)
        return now - delta

    @staticmethod
    async def check_issue_deadlines(db: AsyncSession, *, now: datetime | None = None) -> dict[str, int]:
        now = now or utc_now()
        config = await IssueDeadlineService._load_config(db)

        results = {
            "total_checked": 0,
            "due_soon": 0,
            "overdue": 0,
            "escalated": 0,
            "exceptions_expired": 0,
            "reopened": 0,
            "notifications_created": 0,
        }

        due_soon_cutoff = now + timedelta(days=config["due_soon_days"])
        due_soon_backoff = IssueDeadlineService._backoff_cutoff(now, config["due_soon_days"])
        overdue_cutoff = IssueDeadlineService._backoff_cutoff(now, config["overdue_reminder_days"])
        escalation_cutoff = IssueDeadlineService._backoff_cutoff(now, config["escalation_reminder_days"])

        stmt = (
            select(Issue)
            .where(
                (Issue.status != IssueStatus.closed)
                | Issue.exceptions.any(IssueException.status == IssueExceptionStatus.approved)
            )
            .options(
                raiseload(Issue.department),
                raiseload(Issue.owner),
                raiseload(Issue.created_by),
                raiseload(Issue.links),
                selectinload(Issue.remediation_plan).raiseload(IssueRemediationPlan.owner),
                selectinload(Issue.exceptions).raiseload(IssueException.requested_by),
                selectinload(Issue.exceptions).raiseload(IssueException.approved_by),
            )
        )
        issues = list((await db.execute(stmt)).scalars().all())

        user_ids: set[int] = set()
        for issue in issues:
            if issue.owner_user_id:
                user_ids.add(issue.owner_user_id)
            if issue.remediation_plan and issue.remediation_plan.owner_user_id:
                user_ids.add(issue.remediation_plan.owner_user_id)
        users_by_id = await IssueDeadlineService._users_by_ids(db, user_ids)
        escalation_users = await IssueDeadlineService._escalation_recipients(db)

        async def process_issue(issue: Issue) -> dict[str, int]:
            return await IssueDeadlineService._process_issue_deadline(
                db,
                issue=issue,
                now=now,
                due_soon_cutoff=due_soon_cutoff,
                due_soon_backoff=due_soon_backoff,
                overdue_cutoff=overdue_cutoff,
                escalation_cutoff=escalation_cutoff,
                users_by_id=users_by_id,
                escalation_users=escalation_users,
            )

        return await run_deadline_items(
            db,
            items=issues,
            results=results,
            total_key="total_checked",
            item_label="Issue",
            item_id=lambda issue: issue.id,
            process_item=process_issue,
            logger=logger,
        )
