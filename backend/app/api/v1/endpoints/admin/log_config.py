from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import (
    DEFAULT_AUDIT_LOG_RETENTION_COUNT,
    DEFAULT_AUDIT_LOG_ROTATION_SIZE_MB,
    DEFAULT_LOG_RETENTION_COUNT,
    DEFAULT_LOG_ROTATION_SIZE_MB,
    configure_logging_from_snapshot,
    get_active_logging_config,
    get_log_directory,
    get_logger,
    reconfigure_log_rotation,
)
from app.core.logging_handlers import publish_log_rotation_config
from app.db.session import get_db
from app.models import User
from app.schemas.admin import LogConfig, LogConfigUpdate
from app.services.transaction_boundary import commit_service_transaction

from ._deps import require_platform_admin

router = APIRouter()
logger = get_logger("admin.log_config")


@router.get("/logs/config", response_model=LogConfig)
async def get_log_config(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
) -> LogConfig:
    """Get current log rotation settings (separate for app and audit logs)."""
    from app.models.global_config import get_config_int

    app_size = await get_config_int(db, "app_log_rotation_size_mb", DEFAULT_LOG_ROTATION_SIZE_MB)
    app_count = await get_config_int(db, "app_log_retention_count", DEFAULT_LOG_RETENTION_COUNT)
    audit_size = await get_config_int(db, "audit_log_rotation_size_mb", DEFAULT_AUDIT_LOG_ROTATION_SIZE_MB)
    audit_count = await get_config_int(db, "audit_log_retention_count", DEFAULT_AUDIT_LOG_RETENTION_COUNT)

    return LogConfig(
        app_log_rotation_size_mb=app_size,
        app_log_retention_count=app_count,
        audit_log_rotation_size_mb=audit_size,
        audit_log_retention_count=audit_count,
    )


@router.post("/logs/config", response_model=LogConfig)
async def update_log_config(
    config: LogConfigUpdate,
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_platform_admin),
) -> LogConfig:
    """
    Update log rotation settings (separate for app and audit logs).
    Changes are persisted, applied to the current process immediately,
    and published for sibling workers to pick up without restart.
    """
    from sqlalchemy import select

    from app.core.activity_logger import log_activity
    from app.models.activity_log import ActivityAction, ActivityEntityType
    from app.models.global_config import GlobalConfig, invalidate_config_cache

    canonical = config.to_log_config()
    previous_runtime_config = get_active_logging_config()
    runtime_reconfigure_attempted = False
    previous_persisted: dict[str, int] = {}
    persisted_found: dict[str, int] = {}

    # Pre-lock existing rotation rows in alphabetical key order matching MCP
    # platform.py so concurrent web and MCP updates cannot form an AB/BA cycle.
    rotation_keys = tuple(sorted(LogConfig.model_fields))
    rotation_stmt = select(GlobalConfig).where(GlobalConfig.key.in_(rotation_keys)).order_by(GlobalConfig.key)
    if not (db.info.get("defer_log_rotation") is True and not db.info.get("linked_release")):
        rotation_stmt = rotation_stmt.with_for_update()
    locked_rows = {
        cfg.key: cfg
        for cfg in (await db.execute(rotation_stmt.execution_options(populate_existing=True))).scalars().all()
    }

    # Helper to upsert config and capture the prior persisted integer value
    async def upsert_config(key: str, value: int, default_value: int, display: str, desc: str) -> None:
        cfg = locked_rows.get(key)

        if cfg:
            try:
                parsed_previous = int(cfg.value)
            except (TypeError, ValueError):
                previous_persisted[key] = default_value
            else:
                previous_persisted[key] = parsed_previous
                if parsed_previous >= 1:
                    persisted_found[key] = parsed_previous
            cfg.value = str(value)
        else:
            previous_persisted[key] = default_value
            cfg = GlobalConfig(
                key=key,
                value=str(value),
                value_type="int",
                category="system",
                display_name=display,
                description=desc,
                min_value=1,
                max_value=500,
                is_editable=True,
            )
            db.add(cfg)

    # Upsert in alphabetical key order matching the pre-lock order above.
    await upsert_config(
        "app_log_retention_count",
        canonical.app_log_retention_count,
        DEFAULT_LOG_RETENTION_COUNT,
        "App Log Retention Count",
        "Number of backup application log files to keep after rotation",
    )
    await upsert_config(
        "app_log_rotation_size_mb",
        canonical.app_log_rotation_size_mb,
        DEFAULT_LOG_ROTATION_SIZE_MB,
        "App Log Rotation Size (MB)",
        "Maximum size of each application log file before rotation in megabytes",
    )
    await upsert_config(
        "audit_log_retention_count",
        canonical.audit_log_retention_count,
        DEFAULT_AUDIT_LOG_RETENTION_COUNT,
        "Audit Log Retention Count",
        "Number of backup audit log files to keep after rotation",
    )
    await upsert_config(
        "audit_log_rotation_size_mb",
        canonical.audit_log_rotation_size_mb,
        DEFAULT_AUDIT_LOG_ROTATION_SIZE_MB,
        "Audit Log Rotation Size (MB)",
        "Maximum size of each audit log file before rotation in megabytes",
    )

    # Ensure rollback restores the latest persisted cluster rotation settings even on
    # sibling workers whose in-process startup defaults had not yet synced from disk.
    for db_key, runtime_key in (
        ("app_log_rotation_size_mb", "app_rotation_size_mb"),
        ("app_log_retention_count", "app_retention_count"),
        ("audit_log_rotation_size_mb", "audit_rotation_size_mb"),
        ("audit_log_retention_count", "audit_retention_count"),
    ):
        if db_key in persisted_found:
            previous_runtime_config[runtime_key] = persisted_found[db_key]

    try:
        await db.flush()
    except Exception:
        await db.rollback()
        raise

    audit_changes = {
        "app_log_rotation_size_mb": {
            "old": previous_persisted["app_log_rotation_size_mb"],
            "new": canonical.app_log_rotation_size_mb,
        },
        "app_log_retention_count": {
            "old": previous_persisted["app_log_retention_count"],
            "new": canonical.app_log_retention_count,
        },
        "audit_log_rotation_size_mb": {
            "old": previous_persisted["audit_log_rotation_size_mb"],
            "new": canonical.audit_log_rotation_size_mb,
        },
        "audit_log_retention_count": {
            "old": previous_persisted["audit_log_retention_count"],
            "new": canonical.audit_log_retention_count,
        },
    }

    if db.info.get("defer_log_rotation") is True:
        # The enclosing transaction owns both reconfiguration and recovery.
        # This branch also lets a rolled-back preview compute actual values.
        db.info["prior_log_rotation"] = dict(persisted_found)
        await log_activity(
            db,
            entity_type=ActivityEntityType.CONFIG,
            entity_id=0,
            entity_name="Log Rotation Config",
            safe_entity_label="Log Rotation Config",
            action=ActivityAction.UPDATE,
            actor=admin_user,
            department_id=None,
            changes=audit_changes,
            description="Updated log rotation configuration",
        )
        return canonical

    try:
        runtime_reconfigure_attempted = True
        reconfigure_log_rotation(
            app_rotation_size_mb=canonical.app_log_rotation_size_mb,
            app_retention_count=canonical.app_log_retention_count,
            audit_rotation_size_mb=canonical.audit_log_rotation_size_mb,
            audit_retention_count=canonical.audit_log_retention_count,
        )
        await log_activity(
            db,
            entity_type=ActivityEntityType.CONFIG,
            entity_id=0,
            entity_name="Log Rotation Config",
            safe_entity_label="Log Rotation Config",
            action=ActivityAction.UPDATE,
            actor=admin_user,
            department_id=None,
            changes=audit_changes,
            description="Updated log rotation configuration",
        )
        await commit_service_transaction(db)
    except Exception:
        await db.rollback()
        if runtime_reconfigure_attempted:
            try:
                configure_logging_from_snapshot(previous_runtime_config)
            except Exception as restore_exc:
                logger.exception(
                    "log_config_restore_failed",
                    message=(
                        "Failed to restore previous runtime logging configuration " "after /admin/logs/config failure."
                    ),
                    restore_error=str(restore_exc),
                )
        raise

    try:
        publish_log_rotation_config(
            log_directory=get_log_directory(),
            app_rotation_size_mb=canonical.app_log_rotation_size_mb,
            app_retention_count=canonical.app_log_retention_count,
            audit_rotation_size_mb=canonical.audit_log_rotation_size_mb,
            audit_retention_count=canonical.audit_log_retention_count,
        )
    except OSError as exc:
        logger.warning(
            "log_rotation_config_publish_failed",
            message="Failed to publish shared log rotation config for sibling workers.",
            error=str(exc),
        )

    await invalidate_config_cache()

    return canonical
