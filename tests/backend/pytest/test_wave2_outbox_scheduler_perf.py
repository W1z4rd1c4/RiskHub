"""Wave 2 Track B regressions: outbox, scheduler, deadlines, retention, DB pool/TZ, query perf & rate limits."""

from __future__ import annotations

import os
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apscheduler.triggers.cron import CronTrigger
from redis.asyncio import Redis
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core import scheduler_jobs, scheduler_runtime
from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.scheduler_locks import PostgresAdvisoryLockProvider, SchedulerLockProvider
from app.core.scheduler_registry import SCHEDULER_RUNTIME_JOB_NAME
from app.db.session import create_engine
from app.middleware.rate_limit import RateLimitMiddleware
from app.models import (
    ActivityLog,
    ApprovalActionType,
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
    Asset,
    Control,
    ControlExecution,
    Department,
    InstallationIdentity,
    Issue,
    IssueException,
    IssueLink,
    IssueRemediationPlan,
    IssueSeverity,
    KeyRiskIndicator,
    LocalAuthDelivery,
    LocalAuthGrant,
    LocalBootstrapTarget,
    Notification,
    OrphanedItem,
    OutboxEvent,
    Permission,
    Process,
    ProcessAssetLink,
    RefreshToken,
    Risk,
    RiskQuestionnaire,
    Role,
    RolePermission,
    SchedulerJobRun,
    User,
    Vendor,
    VendorContract,
    VendorRiskLink,
    VendorSubOutsourcing,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.control_execution import ExecutionResult
from app.models.global_config import ConfigDefaults, clear_config_cache
from app.models.issue import IssueExceptionStatus, IssueStatus
from app.models.kri_history import KRIValueHistory
from app.models.notification import NotificationType
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.models.user import AccessScope
from app.schemas.vendor import VendorTypeEnum
from app.services._dashboard_metrics.issues import build_issue_dashboard_metrics_bundle
from app.services._dashboard_metrics.lifecycle import build_dashboard_summary_metrics
from app.services._dashboard_metrics.periods import month_period_expr, week_period_expr
from app.services._deadline_execution import (
    DeadlineNotificationExecutionPlan,
    execute_deadline_notification_plan,
)
from app.services._deadline_execution.plans import has_recent_deadline_notification
from app.services._ict_register_lifecycle.asset_links import list_asset_process_links
from app.services._ict_register_lifecycle.derivation import (
    AssetDerivationInput,
    AssetVendorLinkInput,
    IctRegisterGraph,
    ProcessAssetLinkInput,
    ProcessDerivationInput,
    SubOutsourcingInput,
    VendorContractInput,
    VendorDerivationInput,
    derive_ict_register,
)
from app.services._ict_register_reference.parameters import ICT_WORKBOOK_PARAMETERS, IctWorkbookParameterSet
from app.services._identity_restore.checkpoint import capture_checkpoint
from app.services._monitoring_status import ControlMonitoringStatus, apply_control_monitoring_status_filter
from app.services._orphaned_items.reads import get_pending_orphans_with_details
from app.services._register_listings import (
    asset_filter_lookups,
    list_vendor_governance,
)
from app.services._vendor_links.workflow import list_vendor_linked_risks
from app.services.approval_queue_visibility import build_visible_pending_approvals_query
from app.services.issue_deadline_service import IssueDeadlineService
from app.services.kri_deadline_decisions import build_kri_reporting_notification_plan
from app.services.kri_deadline_service import KRIDeadlineService
from app.services.notification_visibility import (
    count_visible_unread_notifications,
    paginate_visible_notifications,
    visible_notification_clause,
)
from app.services.outbox.dispatcher import dispatch_pending_outbox_events
from app.services.outbox.errors import FatalOutboxError, RetryableOutboxError
from app.services.outbox.store import OUTBOX_MAX_ATTEMPTS, OUTBOX_RECLAIM_AFTER, OutboxService
from app.services.questionnaire_deadline_service import QuestionnaireDeadlineService
from app.services.risk_questionnaire_service import QUESTIONNAIRE_TEMPLATE_KEY, QUESTIONNAIRE_TEMPLATE_VERSION


def _sessionmaker(async_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)


class _SqlCounter:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.statements: list[str] = []

    def _listener(self, _conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        self.statements.append(statement)

    def __enter__(self) -> _SqlCounter:
        event.listen(self.engine, "before_cursor_execute", self._listener)
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        event.remove(self.engine, "before_cursor_execute", self._listener)


# ---------------------------------------------------------------------------
# C-A3-05: Empty outbox ticks do not flood scheduler_job_runs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_05_empty_outbox_tick_skips_scheduler_job_run_and_non_empty_records_one(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessionmaker = _sessionmaker(async_engine)

    processed_empty = await dispatch_pending_outbox_events(sessionmaker, lock_owner="w2-empty")
    assert processed_empty == 0

    async with sessionmaker() as read_db:
        empty_runs = list(
            (
                await read_db.execute(
                    select(SchedulerJobRun).where(SchedulerJobRun.job_name == "outbox_dispatch")
                )
            )
            .scalars()
            .all()
        )
    assert empty_runs == []

    event_row = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=10,
        idempotency_key=f"c-a3-05:{uuid4()}",
        payload={"approval_id": 10},
        status="pending",
        available_at=utc_now(),
    )
    db_session.add(event_row)
    await db_session.commit()

    async def no_op_handler(_db: AsyncSession, _payload) -> None:
        return None

    import app.services.outbox.dispatcher as dispatcher_module

    monkeypatch.setitem(dispatcher_module.OUTBOX_EVENT_HANDLERS, event_row.event_type, no_op_handler)

    processed = await dispatch_pending_outbox_events(sessionmaker, lock_owner="w2-non-empty")
    assert processed == 1

    async with sessionmaker() as read_db:
        runs = list(
            (
                await read_db.execute(
                    select(SchedulerJobRun).where(SchedulerJobRun.job_name == "outbox_dispatch")
                )
            )
            .scalars()
            .all()
        )
    assert len(runs) == 1
    assert runs[0].status == "succeeded"
    assert runs[0].result_json == {"events_processed": 1}


@pytest.mark.asyncio
async def test_c_a3_05_unhandled_claim_failure_records_failed_scheduler_job_run(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessionmaker = _sessionmaker(async_engine)

    async def fail_claim(*_args, **_kwargs):
        raise RuntimeError("claim phase failed")

    monkeypatch.setattr(OutboxService, "claim_batch", staticmethod(fail_claim))

    with pytest.raises(RuntimeError, match="claim phase failed"):
        await dispatch_pending_outbox_events(sessionmaker, lock_owner="w2-fail")

    async with sessionmaker() as read_db:
        runs = list(
            (
                await read_db.execute(
                    select(SchedulerJobRun).where(SchedulerJobRun.job_name == "outbox_dispatch")
                )
            )
            .scalars()
            .all()
        )
    assert len(runs) == 1
    assert runs[0].status == "failed"
    assert "claim phase failed" in (runs[0].error_message or "")


# ---------------------------------------------------------------------------
# C-A3-06: Stale poison-pill dead-lettering, lock_owner fencing, transient DB retry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_06_stale_exhausted_event_dead_lettered_not_reclaimed(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
) -> None:
    stale_time = utc_now() - OUTBOX_RECLAIM_AFTER - timedelta(minutes=2)
    poison = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=77,
        idempotency_key=f"c-a3-06-poison:{uuid4()}",
        payload={"approval_id": 77},
        status="processing",
        attempt_count=OUTBOX_MAX_ATTEMPTS,
        available_at=stale_time,
        locked_at=stale_time,
        locked_by="crashed-worker",
    )
    db_session.add(poison)
    await db_session.commit()
    poison_id = poison.id

    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="worker-2")
    assert processed == 0

    async with _sessionmaker(async_engine)() as read_db:
        refreshed = await read_db.get(OutboxEvent, poison_id)
        assert refreshed is not None
        assert refreshed.status == "dead_letter"
        assert refreshed.locked_by is None
        assert refreshed.attempt_count == OUTBOX_MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_c_a3_06_mark_transitions_fenced_by_lock_owner_and_rollback_on_stolen_lock(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = utc_now()
    event_row = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=88,
        idempotency_key=f"c-a3-06-fence:{uuid4()}",
        payload={"approval_id": 88},
        status="processing",
        attempt_count=1,
        available_at=now,
        locked_at=now,
        locked_by="worker-B",
    )
    db_session.add(event_row)
    await db_session.commit()
    event_id = event_row.id

    assert await OutboxService.mark_succeeded(db_session, event_id, lock_owner="worker-A") is False
    assert (
        await OutboxService.mark_retry(db_session, event_id, error_message="stale", lock_owner="worker-A")
        is False
    )
    assert (
        await OutboxService.mark_dead_letter(db_session, event_id, error_message="stale", lock_owner="worker-A")
        is False
    )
    await db_session.commit()

    refreshed = await db_session.get(OutboxEvent, event_id, populate_existing=True)
    assert refreshed is not None
    assert refreshed.status == "processing"
    assert refreshed.locked_by == "worker-B"

    # Simulate ownership stolen mid-handler during dispatch: handler side effect must roll back.
    pending = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=89,
        idempotency_key=f"c-a3-06-stolen:{uuid4()}",
        payload={"approval_id": 89},
        status="pending",
        available_at=now,
    )
    db_session.add(pending)
    await db_session.commit()
    stolen_id = pending.id

    async def stealing_handler(session: AsyncSession, _payload) -> None:
        session.add(
            Notification(
                user_id=test_user.id,
                type=NotificationType.APPROVAL_PENDING,
                title="Should roll back",
                message="Stale worker side effect",
                resource_type="approval",
                resource_id=89,
            )
        )
        # Reclaim row from another session to simulate lock timeout takeover.
        async with _sessionmaker(async_engine)() as other_session:
            async with other_session.begin():
                stolen_row = await other_session.get(OutboxEvent, stolen_id)
                assert stolen_row is not None
                stolen_row.locked_by = "worker-takeover"

    import app.services.outbox.dispatcher as dispatcher_module

    monkeypatch.setitem(dispatcher_module.OUTBOX_EVENT_HANDLERS, "approval.request_created", stealing_handler)

    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="worker-stale")
    assert processed == 0

    async with _sessionmaker(async_engine)() as verify_db:
        notifs = list(
            (
                await verify_db.execute(
                    select(Notification).where(
                        Notification.resource_type == "approval",
                        Notification.resource_id == 89,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert notifs == []
        row = await verify_db.get(OutboxEvent, stolen_id)
        assert row is not None
        assert row.status == "processing"
        assert row.locked_by == "worker-takeover"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc_factory", "expected_status"),
    [
        (lambda: InterfaceError("stmt", {}, ConnectionError("socket closed")), "pending"),
        (lambda: SQLAlchemyTimeoutError("pool timeout"), "pending"),
        (
            lambda: DBAPIError("stmt", {}, RuntimeError("dropped"), connection_invalidated=True),
            "pending",
        ),
        (lambda: IntegrityError("stmt", {}, Exception("unique violation")), "dead_letter"),
    ],
)
async def test_c_a3_06_transient_db_errors_retry_while_integrity_errors_dead_letter(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    exc_factory,
    expected_status: str,
) -> None:
    event_row = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=91,
        idempotency_key=f"c-a3-06-db-err:{uuid4()}",
        payload={"approval_id": 91},
        status="pending",
        available_at=utc_now(),
    )
    db_session.add(event_row)
    await db_session.commit()
    event_id = event_row.id

    async def failing_handler(_db: AsyncSession, _payload) -> None:
        raise exc_factory()

    import app.services.outbox.dispatcher as dispatcher_module

    monkeypatch.setitem(dispatcher_module.OUTBOX_EVENT_HANDLERS, "approval.request_created", failing_handler)

    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="worker-db-err")
    assert processed == 0

    async with _sessionmaker(async_engine)() as read_db:
        refreshed = await read_db.get(OutboxEvent, event_id)
        assert refreshed is not None
        assert refreshed.status == expected_status


# ---------------------------------------------------------------------------
# C-A3-11: Deadline jitter buffer, user-scoped dedupe, interval_weeks guard, inactive owner fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_11_jitter_buffer_and_user_scoped_deadline_dedupe(
    db_session: AsyncSession,
    test_user: User,
    test_user_cro: User,
) -> None:
    now = datetime(2026, 4, 24, 8, 0, 0, tzinfo=UTC)
    # Sent 7 days ago minus 10 seconds (early cron jitter); must NOT suppress weekly reminder.
    db_session.add(
        Notification(
            user_id=test_user.id,
            type=NotificationType.KRI_OVERDUE,
            title="Last week",
            message="Weekly overdue",
            resource_type="kri",
            resource_id=501,
            created_at=now - timedelta(days=7) + timedelta(seconds=10),
        )
    )
    # Sent 2 days ago to test_user; must suppress test_user, NOT reassigned test_user_cro.
    db_session.add(
        Notification(
            user_id=test_user.id,
            type=NotificationType.KRI_DUE_SOON,
            title="Old owner",
            message="Due soon",
            resource_type="kri",
            resource_id=502,
            created_at=now - timedelta(days=2),
        )
    )
    await db_session.commit()

    jitter_dup = await has_recent_deadline_notification(
        db_session,
        resource_type="kri",
        resource_id=501,
        notification_type=NotificationType.KRI_OVERDUE,
        lookback_days=7,
        now=now,
        user_id=test_user.id,
    )
    assert jitter_dup is False

    old_owner_dup = await has_recent_deadline_notification(
        db_session,
        resource_type="kri",
        resource_id=502,
        notification_type=NotificationType.KRI_DUE_SOON,
        lookback_days=7,
        now=now,
        user_id=test_user.id,
    )
    new_owner_dup = await has_recent_deadline_notification(
        db_session,
        resource_type="kri",
        resource_id=502,
        notification_type=NotificationType.KRI_DUE_SOON,
        lookback_days=7,
        now=now,
        user_id=test_user_cro.id,
    )
    assert old_owner_dup is True
    assert new_owner_dup is False


def test_c_a3_11_kri_reporting_plan_guards_zero_and_negative_interval_weeks() -> None:
    kri = KeyRiskIndicator(metric_name="Zero Interval KRI")
    period_end = date(2025, 1, 31)
    due = date(2025, 2, 15)
    for bad_interval in (0, -3):
        plan = build_kri_reporting_notification_plan(
            kri=kri,
            period_end=period_end,
            due=due,
            today=date(2025, 2, 22),
            config={
                "advance_reminder_days": 7,
                "reporting_grace_days": 15,
                "overdue_reminder_weeks": bad_interval,
            },
        )
        assert plan is not None
        assert plan.notification_type == NotificationType.KRI_OVERDUE


@pytest.mark.asyncio
async def test_c_a3_11_kri_deadline_falls_back_from_inactive_reporting_owner_to_active_risk_owner(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
) -> None:
    clear_config_cache()
    inactive_reporter = User(
        name="Inactive Reporter",
        email="inactive.reporter.w2@test.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=False,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add(inactive_reporter)
    await db_session.flush()

    risk = Risk(
        risk_id_code="W2-KRI-FALLBACK-001",
        name="Fallback Risk",
        process="Ops",
        description="Fallback risk",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    db_session.add(risk)
    await db_session.flush()

    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Fallback Reporting Owner KRI",
        description="Reporting owner deactivated",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        frequency="monthly",
        reporting_owner_id=inactive_reporter.id,
        last_period_end=date(2024, 12, 31),
    )
    db_session.add(kri)
    await db_session.commit()

    fixed_today = date(2025, 1, 24)
    fixed_now = datetime(2025, 1, 24, 9, 0, tzinfo=UTC)
    result = await KRIDeadlineService.check_kri_deadlines(db_session, today=fixed_today, now=fixed_now)
    assert result["due_soon"] >= 1

    notif = (
        await db_session.execute(
            select(Notification).where(
                Notification.user_id == test_user_cro.id,
                Notification.resource_type == "kri",
                Notification.resource_id == kri.id,
                Notification.type == NotificationType.KRI_DUE_SOON,
            )
        )
    ).scalar_one_or_none()
    assert notif is not None


# ---------------------------------------------------------------------------
# C-A3-12: Scheduler UTC triggers, liveness watchdog, Postgres AUTOCOMMIT advisory lock
# ---------------------------------------------------------------------------


def test_c_a3_12_scheduler_and_cron_triggers_pinned_to_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    assert scheduler_runtime.SchedulerRuntimeState().scheduler.timezone == UTC
    test_scheduler = AsyncIOScheduler(timezone=UTC)
    monkeypatch.setattr(scheduler_jobs, "scheduler", test_scheduler)
    scheduler_jobs.register_full_scheduler_jobs(
        Settings(secret_key="test-secret-key-32-chars-minimum-value", auth_mode="password")
    )
    cron_jobs = [job for job in test_scheduler.get_jobs() if isinstance(job.trigger, CronTrigger)]
    assert len(cron_jobs) >= 5
    for job in cron_jobs:
        assert job.trigger.timezone == UTC


@pytest.mark.asyncio
async def test_c_a3_12_liveness_watchdog_shuts_down_scheduler_on_lock_loss(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    class _DroppingLockProvider(SchedulerLockProvider):
        def __init__(self) -> None:
            super().__init__()
            self.alive = True

        async def verify_lock_alive(self) -> bool:
            if not self.alive:
                self.lock_acquired = False
            return self.alive

    test_scheduler = AsyncIOScheduler(timezone=UTC)
    provider = _DroppingLockProvider()
    monkeypatch.setattr(scheduler_runtime.runtime_state, "scheduler", test_scheduler)
    monkeypatch.setattr(scheduler_jobs, "scheduler", test_scheduler)
    monkeypatch.setattr(scheduler_runtime, "resolve_lock_provider", lambda: provider)
    monkeypatch.setattr(scheduler_runtime, "SCHEDULER_LOCK_WATCHDOG_INTERVAL_SECONDS", 60.0)
    monkeypatch.setenv("ENABLE_SCHEDULER", "true")
    scheduler_runtime.configure_scheduler(_sessionmaker(async_engine), async_engine)

    try:
        await scheduler_runtime.start_scheduler_async()
        assert test_scheduler.running is True
        assert await scheduler_runtime.verify_scheduler_lock_liveness() is True

        provider.alive = False
        assert await scheduler_runtime.verify_scheduler_lock_liveness() is False
        assert provider.lock_acquired is False
        assert test_scheduler.running is False
        assert scheduler_runtime.runtime_state.runtime_run_id is None
    finally:
        await scheduler_runtime.stop_scheduler_async()


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_c_a3_12_postgres_advisory_lock_uses_autocommit_and_verifies_liveness(
    async_engine: AsyncEngine,
) -> None:
    if async_engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL advisory lock test requires PostgreSQL")

    provider = PostgresAdvisoryLockProvider(async_engine)
    assert await provider.acquire() is True
    try:
        assert await provider.verify_lock_alive() is True
        assert provider._connection is not None
        lock_pid = (await provider._connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        async with async_engine.connect() as observer:
            state = (
                await observer.execute(
                    text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                    {"pid": lock_pid},
                )
            ).scalar_one()
        assert state != "idle in transaction"
    finally:
        await provider.release()

    assert await provider.verify_lock_alive() is False


# ---------------------------------------------------------------------------
# C-A3-18 + C-A4-08: Issue exception reopen guard + Issue query fan-out elimination
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_18_closed_issue_stays_closed_when_another_active_exception_exists(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
) -> None:
    now = utc_now().replace(microsecond=0)
    issue = Issue(
        title="Dual exception closed issue",
        severity="high",
        status=IssueStatus.closed,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
        opened_at=now - timedelta(days=30),
        closed_at=now - timedelta(days=5),
        due_at=now - timedelta(days=10),
    )
    db_session.add(issue)
    await db_session.flush()
    expired_ex = IssueException(
        id=101,
        issue_id=issue.id,
        status=IssueExceptionStatus.approved,
        reason="Expired grant",
        requested_by_id=test_user.id,
        approved_by_id=test_user.id,
        expires_at=now - timedelta(hours=2),
    )
    active_ex = IssueException(
        id=102,
        issue_id=issue.id,
        status=IssueExceptionStatus.approved,
        reason="Extended active grant",
        requested_by_id=test_user.id,
        approved_by_id=test_user.id,
        expires_at=now + timedelta(days=14),
    )
    db_session.add(
        IssueRemediationPlan(
            issue_id=issue.id,
            status="active",
            progress_percent=10,
            owner_user_id=test_user.id,
        )
    )
    await db_session.commit()
    await db_session.refresh(issue)
    # Test defense-in-depth guard directly even with uq_issue_exceptions_one_approved_per_issue in DB.
    issue.exceptions = [expired_ex, active_ex]

    expired_count, reopened = await IssueDeadlineService._expire_exceptions(db_session, issue, now)
    assert expired_count == 1
    assert reopened is False
    assert issue.status == IssueStatus.closed
    assert issue.closed_at is not None
    assert expired_ex.status == IssueExceptionStatus.expired
    assert active_ex.status == IssueExceptionStatus.approved


@pytest.mark.asyncio
async def test_c_a4_08_dashboard_and_deadline_issue_queries_avoid_closed_and_selectin_fanout(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    test_risk: Risk,
) -> None:
    now = utc_now().replace(microsecond=0)
    closed_issue = Issue(
        title="Historical closed issue",
        severity="low",
        status=IssueStatus.closed,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
        opened_at=now - timedelta(days=90),
        closed_at=now - timedelta(days=60),
    )
    open_issue = Issue(
        title="Active open issue",
        severity="high",
        status=IssueStatus.open,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
        opened_at=now - timedelta(days=2),
        due_at=now + timedelta(days=20),
    )
    db_session.add_all([closed_issue, open_issue])
    await db_session.flush()
    db_session.add(IssueLink(issue_id=open_issue.id, risk_id=test_risk.id))
    await db_session.commit()

    sync_engine = db_session.get_bind()
    with _SqlCounter(sync_engine) as counter:
        bundle = await build_issue_dashboard_metrics_bundle(
            db=db_session,
            current_user=test_user,
            department_id=test_department.id,
        )
    assert bundle.summary.open_issues == 1
    assert len(counter.statements) <= 3
    assert all("issue_links" not in stmt.lower() for stmt in counter.statements)

    with _SqlCounter(sync_engine) as deadline_counter:
        deadline_result = await IssueDeadlineService.check_issue_deadlines(db_session, now=now)
    assert deadline_result["total_checked"] == 1
    assert all("issue_links" not in stmt.lower() for stmt in deadline_counter.statements)


# ---------------------------------------------------------------------------
# C-A4-07 + C-A4-14: DB pool/timeouts + UTC PG server_settings + ISO week parity
# ---------------------------------------------------------------------------


def test_c_a4_07_settings_and_create_engine_configure_postgres_pool_and_utc_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = Settings(_env_file=None, secret_key="test-secret-key-32-chars-minimum-value")
    assert defaults.db_pool_size == 5
    assert defaults.db_max_overflow == 5
    assert 5 * (defaults.db_pool_size + defaults.db_max_overflow) <= 100

    captured: dict[str, object] = {}

    def fake_create_async_engine(url: str, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return SimpleNamespace(url=url, kwargs=kwargs)

    import app.db.session as session_module

    monkeypatch.setattr(session_module, "create_async_engine", fake_create_async_engine)

    pg_settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-32-chars-minimum-value",
        database_url="postgresql+asyncpg://riskhub:pass@localhost:5432/riskhub",
        db_pool_size=4,
        db_max_overflow=6,
        db_pool_timeout=20,
        db_command_timeout=25,
        db_statement_timeout_ms=15000,
        db_lock_timeout_ms=5000,
        db_idle_in_transaction_session_timeout_ms=45000,
    )
    create_engine(pg_settings)
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["pool_size"] == 4
    assert kwargs["max_overflow"] == 6
    assert kwargs["pool_timeout"] == 20
    connect_args = kwargs["connect_args"]
    assert connect_args["command_timeout"] == 25
    assert connect_args["server_settings"] == {
        "timezone": "UTC",
        "statement_timeout": "15000",
        "lock_timeout": "5000",
        "idle_in_transaction_session_timeout": "45000",
    }

    sqlite_settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-32-chars-minimum-value",
        database_url="sqlite+aiosqlite:///:memory:",
    )
    create_engine(sqlite_settings)
    sqlite_kwargs = captured["kwargs"]
    assert isinstance(sqlite_kwargs, dict)
    assert "pool_size" not in sqlite_kwargs
    assert "connect_args" not in sqlite_kwargs


@pytest.mark.asyncio
async def test_c_a4_14_period_expressions_iso_week_sqlite_and_utc_postgres_sql(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
) -> None:
    test_dates = [
        (datetime(2023, 1, 1, 0, 30, tzinfo=UTC), "2022-W52", "2023-01"),
        (datetime(2024, 12, 31, 23, 30, tzinfo=UTC), "2025-W01", "2024-12"),
        (datetime(2026, 1, 1, 0, 15, tzinfo=UTC), "2026-W01", "2026-01"),
    ]
    for idx, (ts, _, _) in enumerate(test_dates):
        db_session.add(
            Issue(
                title=f"Period Issue {idx}",
                severity="low",
                status=IssueStatus.open,
                source_type="manual",
                department_id=test_department.id,
                owner_user_id=test_user.id,
                created_by_id=test_user.id,
                opened_at=ts,
            )
        )
    await db_session.commit()

    week_expr = week_period_expr(db_session, Issue.opened_at)
    month_expr = month_period_expr(db_session, Issue.opened_at)
    rows = (
        await db_session.execute(
            select(Issue.title, week_expr, month_expr)
            .where(Issue.title.like("Period Issue %"))
            .order_by(Issue.title)
        )
    ).all()
    assert [(w, m) for _, w, m in rows] == [(w, m) for _, w, m in test_dates]

    # Verify Postgres expression compiles with explicit AT TIME ZONE 'UTC'.
    from sqlalchemy.dialects import postgresql

    fake_pg_db = SimpleNamespace(bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    pg_week_sql = str(
        week_period_expr(fake_pg_db, Issue.opened_at).compile(  # type: ignore[arg-type]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    pg_month_sql = str(
        month_period_expr(fake_pg_db, Issue.opened_at).compile(  # type: ignore[arg-type]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "AT TIME ZONE 'UTC'" in pg_week_sql
    assert "AT TIME ZONE 'UTC'" in pg_month_sql


# ---------------------------------------------------------------------------
# C-A4-09: ICT derivation indexing, asset lookup scoping, vendor listing & dept detail
# ---------------------------------------------------------------------------


def test_c_a4_09_derivation_preindexed_transitive_and_sub_outsourcing_accuracy() -> None:
    graph = IctRegisterGraph(
        processes=(
            ProcessDerivationInput(id=1, l1_process="Payments", preliminary_criticality="Kritická"),
            ProcessDerivationInput(id=2, l1_process="Reporting", preliminary_criticality="Nízká"),
        ),
        assets=(
            AssetDerivationInput(id=10, name="Core Ledger"),
            AssetDerivationInput(id=11, name="BI Warehouse"),
        ),
        process_asset_links=(
            ProcessAssetLinkInput(process_id=1, asset_id=10, is_primary=True),
            ProcessAssetLinkInput(process_id=2, asset_id=11, is_primary=True),
        ),
        asset_asset_links=(),
        asset_vendor_links=(
            AssetVendorLinkInput(asset_id=10, vendor_id=100, vendor_name="Cloud Prime"),
            AssetVendorLinkInput(asset_id=11, vendor_id=101, vendor_name="BI Vendor"),
        ),
        process_vendor_links=(),
        vendors=(
            VendorDerivationInput(id=100, name="Cloud Prime"),
            VendorDerivationInput(id=101, name="BI Vendor"),
            VendorDerivationInput(id=102, name="Tier-2 Sub"),
        ),
        contracts=(VendorContractInput(id=500, vendor_id=100, contract_reference="C-100"),),
        sub_outsourcing=(
            SubOutsourcingInput(
                id=900,
                vendor_id=100,
                contract_id=500,
                predecessor_id=None,
                sub_provider_name="Tier-2 Sub",
                sub_provider_vendor_id=102,
            ),
            SubOutsourcingInput(
                id=901,
                vendor_id=100,
                contract_id=500,
                predecessor_id=900,
                sub_provider_name="Tier-3 Sub",
                sub_provider_vendor_id=None,
            ),
        ),
    )
    default_params = IctWorkbookParameterSet(
        version="default",
        values={p.name: p.default for p in ICT_WORKBOOK_PARAMETERS},
    )
    derived = derive_ict_register(graph, default_params)
    assert len(derived.processes[1].transitive_vendor_links) == 1
    assert derived.processes[1].transitive_vendor_links[0].vendor_id == 100
    assert derived.vendors[100].direct_sub_provider_count == 1
    assert derived.vendors[100].direct_sub_provider_names == ("Tier-2 Sub",)
    assert derived.vendors[102].direct_sub_provider_count == 1
    assert derived.vendors[102].direct_sub_provider_names == ("Tier-3 Sub",)


@pytest.mark.asyncio
async def test_c_a4_09_asset_filter_lookups_skips_unrelated_link_domains(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    db_session.add(
        Asset(
            name="Lookup Asset",
            owning_department_id=test_department.id,
            business_owner_user_id=test_user_cro.id,
            ict_owner_user_id=test_user_cro.id,
        )
    )
    await db_session.commit()

    sync_engine = db_session.get_bind()
    with _SqlCounter(sync_engine) as dept_counter:
        options = await asset_filter_lookups(
            db_session,
            current_user=test_user_cro,
            kind="departments",
            search=None,
            selected_ids=(),
            limit=20,
        )
    assert any(opt.id == test_department.id for opt in options)
    joined_dept_sql = "\n".join(dept_counter.statements).lower()
    for link_table in ("process_asset_links", "asset_asset_links", "asset_vendor_links", "risk_asset_links"):
        assert link_table not in joined_dept_sql

    with _SqlCounter(sync_engine) as vendor_counter:
        await asset_filter_lookups(
            db_session,
            current_user=test_user_cro,
            kind="vendors",
            search=None,
            selected_ids=(),
            limit=20,
        )
    joined_vendor_sql = "\n".join(vendor_counter.statements).lower()
    assert "asset_vendor_links" in joined_vendor_sql
    assert "process_asset_links" not in joined_vendor_sql
    assert "risk_asset_links" not in joined_vendor_sql


@pytest.mark.asyncio
async def test_c_a4_09_list_vendor_governance_reuses_graph_and_loaded_vendors(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    from app.services._collection_contracts import CollectionQuery

    vendor = Vendor(
        name="Graph Reuse Vendor",
        process="Core Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
        risk_score_1_5=4,
    )
    db_session.add(vendor)
    await db_session.flush()
    contract = VendorContract(
        vendor_id=vendor.id,
        contract_reference="W2-ROI-1",
        roi_scope="Ano",
    )
    db_session.add(contract)
    await db_session.flush()
    db_session.add(
        VendorSubOutsourcing(
            vendor_id=vendor.id,
            contract_id=contract.id,
            sub_provider_name="Sub Provider",
        )
    )
    await db_session.commit()

    sync_engine = db_session.get_bind()
    with _SqlCounter(sync_engine) as counter:
        response = await list_vendor_governance(
            db=db_session,
            current_user=test_user_cro,
            collection_query=CollectionQuery(limit=20),
            has_roi_contract=True,
            has_sub_outsourcing=True,
            sort_by="tier",
        )
    assert response.total == 1
    assert response.items[0].id == vendor.id
    # Vendors table must not run a 3rd pagination/CASE re-query (at most candidates + serializer lookup).
    vendor_selects = [stmt for stmt in counter.statements if "FROM vendors" in stmt]
    assert len(vendor_selects) <= 2
    assert all("CASE" not in stmt.upper() for stmt in vendor_selects)
    # VendorContract and VendorSubOutsourcing should each be queried only once (by ICT graph loader).
    contract_selects = [stmt for stmt in counter.statements if "FROM vendor_contracts" in stmt]
    sub_selects = [stmt for stmt in counter.statements if "FROM vendor_sub_outsourcing" in stmt]
    assert len(contract_selects) == 1
    assert len(sub_selects) == 1


@pytest.mark.asyncio
async def test_c_a4_09_department_detail_skips_unpermitted_queries_and_shares_ict_graph(
    db_session: AsyncSession,
    client_factory,
    test_department: Department,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) Minimal permission caller (departments:read only) must skip all withheld domain queries.
    role = Role(name="dept_only_w2", display_name="Dept Only")
    perm = (
        await db_session.execute(
            select(Permission).where(Permission.resource == "departments", Permission.action == "read")
        )
    ).scalar_one_or_none()
    if perm is None:
        perm = Permission(resource="departments", action="read")
        db_session.add(perm)
    db_session.add(role)
    await db_session.flush()
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    dept_only_user = User(
        name="Dept Only User",
        email="dept.only.w2@test.com",
        role_id=role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(dept_only_user)
    await db_session.commit()
    dept_only_user = (
        await db_session.execute(
            select(User)
            .where(User.id == dept_only_user.id)
            .options(
                selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
                selectinload(User.department),
            )
        )
    ).scalar_one()

    sync_engine = db_session.get_bind()
    async with client_factory(user=dept_only_user) as client:
        with _SqlCounter(sync_engine) as minimal_counter:
            resp = await client.get(f"/api/v1/departments/{test_department.id}")
    assert resp.status_code == 200, resp.text
    minimal_sql = "\n".join(minimal_counter.statements).lower()
    for withheld_table in ("from risks", "from controls", "from key_risk_indicators", "from issues", "from vendors"):
        assert withheld_table not in minimal_sql

    # 2) Full-permission caller shares ONE load_ict_register_graph across process/asset/vendor AND 1 KRI GROUP BY.
    db_session.add_all(
        [
            Process(
                f_code="W2-P1",
                l0_area="Core",
                l1_process="Proc",
                owning_department_id=test_department.id,
                process_owner_user_id=test_user_cro.id,
            ),
            Asset(
                name="W2 Asset",
                owning_department_id=test_department.id,
                business_owner_user_id=test_user_cro.id,
                ict_owner_user_id=test_user_cro.id,
            ),
            Vendor(
                name="W2 Vendor",
                process="Core Operations",
                department_id=test_department.id,
                outsourcing_owner_user_id=test_user_cro.id,
                dora_relevant=True,
            ),
        ]
    )
    await db_session.commit()

    from app.api.v1.endpoints.departments import _register_counts

    graph_calls = 0
    original_loader = _register_counts.load_ict_register_graph

    async def counting_loader(*args, **kwargs):
        nonlocal graph_calls
        graph_calls += 1
        return await original_loader(*args, **kwargs)

    monkeypatch.setattr(_register_counts, "load_ict_register_graph", counting_loader)

    async with client_factory(user=test_user_cro) as client:
        with _SqlCounter(sync_engine) as full_counter:
            full_resp = await client.get(f"/api/v1/departments/{test_department.id}")
    assert full_resp.status_code == 200, full_resp.text
    body = full_resp.json()
    assert body["process_count"] >= 1
    assert body["asset_count"] >= 1
    assert body["vendor_count"] >= 1
    assert body["dora_vendor_count"] >= 1
    assert graph_calls == 1
    kri_selects = [stmt for stmt in full_counter.statements if "FROM key_risk_indicators" in stmt]
    assert len(kri_selects) == 1


# ---------------------------------------------------------------------------
# C-A4-10, C-A4-12, C-A4-18: Notification short-circuit, expiry, retention, checkpoint, LIKE escape
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a4_10_and_c_a4_12_notification_short_circuit_and_expiry_filtering(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    now = utc_now()
    db_session.add_all(
        [
            Notification(
                user_id=test_user.id,
                type=NotificationType.KRI_OVERDUE,
                title="Active notif",
                message="Still active",
                is_read=False,
                expires_at=now + timedelta(days=5),
            ),
            Notification(
                user_id=test_user.id,
                type=NotificationType.KRI_OVERDUE,
                title="Expired notif",
                message="Should be hidden",
                is_read=False,
                expires_at=now - timedelta(minutes=5),
            ),
        ]
    )
    await db_session.commit()

    sync_engine = db_session.get_bind()
    with _SqlCounter(sync_engine) as counter:
        unread = await count_visible_unread_notifications(db_session, test_user)
    assert unread == 1
    joined_sql = "\n".join(counter.statements).lower()
    assert "governed_mutation_proposals" not in joined_sql
    assert "approval_scenarios" not in joined_sql

    items, total, unread_count = await paginate_visible_notifications(
        db_session,
        test_user,
        skip=0,
        limit=20,
        unread_only=False,
    )
    assert total == 1
    assert unread_count == 1
    assert [item.title for item in items] == ["Active notif"]


@pytest.mark.asyncio
async def test_c_a4_12_operational_retention_cleanup_prunes_aged_rows_safely(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    now = utc_now().replace(microsecond=0)
    old_40d = now - timedelta(days=40)
    old_20d = now - timedelta(days=20)
    recent_2d = now - timedelta(days=2)

    installation = InstallationIdentity(
        installation_id="inst-retention-test",
        auth_mode="password",
        established_at=old_40d,
        establishment_source="test",
    )
    db_session.add(installation)
    await db_session.flush()

    old_grant = LocalAuthGrant(
        user_id=test_user.id,
        installation_id=installation.installation_id,
        purpose="invitation",
        secret_hash="h" * 64,
        token_version=0,
        issued_at=old_40d,
        expires_at=old_40d,
    )
    recent_grant = LocalAuthGrant(
        user_id=test_user.id,
        installation_id=installation.installation_id,
        purpose="invitation",
        secret_hash="g" * 64,
        token_version=0,
        issued_at=recent_2d,
        expires_at=now + timedelta(days=2),
    )
    db_session.add_all([old_grant, recent_grant])
    await db_session.flush()

    db_session.add_all(
        [
            SchedulerJobRun(
                job_name="kri_deadline_check",
                run_id="old-run",
                status="succeeded",
                trigger_type="scheduled",
                instance_id="inst-1",
                started_at=old_40d,
                finished_at=old_40d,
            ),
            SchedulerJobRun(
                job_name=SCHEDULER_RUNTIME_JOB_NAME,
                run_id="active-runtime",
                status="running",
                trigger_type="startup",
                instance_id="inst-1",
                started_at=old_40d,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=1,
                idempotency_key=f"ret-old-ok:{uuid4()}",
                payload={"approval_id": 1},
                status="succeeded",
                created_at=old_20d,
                processed_at=old_20d,
                available_at=old_20d,
            ),
            OutboxEvent(
                event_type="approval.request_created",
                aggregate_type="approval_request",
                aggregate_id=2,
                idempotency_key=f"ret-old-dlq:{uuid4()}",
                payload={"approval_id": 2},
                status="dead_letter",
                created_at=old_40d,
                processed_at=old_40d,
                available_at=old_40d,
            ),
            RefreshToken(
                user_id=test_user.id,
                jti=f"old-rt-{uuid4().hex[:16]}",
                issued_at=old_40d,
                expires_at=old_40d,
            ),
            RefreshToken(
                user_id=test_user.id,
                jti=f"active-rt-{uuid4().hex[:16]}",
                issued_at=recent_2d,
                expires_at=now + timedelta(days=7),
            ),
            Notification(
                user_id=test_user.id,
                type=NotificationType.KRI_OVERDUE,
                title="Old expired notif",
                message="Prune me",
                created_at=old_40d,
                expires_at=old_40d,
            ),
            Notification(
                user_id=test_user.id,
                type=NotificationType.KRI_OVERDUE,
                title="No expiry notif",
                message="Keep me",
                created_at=old_40d,
                expires_at=None,
            ),
            LocalAuthDelivery(
                user_id=test_user.id,
                installation_id=installation.installation_id,
                grant_id=old_grant.id,
                key_id="k1",
                status="sent",
                created_at=old_40d,
                expires_at=old_40d,
            ),
        ]
    )
    await db_session.commit()

    counts = await scheduler_jobs.operational_retention_cleanup(db_session, now=now, batch_size=10)
    assert counts == {
        "scheduler_job_runs": 1,
        "outbox_events": 1,
        "refresh_tokens": 1,
        "notifications": 1,
        "local_auth_deliveries": 1,
        "local_auth_grants": 1,
    }

    # Active runtime row, dead-letter outbox, active refresh token, non-expiring notif, and recent grant remain.
    remaining_runs = list((await db_session.execute(select(SchedulerJobRun))).scalars().all())
    assert [r.run_id for r in remaining_runs] == ["active-runtime"]
    remaining_outbox = list((await db_session.execute(select(OutboxEvent))).scalars().all())
    assert [e.status for e in remaining_outbox] == ["dead_letter"]
    remaining_grants = list((await db_session.execute(select(LocalAuthGrant))).scalars().all())
    assert [g.id for g in remaining_grants] == [recent_grant.id]


@pytest.mark.asyncio
async def test_c_a4_12_capture_checkpoint_projects_six_activity_log_columns_only(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    now = utc_now()
    db_session.add(
        InstallationIdentity(
            installation_id=str(uuid4()),
            auth_mode="microsoft_sso",
            tenant_id="00000000-0000-0000-0000-000000000000",
            established_at=now,
            establishment_source="test",
        )
    )
    db_session.add(
        ActivityLog(
            actor_id=test_user.id,
            actor_name=test_user.name,
            action=ActivityAction.CREATE,
            entity_type=ActivityEntityType.RISK,
            entity_id=123,
            entity_name="Checkpoint Risk",
            description="Heavy description payload",
            changes={"secret": {"old": 1, "new": 2}},
        )
    )
    await db_session.commit()

    settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-32-chars-minimum-value",
        auth_mode="microsoft_sso",
        entra_tenant_id="00000000-0000-0000-0000-000000000000",
        entra_client_id="11111111-1111-1111-1111-111111111111",
        entra_client_secret="test-entra-client-secret",
    )
    sync_engine = db_session.get_bind()
    with _SqlCounter(sync_engine) as counter:
        checkpoint = await capture_checkpoint(
            db_session,
            settings,
            source="unit-test",
            evidence_key=b"k" * 32,
        )
    assert len(checkpoint.audit_references) == 1
    assert checkpoint.audit_references[0]["entity_id"] == 123
    activity_queries = [stmt for stmt in counter.statements if "FROM activity_logs" in stmt]
    assert len(activity_queries) == 1
    assert "changes" not in activity_queries[0].lower()
    assert "description" not in activity_queries[0].lower()


@pytest.mark.asyncio
async def test_c_a4_18_like_wildcard_role_name_cannot_match_cro_approvals_or_notifications(
    db_session: AsyncSession,
    test_department: Department,
    test_risk: Risk,
    test_user_approval_requester: User,
) -> None:
    wildcard_role = Role(name="c_o", display_name="Wildcard Role")
    db_session.add(wildcard_role)
    await db_session.flush()
    wildcard_user = User(
        name="Wildcard User",
        email="wildcard.c_o@test.com",
        role_id=wildcard_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add(wildcard_user)
    await db_session.flush()

    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=test_risk.id,
        resource_name=test_risk.name,
        requested_by_id=test_user_approval_requester.id,
        reason="CRO-only approval",
        action_type=ApprovalActionType.EDIT,
        pending_changes={"name": {"old": test_risk.name, "new": "Changed"}},
        status=ApprovalStatus.PENDING,
        scenario_approver_roles=["cro"],
    )
    db_session.add(approval)
    await db_session.flush()
    db_session.add(
        Notification(
            user_id=wildcard_user.id,
            type=NotificationType.APPROVAL_PENDING,
            title="CRO approval",
            message="Should not leak via LIKE underscore",
            resource_type="approval",
            resource_id=approval.id,
            is_read=False,
        )
    )
    await db_session.commit()

    wildcard_user = (
        await db_session.execute(
            select(User)
            .where(User.id == wildcard_user.id)
            .options(
                selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
                selectinload(User.department),
            )
        )
    ).scalar_one()

    queue_query = await build_visible_pending_approvals_query(db_session, current_user=wildcard_user)
    visible_approvals = list((await db_session.execute(queue_query)).scalars().all())
    assert [a.id for a in visible_approvals] == []

    notif_clause = await visible_notification_clause(db_session, wildcard_user)
    visible_notifs = list((await db_session.execute(select(Notification).where(notif_clause))).scalars().all())
    assert visible_notifs == []


# ---------------------------------------------------------------------------
# C-A4-11: N+1 elimination & query consolidation across orphans, roles, dashboard, links, questionnaires
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a4_11_orphaned_items_roles_dashboard_links_and_questionnaires_avoid_n_plus_1(
    db_session: AsyncSession,
    client_factory,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    # Seed 5 risks, 5 orphans, 5 vendor-risk links, 5 processes+links, 5 questionnaires.
    vendor = Vendor(
        name="Batch Links Vendor",
        process="Core Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
        risk_score_1_5=5,
    )
    asset = Asset(
        name="Batch Links Asset",
        owning_department_id=test_department.id,
        business_owner_user_id=test_user_cro.id,
        ict_owner_user_id=test_user_cro.id,
    )
    db_session.add_all([vendor, asset])
    await db_session.flush()

    risks: list[Risk] = []
    for i in range(5):
        risk = Risk(
            risk_id_code=f"W2-BATCH-R-{i}",
            name=f"Batch Risk {i}",
            process="Ops",
            description="Batch",
            category="Operational",
            department_id=test_department.id,
            owner_id=test_user_employee.id,
            risk_type="operational",
            gross_probability=4,
            gross_impact=4,
            net_probability=4,
            net_impact=4,
            net_score=16,
            status="active",
        )
        proc = Process(
            f_code=f"W2-BATCH-P-{i}",
            l0_area="Core",
            l1_process=f"Batch Proc {i}",
            owning_department_id=test_department.id,
            process_owner_user_id=test_user_cro.id,
        )
        ctrl = Control(
            name=f"Batch Control {i}",
            description="Desc",
            department_id=test_department.id,
            control_owner_id=test_user_cro.id,
            status="active",
            control_form="manual",
            frequency="monthly",
        )
        db_session.add_all([risk, proc, ctrl])
        await db_session.flush()
        risks.append(risk)
        db_session.add_all(
            [
                OrphanedItem(
                    item_type="risk",
                    item_id=risk.id,
                    previous_owner_id=test_user_employee.id,
                    status="pending",
                ),
                VendorRiskLink(vendor_id=vendor.id, risk_id=risk.id),
                ProcessAssetLink(process_id=proc.id, asset_id=asset.id, is_primary=(i == 0)),
                RiskQuestionnaire(
                    risk_id=risk.id,
                    assigned_to_user_id=test_user_employee.id,
                    sent_by_user_id=test_user_cro.id,
                    status=RiskQuestionnaireStatus.sent,
                    template_key=QUESTIONNAIRE_TEMPLATE_KEY,
                    template_version=QUESTIONNAIRE_TEMPLATE_VERSION,
                    sent_at=utc_now(),
                    due_at=utc_now() + timedelta(days=7),
                ),
            ]
        )
    await db_session.commit()

    sync_engine = db_session.get_bind()

    # 1) Orphaned items batch load
    with _SqlCounter(sync_engine) as orphan_counter:
        orphan_rows = await get_pending_orphans_with_details(
            db_session,
            item_type="risk",
            current_user=test_user_cro,
        )
    assert len(orphan_rows) == 5
    risk_selects = [stmt for stmt in orphan_counter.statements if "FROM risks" in stmt]
    assert len(risk_selects) == 1

    # 2) Roles list grouped count instead of selectinload(Role.users)
    async with client_factory(user=test_user_cro) as client:
        with _SqlCounter(sync_engine) as roles_counter:
            roles_resp = await client.get("/api/v1/riskhub/roles")
    assert roles_resp.status_code == 200, roles_resp.text
    user_queries = [stmt for stmt in roles_counter.statements if "FROM users" in stmt]
    assert any("GROUP BY" in stmt.upper() and "COUNT(" in stmt.upper() for stmt in user_queries)

    # 3) Dashboard summary grouped queries (<= 10 queries total)
    with _SqlCounter(sync_engine) as dash_counter:
        summary = await build_dashboard_summary_metrics(
            db=db_session,
            current_user=test_user_cro,
            department_id=test_department.id,
            control_status=None,
            control_form=None,
            risk_level=None,
            include_archived=False,
        )
    assert summary.total_controls >= 5
    assert summary.total_risks >= 5
    assert summary.total_vendors >= 1
    assert len(dash_counter.statements) <= 10

    # 4) Vendor linked risks batch visibility
    with _SqlCounter(sync_engine) as vendor_links_counter:
        linked_risks = await list_vendor_linked_risks(
            db_session,
            vendor_id=vendor.id,
            current_user=test_user_cro,
        )
    assert len(linked_risks) == 5
    assert len(vendor_links_counter.statements) <= 5

    # 5) ICT asset-process links batch load
    with _SqlCounter(sync_engine) as asset_links_counter:
        linked_procs = await list_asset_process_links(
            db_session,
            asset_id=asset.id,
            current_user=test_user_cro,
        )
    assert len(linked_procs) == 5
    process_selects = [stmt for stmt in asset_links_counter.statements if "FROM processes" in stmt]
    assert len(process_selects) == 1

    # 6) Questionnaires inbox batch visibility
    async with client_factory(user=test_user_employee) as emp_client:
        with _SqlCounter(sync_engine) as inbox_counter:
            inbox_resp = await emp_client.get("/api/v1/questionnaires/inbox")
    assert inbox_resp.status_code == 200, inbox_resp.text
    assert len(inbox_resp.json()) == 5
    inbox_risk_selects = [stmt for stmt in inbox_counter.statements if "FROM risks" in stmt]
    assert len(inbox_risk_selects) <= 2


# ---------------------------------------------------------------------------
# C-A4-20: Atomic 2-bucket rate limiting (in-memory + live Redis EVALSHA)
# ---------------------------------------------------------------------------


def _build_rl_request(*, app, path: str, peer_ip: str = "198.51.100.77") -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": [],
        "client": (peer_ip, 54321),
        "server": ("testserver", 80),
        "app": app,
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_c_a4_20_in_memory_rate_limit_429_does_not_burn_aggregate_quota() -> None:
    settings = Settings(debug=True, secret_key="test-secret-key-32-chars-minimum-value")
    app = SimpleNamespace(state=SimpleNamespace(redis=None, settings=settings))
    middleware = RateLimitMiddleware(
        app,
        enabled=True,
        limits={"/api/v1/reports": (1, 60), "default": (2, 60)},
    )

    async def call_next(_request):
        return JSONResponse({"ok": True})

    r1 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/reports/risks/export"), call_next)
    r2 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/reports/risks/export"), call_next)
    r3 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/health"), call_next)
    r4 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/health"), call_next)

    assert [r1.status_code, r2.status_code, r3.status_code, r4.status_code] == [200, 429, 200, 429]


@pytest.mark.asyncio
async def test_c_a4_20_redis_atomic_lua_evalsha_does_not_burn_aggregate_quota() -> None:
    redis_url = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/0")
    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        await redis.ping()
    except Exception:
        await redis.aclose()
        pytest.skip("Local Redis unavailable")

    prefix = f"riskhub:w2-rl-test:{time.monotonic_ns()}"
    try:
        settings = Settings(debug=False, secret_key="test-secret-key-32-chars-minimum-value")
        app = SimpleNamespace(state=SimpleNamespace(redis=redis, settings=settings))
        middleware = RateLimitMiddleware(
            app,
            enabled=True,
            limits={"/api/v1/reports": (1, 60), "default": (2, 60)},
            redis_key_prefix=prefix,
        )

        async def call_next(_request):
            return JSONResponse({"ok": True})

        r1 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/reports/risks/export"), call_next)
        r2 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/reports/risks/export"), call_next)
        # Bucket #2 (reports) returned 429, so aggregate quota must still have 1 remaining slot!
        r3 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/health"), call_next)
        r4 = await middleware.dispatch(_build_rl_request(app=app, path="/api/v1/health"), call_next)

        assert [r1.status_code, r2.status_code, r3.status_code, r4.status_code] == [200, 429, 200, 429]
        # Verify script was registered and cached (EVALSHA path).
        assert redis in middleware._redis_backend._registered_scripts
    finally:
        keys = [key async for key in redis.scan_iter(f"{prefix}:*")]
        if keys:
            await redis.delete(*keys)
        await redis.aclose()


# ---------------------------------------------------------------------------
# Wave 2 Fix Pass 1 Track B regressions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a4_08_escalation_recipients_exists_predicate_deduplicates_without_distinct(
    db_session: AsyncSession,
    test_role_risk_manager: Role,
    test_user_risk_manager: User,
) -> None:
    for resource, action in (("issues", "read"), ("issues", "*")):
        perm = (
            await db_session.execute(
                select(Permission).where(Permission.resource == resource, Permission.action == action)
            )
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(resource=resource, action=action, description=f"{resource}:{action}")
            db_session.add(perm)
            await db_session.flush()
        link = (
            await db_session.execute(
                select(RolePermission).where(
                    RolePermission.role_id == test_role_risk_manager.id,
                    RolePermission.permission_id == perm.id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            db_session.add(RolePermission(role_id=test_role_risk_manager.id, permission_id=perm.id))
    await db_session.commit()

    sync_engine = db_session.get_bind()
    with _SqlCounter(sync_engine) as counter:
        recipients = await IssueDeadlineService._escalation_recipients(db_session)

    matching_ids = [user.id for user in recipients if user.id == test_user_risk_manager.id]
    assert matching_ids == [test_user_risk_manager.id]
    user_selects = [stmt for stmt in counter.statements if "FROM users" in stmt]
    assert user_selects
    assert all("SELECT DISTINCT" not in stmt.upper() for stmt in user_selects)


@pytest.mark.asyncio
async def test_c_a4_09_list_vendor_governance_excludes_archived_roi_contract_after_expunge_all(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    from app.services._collection_contracts import CollectionQuery

    cro_id = test_user_cro.id
    archived_roi_vendor = Vendor(
        name="Archived ROI Vendor",
        process="Core Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=cro_id,
        vendor_type=VendorTypeEnum.partner.value,
        risk_score_1_5=3,
    )
    ict_vendor = Vendor(
        name="ICT Enum Sort Vendor",
        process="Core Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=cro_id,
        vendor_type=VendorTypeEnum.ict.value,
        risk_score_1_5=3,
    )
    db_session.add_all([archived_roi_vendor, ict_vendor])
    await db_session.flush()
    db_session.add(
        VendorContract(
            vendor_id=archived_roi_vendor.id,
            contract_reference="W2-ARCHIVED-ROI-1",
            roi_scope="Ano",
            is_archived=True,
        )
    )
    await db_session.commit()

    # Evict all ORM instances from db.identity_map so archived filtering cannot rely on weakrefs.
    db_session.expunge_all()
    cro = (
        await db_session.execute(
            select(User)
            .where(User.id == cro_id)
            .options(
                selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
                selectinload(User.department),
            )
        )
    ).scalar_one()

    roi_response = await list_vendor_governance(
        db=db_session,
        current_user=cro,
        collection_query=CollectionQuery(limit=20),
        has_roi_contract=True,
    )
    assert roi_response.total == 0
    assert roi_response.items == []

    # Verify Enum sorting extracts .value (ict < partner) cleanly.
    sorted_response = await list_vendor_governance(
        db=db_session,
        current_user=cro,
        collection_query=CollectionQuery(limit=20),
        sort_by="vendor_type",
        sort_order="asc",
    )
    assert [item.vendor_type for item in sorted_response.items] == [
        VendorTypeEnum.ict,
        VendorTypeEnum.partner,
    ]


@pytest.mark.asyncio
async def test_c_a4_12_operational_retention_cleanup_preserves_bootstrap_linked_delivery(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    now = utc_now().replace(microsecond=0)
    old_40d = now - timedelta(days=40)

    installation = InstallationIdentity(
        installation_id=f"inst-bootstrap-ret-{uuid4().hex[:8]}",
        auth_mode="password",
        established_at=old_40d,
        establishment_source="test",
    )
    db_session.add(installation)
    await db_session.flush()

    bootstrap_grant = LocalAuthGrant(
        user_id=test_user.id,
        installation_id=installation.installation_id,
        purpose="bootstrap",
        secret_hash="a" * 64,
        token_version=0,
        issued_at=old_40d,
        expires_at=old_40d,
    )
    orphan_grant = LocalAuthGrant(
        user_id=test_user.id,
        installation_id=installation.installation_id,
        purpose="invitation",
        secret_hash="b" * 64,
        token_version=0,
        issued_at=old_40d,
        expires_at=old_40d,
    )
    db_session.add_all([bootstrap_grant, orphan_grant])
    await db_session.flush()

    bootstrap_delivery = LocalAuthDelivery(
        user_id=test_user.id,
        installation_id=installation.installation_id,
        grant_id=bootstrap_grant.id,
        key_id="k-boot",
        status="sent",
        created_at=old_40d,
        expires_at=old_40d,
    )
    orphan_delivery = LocalAuthDelivery(
        user_id=test_user.id,
        installation_id=installation.installation_id,
        grant_id=orphan_grant.id,
        key_id="k-orphan",
        status="sent",
        created_at=old_40d,
        expires_at=old_40d,
    )
    db_session.add_all([bootstrap_delivery, orphan_delivery])
    await db_session.flush()

    db_session.add(
        LocalBootstrapTarget(
            installation_id=installation.installation_id,
            slot="admin",
            user_id=test_user.id,
            initial_email=test_user.email,
            delivery_id=bootstrap_delivery.id,
            handoff_path="/var/lib/riskhub/bootstrap-handoff.json",
            completed_at=old_40d,
        )
    )
    await db_session.commit()

    bootstrap_delivery_id = bootstrap_delivery.id
    bootstrap_grant_id = bootstrap_grant.id
    orphan_delivery_id = orphan_delivery.id
    orphan_grant_id = orphan_grant.id

    counts = await scheduler_jobs.operational_retention_cleanup(db_session, now=now, batch_size=10)
    assert counts["local_auth_deliveries"] == 1
    assert counts["local_auth_grants"] == 1

    assert await db_session.get(LocalAuthDelivery, bootstrap_delivery_id) is not None
    assert await db_session.get(LocalAuthGrant, bootstrap_grant_id) is not None
    assert await db_session.get(LocalAuthDelivery, orphan_delivery_id) is None
    assert await db_session.get(LocalAuthGrant, orphan_grant_id) is None


@pytest.mark.asyncio
async def test_c_a3_11_executor_and_questionnaire_dedupe_scoped_by_user_id(
    db_session: AsyncSession,
    test_risk: Risk,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    clear_config_cache()
    # Monday so questionnaire overdue weekday (default Monday=0) matches.
    now = datetime(2026, 4, 27, 8, 0, 0, tzinfo=UTC)

    # 1) execute_deadline_notification_plan forwards plan.user_id to dedupe check.
    first_created = await execute_deadline_notification_plan(
        db_session,
        plan=DeadlineNotificationExecutionPlan(
            user_id=test_user_employee.id,
            notification_type=NotificationType.KRI_DUE_SOON,
            title="Due soon",
            message="KRI due soon",
            resource_type="kri",
            resource_id=9901,
            now=now - timedelta(days=1),
            lookback_days=7,
        ),
    )
    assert first_created is True
    await db_session.flush()

    same_user_suppressed = await execute_deadline_notification_plan(
        db_session,
        plan=DeadlineNotificationExecutionPlan(
            user_id=test_user_employee.id,
            notification_type=NotificationType.KRI_DUE_SOON,
            title="Due soon",
            message="KRI due soon",
            resource_type="kri",
            resource_id=9901,
            now=now,
            lookback_days=7,
        ),
    )
    reassigned_user_notified = await execute_deadline_notification_plan(
        db_session,
        plan=DeadlineNotificationExecutionPlan(
            user_id=test_user_cro.id,
            notification_type=NotificationType.KRI_DUE_SOON,
            title="Due soon",
            message="KRI due soon",
            resource_type="kri",
            resource_id=9901,
            now=now,
            lookback_days=7,
        ),
    )
    assert same_user_suppressed is False
    assert reassigned_user_notified is True

    # 2) QuestionnaireDeadlineService scopes due-soon and overdue dedupe by assignee user_id.
    db_session.add_all(
        [
            Notification(
                user_id=test_user_employee.id,
                type=NotificationType.QUESTIONNAIRE_DUE_SOON,
                title="Previous assignee due soon",
                message="Old assignee",
                resource_type="risk",
                resource_id=test_risk.id,
                created_at=now - timedelta(days=1),
            ),
            Notification(
                user_id=test_user_employee.id,
                type=NotificationType.QUESTIONNAIRE_OVERDUE,
                title="Previous assignee overdue",
                message="Old assignee",
                resource_type="risk",
                resource_id=test_risk.id,
                created_at=now - timedelta(days=1),
            ),
        ]
    )
    questionnaire = RiskQuestionnaire(
        risk_id=test_risk.id,
        assigned_to_user_id=test_user_cro.id,
        sent_by_user_id=test_user_cro.id,
        status=RiskQuestionnaireStatus.sent,
        template_key=QUESTIONNAIRE_TEMPLATE_KEY,
        template_version=QUESTIONNAIRE_TEMPLATE_VERSION,
        sent_at=now - timedelta(days=3),
        due_at=now + timedelta(days=ConfigDefaults.QUESTIONNAIRE_PRE_DUE_REMINDER_DAYS),
    )
    db_session.add(questionnaire)
    await db_session.commit()

    due_soon_result = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert due_soon_result["due_soon"] == 1

    # Immediate re-run for same assignee must dedupe.
    due_soon_rerun = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert due_soon_rerun["due_soon"] == 0

    # Move questionnaire overdue on Monday: previous assignee's overdue notif must NOT suppress test_user_cro.
    refreshed_q = await db_session.get(RiskQuestionnaire, questionnaire.id)
    assert refreshed_q is not None
    refreshed_q.due_at = now - timedelta(days=2)
    await db_session.commit()

    overdue_result = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert overdue_result["overdue"] == 1
    overdue_rerun = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert overdue_rerun["overdue"] == 0


@pytest.mark.asyncio
async def test_c_a3_11_issue_deadline_backoff_tolerates_early_cron_jitter(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    test_role_risk_manager: Role,
    test_user_risk_manager: User,
) -> None:
    clear_config_cache()
    perm = (
        await db_session.execute(
            select(Permission).where(Permission.resource == "issues", Permission.action == "read")
        )
    ).scalar_one_or_none()
    if perm is None:
        perm = Permission(resource="issues", action="read", description="issues:read")
        db_session.add(perm)
        await db_session.flush()
    existing_rp = (
        await db_session.execute(
            select(RolePermission).where(
                RolePermission.role_id == test_role_risk_manager.id,
                RolePermission.permission_id == perm.id,
            )
        )
    ).scalar_one_or_none()
    if existing_rp is None:
        db_session.add(RolePermission(role_id=test_role_risk_manager.id, permission_id=perm.id))
        await db_session.flush()

    now = datetime(2026, 4, 24, 8, 0, 0, tzinfo=UTC)
    early_jitter_stamp = now - timedelta(days=7) + timedelta(seconds=30)

    due_soon_issue = Issue(
        title="Jitter due soon issue",
        severity=IssueSeverity.medium,
        status=IssueStatus.open,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
        opened_at=now - timedelta(days=10),
        due_at=now + timedelta(days=2),
        last_due_soon_notified_at=early_jitter_stamp,
    )
    overdue_issue = Issue(
        title="Jitter overdue escalated issue",
        severity=IssueSeverity.high,
        status=IssueStatus.in_progress,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
        opened_at=now - timedelta(days=20),
        due_at=now - timedelta(days=10),
        last_overdue_notified_at=early_jitter_stamp,
        last_escalated_at=early_jitter_stamp,
    )
    db_session.add_all([due_soon_issue, overdue_issue])
    await db_session.commit()
    db_session.expire_all()

    result = await IssueDeadlineService.check_issue_deadlines(db_session, now=now)
    assert result["due_soon"] == 1
    assert result["overdue"] == 1
    assert result["escalated"] == 1

    rerun = await IssueDeadlineService.check_issue_deadlines(db_session, now=now)
    assert rerun["due_soon"] == 0
    assert rerun["overdue"] == 0
    assert rerun["escalated"] == 0


@pytest.mark.asyncio
async def test_c_a4_14_date_column_and_control_monitoring_status_immune_to_postgres_session_tz(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    test_risk: Risk,
) -> None:
    from sqlalchemy.dialects import postgresql

    from app.api.v1.endpoints.dashboard import _shared as dashboard_shared

    assert dashboard_shared.month_period_expr is month_period_expr
    assert dashboard_shared.week_period_expr is week_period_expr

    fake_pg_db = SimpleNamespace(bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    pg_date_month_sql = str(
        month_period_expr(fake_pg_db, KRIValueHistory.period_end).compile(  # type: ignore[arg-type]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    pg_ts_month_sql = str(
        month_period_expr(fake_pg_db, Issue.opened_at).compile(  # type: ignore[arg-type]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "AT TIME ZONE" not in pg_date_month_sql
    assert "AT TIME ZONE 'UTC'" in pg_ts_month_sql

    kri = KeyRiskIndicator(
        risk_id=test_risk.id,
        metric_name="TZ Date Period KRI",
        description="Period end DATE formatting check",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        frequency="monthly",
    )
    db_session.add(kri)
    await db_session.flush()
    history = KRIValueHistory(
        kri_id=kri.id,
        period_start=date(2026, 2, 1),
        period_end=date(2026, 3, 1),
        value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        breach_status="within",
    )
    issue = Issue(
        title="TZ Boundary Issue",
        severity=IssueSeverity.low,
        status=IssueStatus.open,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
        opened_at=datetime(2026, 3, 1, 0, 15, tzinfo=UTC),
    )

    # Controls placed across UTC midnight of stale_cutoff = 2026-03-11 (today=2026-04-10, stale_days=30).
    ctrl_stale_no_exec = Control(
        name="TZ Stale No Exec",
        description="Created 30m before UTC midnight",
        department_id=test_department.id,
        control_owner_id=test_user.id,
        status="active",
        control_form="manual",
        frequency="monthly",
        created_at=datetime(2026, 3, 10, 23, 30, tzinfo=UTC),
    )
    ctrl_new_no_exec = Control(
        name="TZ New No Exec",
        description="Created 90m after UTC midnight",
        department_id=test_department.id,
        control_owner_id=test_user.id,
        status="active",
        control_form="manual",
        frequency="monthly",
        created_at=datetime(2026, 3, 11, 1, 30, tzinfo=UTC),
    )
    ctrl_stale_exec = Control(
        name="TZ Stale Exec",
        description="Executed 30m before UTC midnight",
        department_id=test_department.id,
        control_owner_id=test_user.id,
        status="active",
        control_form="manual",
        frequency="monthly",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
    )
    ctrl_fresh_exec = Control(
        name="TZ Fresh Exec",
        description="Executed 90m after UTC midnight",
        department_id=test_department.id,
        control_owner_id=test_user.id,
        status="active",
        control_form="manual",
        frequency="monthly",
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
    )
    db_session.add_all([history, issue, ctrl_stale_no_exec, ctrl_new_no_exec, ctrl_stale_exec, ctrl_fresh_exec])
    await db_session.flush()
    db_session.add_all(
        [
            ControlExecution(
                control_id=ctrl_stale_exec.id,
                executed_by_id=test_user.id,
                executed_at=datetime(2026, 3, 10, 23, 30, tzinfo=UTC),
                result=ExecutionResult.passed.value,
            ),
            ControlExecution(
                control_id=ctrl_fresh_exec.id,
                executed_by_id=test_user.id,
                executed_at=datetime(2026, 3, 11, 1, 30, tzinfo=UTC),
                result=ExecutionResult.passed.value,
            ),
        ]
    )
    await db_session.commit()

    history_id = history.id
    issue_id = issue.id
    stale_no_exec_id = ctrl_stale_no_exec.id
    new_no_exec_id = ctrl_new_no_exec.id
    stale_exec_id = ctrl_stale_exec.id
    fresh_exec_id = ctrl_fresh_exec.id
    seeded_ids = [stale_no_exec_id, new_no_exec_id, stale_exec_id, fresh_exec_id]
    today = date(2026, 4, 10)
    stale_days = 30

    async def _assert_utc_results() -> None:
        kri_month = (
            await db_session.execute(
                select(month_period_expr(db_session, KRIValueHistory.period_end)).where(
                    KRIValueHistory.id == history_id
                )
            )
        ).scalar_one()
        issue_month = (
            await db_session.execute(
                select(month_period_expr(db_session, Issue.opened_at)).where(Issue.id == issue_id)
            )
        ).scalar_one()
        assert kri_month == "2026-03"
        assert issue_month == "2026-03"

        base = select(Control.id).where(Control.id.in_(seeded_ids))
        new_ids = set(
            (
                await db_session.execute(
                    apply_control_monitoring_status_filter(
                        base,
                        monitoring_status=ControlMonitoringStatus.new,
                        today=today,
                        execution_stale_days=stale_days,
                    )
                )
            )
            .scalars()
            .all()
        )
        review_ids = set(
            (
                await db_session.execute(
                    apply_control_monitoring_status_filter(
                        base,
                        monitoring_status=ControlMonitoringStatus.needs_review,
                        today=today,
                        execution_stale_days=stale_days,
                    )
                )
            )
            .scalars()
            .all()
        )
        passed_ids = set(
            (
                await db_session.execute(
                    apply_control_monitoring_status_filter(
                        base,
                        monitoring_status=ControlMonitoringStatus.passed,
                        today=today,
                        execution_stale_days=stale_days,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert new_ids == {new_no_exec_id}
        assert review_ids == {stale_no_exec_id, stale_exec_id}
        assert passed_ids == {fresh_exec_id}

    if db_session.get_bind().dialect.name == "postgresql":
        for tz in ("UTC", "Asia/Tokyo", "America/New_York"):
            await db_session.execute(text(f"SET LOCAL TIME ZONE '{tz}'"))
            await _assert_utc_results()
            await db_session.rollback()
    else:
        await _assert_utc_results()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc_to_raise", "expected_transition"),
    [
        (RetryableOutboxError("transient downstream timeout"), "mark_retry"),
        (FatalOutboxError("unrecoverable payload failure"), "mark_dead_letter"),
    ],
)
async def test_minor_outbox_dispatcher_logs_warning_when_failure_transition_loses_ownership(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    exc_to_raise: Exception,
    expected_transition: str,
) -> None:
    pending = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=92,
        idempotency_key=f"minor-ownership-lost:{uuid4()}",
        payload={"approval_id": 92},
        status="pending",
        available_at=utc_now(),
    )
    db_session.add(pending)
    await db_session.commit()
    event_id = pending.id

    async def failing_after_takeover(_session: AsyncSession, _payload) -> None:
        async with _sessionmaker(async_engine)() as other_session:
            async with other_session.begin():
                row = await other_session.get(OutboxEvent, event_id)
                assert row is not None
                row.locked_by = "worker-reclaimer"
        raise exc_to_raise

    import app.services.outbox.dispatcher as dispatcher_module

    warnings: list[tuple[str, dict[str, object]]] = []

    def capture_warning(event_name: str, **kwargs: object) -> None:
        warnings.append((event_name, kwargs))

    monkeypatch.setitem(
        dispatcher_module.OUTBOX_EVENT_HANDLERS,
        "approval.request_created",
        failing_after_takeover,
    )
    monkeypatch.setattr(dispatcher_module.logger, "warning", capture_warning)

    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine), lock_owner="worker-stale")
    assert processed == 0

    assert any(
        event_name == "outbox_event_ownership_lost"
        and payload.get("outbox_event_id") == event_id
        and payload.get("lock_owner") == "worker-stale"
        and payload.get("transition") == expected_transition
        for event_name, payload in warnings
    )
    async with _sessionmaker(async_engine)() as verify_db:
        row = await verify_db.get(OutboxEvent, event_id)
        assert row is not None
        assert row.status == "processing"
        assert row.locked_by == "worker-reclaimer"
