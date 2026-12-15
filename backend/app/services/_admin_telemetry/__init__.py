"""Admin console telemetry: one declared caller surface, lazily bound to its modules."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._admin_telemetry.lifecycle import build_outbox_status_snapshot as build_outbox_status_snapshot
    from app.services._admin_telemetry.lifecycle import (
        build_scheduler_status_snapshot as build_scheduler_status_snapshot,
    )
    from app.services._admin_telemetry.lifecycle import build_system_health_snapshot as build_system_health_snapshot
    from app.services._admin_telemetry.lifecycle import build_system_stats_snapshot as build_system_stats_snapshot
    from app.services._admin_telemetry.lifecycle import revoke_admin_user_sessions as revoke_admin_user_sessions
    from app.services._admin_telemetry.projections import serialize_scheduler_run as serialize_scheduler_run

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "build_outbox_status_snapshot": ("service", "endpoint"),
    "build_scheduler_status_snapshot": ("service", "endpoint"),
    "build_system_health_snapshot": ("service", "endpoint"),
    "build_system_stats_snapshot": ("service", "endpoint"),
    "revoke_admin_user_sessions": ("service", "endpoint"),
    "serialize_scheduler_run": ("service",),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "build_outbox_status_snapshot": lambda: import_module(
        "app.services._admin_telemetry.lifecycle"
    ).build_outbox_status_snapshot,
    "build_scheduler_status_snapshot": lambda: import_module(
        "app.services._admin_telemetry.lifecycle"
    ).build_scheduler_status_snapshot,
    "build_system_health_snapshot": lambda: import_module(
        "app.services._admin_telemetry.lifecycle"
    ).build_system_health_snapshot,
    "build_system_stats_snapshot": lambda: import_module(
        "app.services._admin_telemetry.lifecycle"
    ).build_system_stats_snapshot,
    "revoke_admin_user_sessions": lambda: import_module(
        "app.services._admin_telemetry.lifecycle"
    ).revoke_admin_user_sessions,
    "serialize_scheduler_run": lambda: import_module(
        "app.services._admin_telemetry.projections"
    ).serialize_scheduler_run,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
