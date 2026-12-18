from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_logger import log_activity
from app.core.logging import (
    DEFAULT_AUDIT_LOG_RETENTION_COUNT,
    DEFAULT_AUDIT_LOG_ROTATION_SIZE_MB,
    DEFAULT_LOG_RETENTION_COUNT,
    DEFAULT_LOG_ROTATION_SIZE_MB,
    configure_logging_from_snapshot,
    get_active_logging_config,
    get_logger,
    reconfigure_log_rotation,
)
from app.db.session import get_db
from app.models import User
from app.models.activity_log import ActivityAction, ActivityEntityType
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
    Changes are persisted and applied to the current process immediately.
    """
    from sqlalchemy import select

    from app.models.global_config import GlobalConfig, clear_config_cache

    canonical = config.to_log_config()
    previous_runtime_config = get_active_logging_config()
    runtime_reconfigure_attempted = False

    defaults_by_key = {
        "app_log_rotation_size_mb": DEFAULT_LOG_ROTATION_SIZE_MB,
        "app_log_retention_count": DEFAULT_LOG_RETENTION_COUNT,
        "audit_log_rotation_size_mb": DEFAULT_AUDIT_LOG_ROTATION_SIZE_MB,
        "audit_log_retention_count": DEFAULT_AUDIT_LOG_RETENTION_COUNT,
    }
    existing_result = await db.execute(select(GlobalConfig).where(GlobalConfig.key.in_(tuple(defaults_by_key))))
    existing_by_key = {cfg.key: cfg for cfg in existing_result.scalars().all()}

    def _persisted_int(key: str) -> int:
        existing_cfg = existing_by_key.get(key)
        if existing_cfg is None:
            return defaults_by_key[key]
        try:
            return int(existing_cfg.value)
        except (TypeError, ValueError):
            return defaults_by_key[key]

    before_values = {key: _persisted_int(key) for key in defaults_by_key}
    after_values = {
        "app_log_rotation_size_mb": canonical.app_log_rotation_size_mb,
        "app_log_retention_count": canonical.app_log_retention_count,
        "audit_log_rotation_size_mb": canonical.audit_log_rotation_size_mb,
        "audit_log_retention_count": canonical.audit_log_retention_count,
    }
    changes: dict[str, dict[str, int]] = {
        key: {"old": before_values[key], "new": after_values[key]}
        for key in defaults_by_key
        if before_values[key] != after_values[key]
    }

    # Helper to upsert config
    async def upsert_config(key: str, value: int, display: str, desc: str) -> GlobalConfig:
        cfg = existing_by_key.get(key)
        if cfg:
            cfg.value = str(value)
        else:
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
            existing_by_key[key] = cfg
        return cfg

    # App log settings
    primary_cfg = await upsert_config(
        "app_log_rotation_size_mb",
        canonical.app_log_rotation_size_mb,
        "App Log Rotation Size (MB)",
        "Maximum size of each application log file before rotation in megabytes",
    )
    await upsert_config(
        "app_log_retention_count",
        canonical.app_log_retention_count,
        "App Log Retention Count",
        "Number of backup application log files to keep after rotation",
    )

    # Audit log settings
    await upsert_config(
        "audit_log_rotation_size_mb",
        canonical.audit_log_rotation_size_mb,
        "Audit Log Rotation Size (MB)",
        "Maximum size of each audit log file before rotation in megabytes",
    )
    await upsert_config(
        "audit_log_retention_count",
        canonical.audit_log_retention_count,
        "Audit Log Retention Count",
        "Number of backup audit log files to keep after rotation",
    )

    try:
        await db.flush()
        await log_activity(
            db,
            entity_type=ActivityEntityType.CONFIG,
            entity_id=primary_cfg.id,
            entity_name="Log Rotation Configuration",
            safe_entity_label="Log Rotation Configuration",
            action=ActivityAction.UPDATE,
            actor=admin_user,
            changes=changes or None,
            description="Updated log rotation and retention configuration",
        )
        await db.flush()
    except Exception:
        await db.rollback()
        raise

    try:
        runtime_reconfigure_attempted = True
        reconfigure_log_rotation(
            app_rotation_size_mb=canonical.app_log_rotation_size_mb,
            app_retention_count=canonical.app_log_retention_count,
            audit_rotation_size_mb=canonical.audit_log_rotation_size_mb,
            audit_retention_count=canonical.audit_log_retention_count,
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

    clear_config_cache()

    return canonical
