"""Deadline notification execution: one declared caller surface, lazily bound to its modules."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._deadline_execution.contracts import (
        DeadlineNotificationExecutionPlan as DeadlineNotificationExecutionPlan,
    )
    from app.services._deadline_execution.contracts import DeadlineNotificationPlan as DeadlineNotificationPlan
    from app.services._deadline_execution.contracts import VisibilityCheck as VisibilityCheck
    from app.services._deadline_execution.executor import create_deadline_notification as create_deadline_notification
    from app.services._deadline_execution.executor import (
        execute_deadline_notification_plan as execute_deadline_notification_plan,
    )
    from app.services._deadline_execution.executor import run_deadline_items as run_deadline_items
    from app.services._deadline_execution.plans import (
        DEADLINE_DEDUPE_JITTER_BUFFER as DEADLINE_DEDUPE_JITTER_BUFFER,
    )
    from app.services._deadline_execution.plans import (
        has_recent_deadline_notification as has_recent_deadline_notification,
    )
    from app.services._deadline_execution.results import increment_deadline_results as increment_deadline_results

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "DEADLINE_DEDUPE_JITTER_BUFFER": ("service",),
    "DeadlineNotificationExecutionPlan": ("service",),
    "DeadlineNotificationPlan": ("service",),
    "VisibilityCheck": ("service",),
    "create_deadline_notification": ("service",),
    "execute_deadline_notification_plan": ("service",),
    "has_recent_deadline_notification": ("service",),
    "increment_deadline_results": ("service",),
    "run_deadline_items": ("service",),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "DEADLINE_DEDUPE_JITTER_BUFFER": lambda: import_module(
        "app.services._deadline_execution.plans"
    ).DEADLINE_DEDUPE_JITTER_BUFFER,
    "DeadlineNotificationExecutionPlan": lambda: import_module(
        "app.services._deadline_execution.contracts"
    ).DeadlineNotificationExecutionPlan,
    "DeadlineNotificationPlan": lambda: import_module(
        "app.services._deadline_execution.contracts"
    ).DeadlineNotificationPlan,
    "VisibilityCheck": lambda: import_module("app.services._deadline_execution.contracts").VisibilityCheck,
    "create_deadline_notification": lambda: import_module(
        "app.services._deadline_execution.executor"
    ).create_deadline_notification,
    "execute_deadline_notification_plan": lambda: import_module(
        "app.services._deadline_execution.executor"
    ).execute_deadline_notification_plan,
    "has_recent_deadline_notification": lambda: import_module(
        "app.services._deadline_execution.plans"
    ).has_recent_deadline_notification,
    "increment_deadline_results": lambda: import_module(
        "app.services._deadline_execution.results"
    ).increment_deadline_results,
    "run_deadline_items": lambda: import_module("app.services._deadline_execution.executor").run_deadline_items,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
