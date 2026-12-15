"""Activity log query: one declared caller surface, lazily bound to its modules."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._activity_log_query.criteria import ActivityLogQueryCriteria as ActivityLogQueryCriteria
    from app.services._activity_log_query.criteria import (
        build_activity_log_query_criteria as build_activity_log_query_criteria,
    )
    from app.services._activity_log_query.query import list_activity_log_actions as list_activity_log_actions
    from app.services._activity_log_query.query import list_activity_log_actors as list_activity_log_actors
    from app.services._activity_log_query.query import list_activity_log_entity_types as list_activity_log_entity_types
    from app.services._activity_log_query.query import list_activity_log_entries as list_activity_log_entries

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "ActivityLogQueryCriteria": ("service",),
    "build_activity_log_query_criteria": ("service", "endpoint"),
    "list_activity_log_actions": ("service", "endpoint"),
    "list_activity_log_actors": ("service", "endpoint"),
    "list_activity_log_entity_types": ("service", "endpoint"),
    "list_activity_log_entries": ("service", "endpoint"),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "ActivityLogQueryCriteria": lambda: import_module(
        "app.services._activity_log_query.criteria"
    ).ActivityLogQueryCriteria,
    "build_activity_log_query_criteria": lambda: import_module(
        "app.services._activity_log_query.criteria"
    ).build_activity_log_query_criteria,
    "list_activity_log_actions": lambda: import_module(
        "app.services._activity_log_query.query"
    ).list_activity_log_actions,
    "list_activity_log_actors": lambda: import_module(
        "app.services._activity_log_query.query"
    ).list_activity_log_actors,
    "list_activity_log_entity_types": lambda: import_module(
        "app.services._activity_log_query.query"
    ).list_activity_log_entity_types,
    "list_activity_log_entries": lambda: import_module(
        "app.services._activity_log_query.query"
    ).list_activity_log_entries,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
