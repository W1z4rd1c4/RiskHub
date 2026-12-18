"""Model-safe operational views. Never reflect stack traces, arbitrary log text or raw payloads."""

from datetime import datetime
from typing import Any

from app.core.datetime_utils import coerce_utc, utc_now
from app.models.activity_log import ActivityAction, ActivityEntityType

from .binding import Unavailable

LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
ACTIONS = {action.value for action in ActivityAction}
ENTITIES = {entity.value for entity in ActivityEntityType}
STRUCTURED = {"admin.get_recent_logs", "admin.get_audit_logs"}
TECHNICAL = "admin.get_technical_logs"
HEALTH = "admin.get_system_health"
JOBS = "admin.get_scheduler_status"
OUTBOX = "admin.get_outbox_status"
LOGS = STRUCTURED | {TECHNICAL}
REDACTED = LOGS | {HEALTH, JOBS, OUTBOX}


def validate(key: str, params: dict) -> None:
    if key in LOGS:
        # Keep filters from becoming an oracle for omitted text or a way
        # around the web limit through negative slicing.
        for field in ("lines", "limit"):
            if field in params and (type(params[field]) is not int or params[field] <= 0):
                raise Unavailable
        for field, permitted in (("level", LEVELS), ("event_type", ACTIONS)):
            if field in params and (not isinstance(params[field], str) or params[field] not in permitted):
                raise Unavailable


def entry(row: dict) -> dict:
    item = {}
    try:
        timestamp = datetime.fromisoformat(row.get("timestamp") or "")
    except (ValueError, TypeError):
        pass
    else:
        item["timestamp"] = timestamp.isoformat()
    for field, allowed in (("level", LEVELS), ("event", ACTIONS), ("event_type", ACTIONS), ("entity_type", ENTITIES)):
        if row.get(field) in allowed:
            item[field] = row[field]
    return item


def project(key: str, data: Any, runtime: dict) -> Any:
    if key == HEALTH:
        if data.get("identity_binding"):
            data["identity_binding"] = {k: data["identity_binding"][k] for k in ("auth_mode", "contract_version")}
        started = coerce_utc(runtime.get("started"))
        if started:
            data["uptime_seconds"] = max(0, int((utc_now() - started).total_seconds()))
    if key == TECHNICAL:
        return [entry(row) for row in data if row.get("entity_type") == ActivityEntityType.USER.value]
    if key in STRUCTURED:
        # Free-form audit lines can contain business history. Only show
        # operational metadata and positively identified account events.
        visible = []
        for row in data["entries"]:
            entity = (row.get("extra") or {}).get("entity_type")
            if entity is not None and entity != ActivityEntityType.USER.value:
                continue
            if (key == "admin.get_audit_logs" or row.get("feature") == "audit") and entity is None:
                continue
            safe = entry(row)
            if safe:
                visible.append(safe)
        return {"entries": visible, "total_lines": len(visible)}
    if key == JOBS:
        for field in ("instance_id", "current_owner_instance_id"):
            data.pop(field, None)
        for row in data["latest_runs"] + data["running_jobs"]:
            for name in ("error_message", "result_json", "instance_id", "run_id"):
                row.pop(name, None)
    if key == OUTBOX:
        data.pop("last_dispatch_error", None)
        for row in data["recent_failures"]:
            for name in ("last_error", "locked_by", "id"):
                row.pop(name, None)
    return data
