"""Platform maintenance with stable previews and a compensating runtime update."""

from __future__ import annotations

from collections.abc import Mapping
from types import TracebackType

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import logging, logging_handlers
from app.core.datetime_utils import utc_now
from app.core.snapshot_service import get_quarter_label
from app.models import Department, GlobalConfig, User
from app.models.global_config import clear_config_cache, invalidate_config_cache
from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot as Snapshot
from app.schemas.admin import LogConfig

from .binding import Unavailable
from .interactive import Invocation
from .managed import Review, view
from .material import digest
from .records import Target
from .steps import Step

ROTATE = "admin.update_log_config"
CAPTURE = "admin.capture_quarterly_snapshot"
ACTIONS = {ROTATE, CAPTURE}
ROTATION_KEYS = frozenset(LogConfig.model_fields)
_ROTATION_KEY_MAP = (
    ("app_log_rotation_size_mb", "app_rotation_size_mb"),
    ("app_log_retention_count", "app_retention_count"),
    ("audit_log_rotation_size_mb", "audit_rotation_size_mb"),
    ("audit_log_retention_count", "audit_retention_count"),
)
logger = logging.get_logger("mcp.platform")


async def prepare(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    release = bool(db.info.get("linked_release"))
    if step.operation == ROTATE:
        target = Target("admin.get_log_config", {})
        await view(db, context, actor, target)
        config_stmt = (
            select(GlobalConfig.key, GlobalConfig.value, GlobalConfig.updated_at)
            .where(GlobalConfig.key.in_(ROTATION_KEYS))
            .order_by(GlobalConfig.key)
        )
        if release:
            config_stmt = config_stmt.with_for_update()
        rows = await db.execute(config_stmt)
        db.info["defer_log_rotation"] = True
        return Review(
            target,
            "Log rotation",
            await view(db, context, actor, target),
            {"config": [[str(v) for v in row] for row in rows]},
        )

    snapshots = await view(db, context, actor, Target("admin.list_quarterly_snapshots", {}))
    quarter = get_quarter_label(utc_now())
    existing: dict = next((item for item in snapshots if item["quarter"] == quarter), {})
    dept_stmt = select(Department.id).where(Department.is_active.is_(True)).order_by(Department.id)
    stored_stmt = (
        select(Snapshot.department_id, Snapshot.captured_at, Snapshot.metrics)
        .where(Snapshot.quarter == quarter)
        .order_by(Snapshot.id)
    )
    if release:
        dept_stmt = dept_stmt.with_for_update()
        stored_stmt = stored_stmt.with_for_update()
    departments = list(await db.scalars(dept_stmt))
    stored = await db.execute(stored_stmt)
    versions = {
        "departments": departments,
        "previous": digest([[dept, str(captured), metrics] for dept, captured, metrics in stored]),
    }
    return Review(Target("admin.get_quarterly_snapshot", {"quarter": quarter}), quarter, existing, versions)


async def changes(db: AsyncSession, step: Step, review: Review, current: dict, response: dict) -> dict:
    if step.operation == ROTATE:
        if current != response or not db.info.get("defer_log_rotation"):
            raise Unavailable
        delta = {
            key: {"before": review.before[key], "after": value}
            for key, value in current.items()
            if review.before[key] != value
        }
        if not delta:
            raise Unavailable
        return delta
    if current["quarter"] != review.label or current["metrics"] != response["metrics"]:
        raise Unavailable
    departments = review.versions["departments"]
    scoped: dict[int, dict] = dict(
        (
            await db.execute(
                select(Snapshot.department_id, Snapshot.metrics).where(
                    Snapshot.quarter == review.label, Snapshot.department_id.in_(departments)
                )
            )
        ).all()
    )
    if sorted(scoped) != departments:
        raise Unavailable
    review.versions["scoped_metrics"] = digest([scoped[dept] for dept in departments])
    delta = {
        "quarter": {"before": review.before.get("quarter"), "after": review.label},
        "department_count": {"before": None, "after": len(departments)},
        "metrics": {"before": None, "after": current["metrics"]},
    }
    if step.parameters.get("notes"):
        delta["notes"] = {"before": None, "after": step.parameters["notes"]}
    return delta


def _overlay_prior_persisted(
    previous: dict[str, int | str | bool],
    prior_persisted: Mapping[str, int] | LogConfig | None,
) -> dict[str, int | str | bool]:
    restored = dict(previous)
    if prior_persisted is None:
        return restored
    source: Mapping[str, int] = (
        prior_persisted.model_dump() if isinstance(prior_persisted, LogConfig) else prior_persisted
    )
    for db_key, runtime_key in _ROTATION_KEY_MAP:
        raw = source.get(db_key, source.get(runtime_key))
        if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
            restored[runtime_key] = raw
    return restored


class _RotationGuard:
    """Apply runtime log rotation across commit, publishing and invalidating cache only post-commit."""

    def __init__(
        self,
        config: LogConfig | None,
        prior_persisted: Mapping[str, int] | LogConfig | None = None,
    ) -> None:
        self._config = config
        self._prior_persisted = prior_persisted
        self._previous: dict[str, int | str | bool] | None = None

    def _apply(self) -> None:
        if self._config is None:
            return
        self._previous = _overlay_prior_persisted(logging.get_active_logging_config(), self._prior_persisted)
        logging.reconfigure_log_rotation(
            app_rotation_size_mb=self._config.app_log_rotation_size_mb,
            app_retention_count=self._config.app_log_retention_count,
            audit_rotation_size_mb=self._config.audit_log_rotation_size_mb,
            audit_retention_count=self._config.audit_log_retention_count,
        )

    def _restore(self) -> None:
        if self._previous is None:
            return
        try:
            logging.configure_logging_from_snapshot(self._previous)
        except Exception as restore_exc:
            logger.exception(
                "log_config_restore_failed",
                message="Failed to restore previous runtime logging configuration after MCP log config failure.",
                restore_error=str(restore_exc),
            )

    def _publish(self) -> None:
        if self._config is None:
            return
        try:
            logging_handlers.publish_log_rotation_config(
                log_directory=logging.get_log_directory(),
                app_rotation_size_mb=self._config.app_log_rotation_size_mb,
                app_retention_count=self._config.app_log_retention_count,
                audit_rotation_size_mb=self._config.audit_log_rotation_size_mb,
                audit_retention_count=self._config.audit_log_retention_count,
            )
        except OSError as exc:
            logger.warning(
                "log_rotation_config_publish_failed",
                message="Failed to publish shared log rotation config for sibling workers.",
                error=str(exc),
            )

    async def __aenter__(self) -> None:
        self._apply()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._config is None:
            return
        if exc_type is not None:
            self._restore()
            return
        self._publish()
        await invalidate_config_cache()

    def __enter__(self) -> None:
        self._apply()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._config is None:
            return
        if exc_type is not None:
            self._restore()
            return
        self._publish()
        clear_config_cache()


def rotation(
    config: LogConfig | None,
    prior_persisted: Mapping[str, int] | LogConfig | None = None,
) -> _RotationGuard:
    """Apply once after validated release, restoring true cluster config if persistence fails."""
    return _RotationGuard(config, prior_persisted)
