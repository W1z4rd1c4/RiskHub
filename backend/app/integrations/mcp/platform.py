"""Platform maintenance with stable previews and a compensating runtime update."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import logging
from app.core.datetime_utils import utc_now
from app.core.snapshot_service import get_quarter_label
from app.models import Department, GlobalConfig, User
from app.models.global_config import clear_config_cache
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


async def prepare(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    if step.operation == ROTATE:
        target = Target("admin.get_log_config", {})
        await view(db, context, actor, target)
        rows = await db.execute(
            select(GlobalConfig.key, GlobalConfig.value, GlobalConfig.updated_at)
            .where(GlobalConfig.key.in_(ROTATION_KEYS))
            .order_by(GlobalConfig.key)
            .with_for_update()
        )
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
    departments = list(
        await db.scalars(
            select(Department.id).where(Department.is_active.is_(True)).order_by(Department.id).with_for_update()
        )
    )
    stored = await db.execute(
        select(Snapshot.department_id, Snapshot.captured_at, Snapshot.metrics)
        .where(Snapshot.quarter == quarter)
        .order_by(Snapshot.id)
        .with_for_update()
    )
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


@contextmanager
def rotation(config: LogConfig | None) -> Iterator[None]:
    """Apply once after validated release, restoring the process if persistence fails."""
    if config is None:
        yield
        return
    previous = logging.get_active_logging_config()
    try:
        logging.reconfigure_log_rotation(
            app_rotation_size_mb=config.app_log_rotation_size_mb,
            app_retention_count=config.app_log_retention_count,
            audit_rotation_size_mb=config.audit_log_rotation_size_mb,
            audit_retention_count=config.audit_log_retention_count,
        )
        yield
    except BaseException:
        logging.configure_logging_from_snapshot(previous)
        raise
    finally:
        clear_config_cache()
