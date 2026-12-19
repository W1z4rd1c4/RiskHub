"""Scheduler job definitions and registration."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.datetime_utils import utc_now
from app.core.external_identity_policy import (
    external_directory_enabled,
    require_external_directory,
    require_sso,
    sso_enabled,
)
from app.core.logging import get_logger
from app.core.scheduler_registry import (
    DEFAULT_SCHEDULER_JOB_PROFILE,
    OUTBOX_ONLY_SCHEDULER_JOB_IDS,
    SCHEDULER_JOB_PROFILE_ENV,
    SCHEDULER_RUNTIME_JOB_NAME,
)
from app.core.scheduler_runtime import (
    execute_tracked_job,
    get_db_context,
    outbox_dispatch_state,
    runtime_state,
)
from app.models.local_auth import LocalAuthDelivery, LocalAuthGrant
from app.models.local_bootstrap import LocalBootstrapTarget
from app.models.notification import Notification
from app.models.outbox_event import OutboxEvent
from app.models.refresh_token import RefreshToken
from app.models.scheduler_job_run import SchedulerJobRun
from app.services._orphaned_items import scan_uncategorised_items
from app.services.issue_deadline_service import IssueDeadlineService
from app.services.kri_deadline_service import KRIDeadlineService
from app.services.outbox import OUTBOX_DISPATCH_INTERVAL_SECONDS, dispatch_pending_outbox_events
from app.services.questionnaire_deadline_service import QuestionnaireDeadlineService
from app.services.transaction_boundary import commit_service_boundary

RETENTION_BATCH_SIZE = 500
RETENTION_MAX_BATCHES_PER_TABLE = 20
SCHEDULER_JOB_RUN_RETENTION_DAYS = 30
OUTBOX_SUCCEEDED_RETENTION_DAYS = 14
REFRESH_TOKEN_RETENTION_DAYS = 30
NOTIFICATION_EXPIRED_RETENTION_DAYS = 30
LOCAL_AUTH_RETENTION_DAYS = 30

# Re-assigned by scheduler_runtime.setup_scheduler before job registration.
scheduler = runtime_state.scheduler

logger = get_logger("scheduler.jobs")

_db_sessionmaker_ref = None


def set_db_sessionmaker_ref(sessionmaker):
    """Allow scheduler_runtime to pass the sessionmaker reference without circular import."""
    global _db_sessionmaker_ref
    _db_sessionmaker_ref = sessionmaker


# ── Job functions ───────────────────────────────────────────────────


async def _kri_check_job() -> object:
    async with get_db_context() as db:
        return await KRIDeadlineService.check_kri_deadlines(db)


async def run_kri_check():
    """Background job: Check KRI deadlines and generate notifications."""
    return await execute_tracked_job("kri_deadline_check", _kri_check_job)


async def _questionnaire_check_job() -> object:
    async with get_db_context() as db:
        return await QuestionnaireDeadlineService.check_questionnaire_deadlines(db)


async def run_questionnaire_check():
    """Background job: Check questionnaire deadlines and generate notifications."""
    return await execute_tracked_job("questionnaire_deadline_check", _questionnaire_check_job)


async def _issue_deadline_check_job() -> object:
    async with get_db_context() as db:
        return await IssueDeadlineService.check_issue_deadlines(db)


async def run_issue_deadline_check():
    """Background job: Check issue deadlines/exceptions and generate notifications."""
    return await execute_tracked_job("issue_deadline_check", _issue_deadline_check_job)


async def _ad_deprovision_check_job() -> object:
    from app.core.config import get_settings
    from app.services.ad_deprovision_service import ADDeprovisionService

    settings = get_settings()
    require_external_directory(settings)
    async with get_db_context() as db:
        return await ADDeprovisionService.check_all_users(
            db,
            settings=settings,
            actor=None,
            trigger="scheduler",
        )


async def run_ad_deprovision_check():
    """Background job: Check external-directory users and auto-deprovision missing accounts."""
    require_external_directory(get_settings())
    return await execute_tracked_job("ad_deprovision_check", _ad_deprovision_check_job)


async def _sso_jwks_refresh_job() -> object:
    from app.core.config import get_settings
    from app.services.sso_token_service import get_entra_verifier

    settings = get_settings()
    verifier = get_entra_verifier(settings)
    return await verifier.prefetch_signing_metadata()


async def run_sso_jwks_refresh():
    """Background job: Proactively refresh Entra discovery/JWKS metadata."""
    require_sso(get_settings())
    return await execute_tracked_job("sso_jwks_refresh", _sso_jwks_refresh_job)


async def _orphan_scan_job() -> object:
    async with get_db_context() as db:
        flagged = await scan_uncategorised_items(db)
        return {"flagged": flagged}


async def run_orphan_scan(*, trigger_type: str = "scheduled"):
    """Background job: Scan uncategorised items and refresh orphan governance data."""
    return await execute_tracked_job("orphan_scan", _orphan_scan_job, trigger_type=trigger_type)


async def _prune_table_in_batches(
    db: AsyncSession,
    *,
    model: type[Any],
    pk_col: Any,
    condition: Any,
    batch_size: int,
    max_batches: int,
) -> int:
    deleted_total = 0
    for _ in range(max_batches):
        batch_ids = list((await db.execute(select(pk_col).where(condition).limit(batch_size))).scalars().all())
        if not batch_ids:
            break
        await db.execute(delete(model).where(pk_col.in_(batch_ids)))
        await commit_service_boundary(db, boundary="scheduler.operational_retention_cleanup")
        deleted_total += len(batch_ids)
        if len(batch_ids) < batch_size:
            break
    return deleted_total


async def operational_retention_cleanup(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    batch_size: int = RETENTION_BATCH_SIZE,
    max_batches: int = RETENTION_MAX_BATCHES_PER_TABLE,
) -> dict[str, int]:
    """Prune expired/historical operational records in bounded batches."""
    current_time = now or utc_now()
    scheduler_cutoff = current_time - timedelta(days=SCHEDULER_JOB_RUN_RETENTION_DAYS)
    outbox_cutoff = current_time - timedelta(days=OUTBOX_SUCCEEDED_RETENTION_DAYS)
    refresh_cutoff = current_time - timedelta(days=REFRESH_TOKEN_RETENTION_DAYS)
    notification_cutoff = current_time - timedelta(days=NOTIFICATION_EXPIRED_RETENTION_DAYS)
    local_auth_cutoff = current_time - timedelta(days=LOCAL_AUTH_RETENTION_DAYS)

    scheduler_conditions = [
        SchedulerJobRun.started_at < scheduler_cutoff,
        or_(
            SchedulerJobRun.job_name != SCHEDULER_RUNTIME_JOB_NAME,
            SchedulerJobRun.status != "running",
        ),
    ]
    if runtime_state.runtime_run_id is not None:
        scheduler_conditions.append(SchedulerJobRun.run_id != runtime_state.runtime_run_id)

    scheduler_runs_deleted = await _prune_table_in_batches(
        db,
        model=SchedulerJobRun,
        pk_col=SchedulerJobRun.id,
        condition=and_(*scheduler_conditions),
        batch_size=batch_size,
        max_batches=max_batches,
    )
    outbox_deleted = await _prune_table_in_batches(
        db,
        model=OutboxEvent,
        pk_col=OutboxEvent.id,
        condition=and_(
            OutboxEvent.status == "succeeded",
            func.coalesce(OutboxEvent.processed_at, OutboxEvent.created_at) < outbox_cutoff,
        ),
        batch_size=batch_size,
        max_batches=max_batches,
    )
    refresh_tokens_deleted = await _prune_table_in_batches(
        db,
        model=RefreshToken,
        pk_col=RefreshToken.id,
        condition=or_(
            RefreshToken.expires_at < refresh_cutoff,
            and_(RefreshToken.revoked_at.is_not(None), RefreshToken.revoked_at < refresh_cutoff),
        ),
        batch_size=batch_size,
        max_batches=max_batches,
    )
    notifications_deleted = await _prune_table_in_batches(
        db,
        model=Notification,
        pk_col=Notification.id,
        condition=and_(
            Notification.expires_at.is_not(None),
            Notification.expires_at < notification_cutoff,
        ),
        batch_size=batch_size,
        max_batches=max_batches,
    )
    # Delete deliveries before grants to honor local_auth_deliveries.grant_id FK,
    # while preserving any delivery still referenced by local_bootstrap_targets.delivery_id.
    deliveries_deleted = await _prune_table_in_batches(
        db,
        model=LocalAuthDelivery,
        pk_col=LocalAuthDelivery.id,
        condition=and_(
            LocalAuthDelivery.expires_at < local_auth_cutoff,
            ~exists(
                select(LocalBootstrapTarget.delivery_id).where(
                    LocalBootstrapTarget.delivery_id == LocalAuthDelivery.id
                )
            ),
        ),
        batch_size=batch_size,
        max_batches=max_batches,
    )
    grants_deleted = await _prune_table_in_batches(
        db,
        model=LocalAuthGrant,
        pk_col=LocalAuthGrant.id,
        condition=and_(
            or_(
                LocalAuthGrant.expires_at < local_auth_cutoff,
                and_(LocalAuthGrant.consumed_at.is_not(None), LocalAuthGrant.consumed_at < local_auth_cutoff),
                and_(LocalAuthGrant.revoked_at.is_not(None), LocalAuthGrant.revoked_at < local_auth_cutoff),
            ),
            ~exists(select(LocalAuthDelivery.id).where(LocalAuthDelivery.grant_id == LocalAuthGrant.id)),
        ),
        batch_size=batch_size,
        max_batches=max_batches,
    )
    return {
        "scheduler_job_runs": scheduler_runs_deleted,
        "outbox_events": outbox_deleted,
        "refresh_tokens": refresh_tokens_deleted,
        "notifications": notifications_deleted,
        "local_auth_deliveries": deliveries_deleted,
        "local_auth_grants": grants_deleted,
    }


async def _operational_retention_cleanup_job() -> object:
    async with get_db_context() as db:
        return await operational_retention_cleanup(db)


async def run_operational_retention_cleanup(*, trigger_type: str = "scheduled"):
    """Background job: Prune aged operational telemetry, outbox, token, notification, and grant rows."""
    return await execute_tracked_job(
        "operational_retention_cleanup",
        _operational_retention_cleanup_job,
        trigger_type=trigger_type,
    )


async def run_outbox_dispatch() -> None:
    """Dispatch queued outbox events without flooding the scheduler run ledger."""
    if _db_sessionmaker_ref is None:
        logger.warning("outbox_dispatch_skipped", reason="db_sessionmaker_not_configured")
        return
    started_at = utc_now()
    outbox_dispatch_state["last_started_at"] = started_at.isoformat()
    outbox_dispatch_state["last_status"] = "running"
    outbox_dispatch_state["last_error"] = None
    try:
        processed = await dispatch_pending_outbox_events(
            _db_sessionmaker_ref,
            lock_owner=runtime_state.process_instance_id,
        )
        finished_at = utc_now()
        outbox_dispatch_state["last_finished_at"] = finished_at.isoformat()
        outbox_dispatch_state["last_status"] = "succeeded"
        outbox_dispatch_state["last_processed"] = processed
        if processed:
            logger.info("outbox_dispatch_completed", processed=processed, instance_id=runtime_state.process_instance_id)
    except Exception as exc:
        finished_at = utc_now()
        outbox_dispatch_state["last_finished_at"] = finished_at.isoformat()
        outbox_dispatch_state["last_status"] = "failed"
        outbox_dispatch_state["last_error"] = str(exc)
        logger.exception(
            "outbox_dispatch_failed",
            instance_id=runtime_state.process_instance_id,
            error_message=str(exc),
        )


# ── Job registration ────────────────────────────────────────────────


def _register_outbox_dispatch_job() -> None:
    scheduler.add_job(
        run_outbox_dispatch,
        IntervalTrigger(seconds=OUTBOX_DISPATCH_INTERVAL_SECONDS),
        id="outbox_dispatch",
        name="Outbox Dispatch",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )


def register_full_scheduler_jobs(settings) -> tuple[str, ...]:
    registered_job_ids = [
        "kri_deadline_check",
        "questionnaire_deadline_check",
        "issue_deadline_check",
        "orphan_scan",
        "operational_retention_cleanup",
    ]
    scheduler.add_job(
        run_kri_check,
        CronTrigger(hour=8, minute=0, timezone=UTC),
        id="kri_deadline_check",
        name="Daily KRI Deadline Check",
        replace_existing=True,
    )
    scheduler.add_job(
        run_questionnaire_check,
        CronTrigger(hour=8, minute=5, timezone=UTC),
        id="questionnaire_deadline_check",
        name="Daily Questionnaire Deadline Check",
        replace_existing=True,
    )
    scheduler.add_job(
        run_issue_deadline_check,
        CronTrigger(hour=8, minute=10, timezone=UTC),
        id="issue_deadline_check",
        name="Daily Issue Deadline Check",
        replace_existing=True,
    )
    if external_directory_enabled(settings):
        scheduler.add_job(
            run_ad_deprovision_check,
            IntervalTrigger(minutes=max(int(settings.ad_deprovision_check_interval_minutes), 1)),
            id="ad_deprovision_check",
            name="AD Deprovision Check",
            replace_existing=True,
        )
        registered_job_ids.insert(3, "ad_deprovision_check")
    scheduler.add_job(
        run_orphan_scan,
        CronTrigger(hour=8, minute=15, timezone=UTC),
        id="orphan_scan",
        name="Daily Orphan Governance Scan",
        replace_existing=True,
    )
    scheduler.add_job(
        run_operational_retention_cleanup,
        CronTrigger(hour=3, minute=15, timezone=UTC),
        id="operational_retention_cleanup",
        name="Daily Operational Retention Cleanup",
        replace_existing=True,
    )
    if sso_enabled(settings) and settings.entra_tenant_id and settings.entra_client_id:
        scheduler.add_job(
            run_sso_jwks_refresh,
            IntervalTrigger(minutes=10),
            id="sso_jwks_refresh",
            name="SSO JWKS Refresh",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
        registered_job_ids.append("sso_jwks_refresh")
    _register_outbox_dispatch_job()
    registered_job_ids.append("outbox_dispatch")
    return tuple(registered_job_ids)


def register_outbox_only_scheduler_jobs() -> tuple[str, ...]:
    _register_outbox_dispatch_job()
    return OUTBOX_ONLY_SCHEDULER_JOB_IDS


def resolve_scheduler_job_profile() -> str:
    configured = os.getenv(SCHEDULER_JOB_PROFILE_ENV, DEFAULT_SCHEDULER_JOB_PROFILE).strip().lower()
    if configured in {DEFAULT_SCHEDULER_JOB_PROFILE, "outbox_only"}:
        return configured

    logger.warning(
        "scheduler_job_profile_invalid",
        configured_profile=configured or None,
        selected_profile=DEFAULT_SCHEDULER_JOB_PROFILE,
        instance_id=runtime_state.process_instance_id,
    )
    return DEFAULT_SCHEDULER_JOB_PROFILE


def resolve_process_worker_count() -> int:
    for env_name in ("API_WORKERS", "UVICORN_WORKERS", "WEB_CONCURRENCY"):
        raw_value = os.getenv(env_name, "").strip()
        if not raw_value:
            continue
        try:
            return max(int(raw_value), 1)
        except ValueError:
            logger.warning(
                "scheduler_worker_count_invalid",
                env_name=env_name,
                configured_value=raw_value,
                selected_worker_count=1,
                instance_id=runtime_state.process_instance_id,
            )
            return 1
    return 1
