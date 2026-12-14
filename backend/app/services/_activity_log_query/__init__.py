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

_BINDINGS = {
    "ActivityLogQueryCriteria": ("app.services._activity_log_query.criteria", "ActivityLogQueryCriteria"),
    "build_activity_log_query_criteria": (
        "app.services._activity_log_query.criteria",
        "build_activity_log_query_criteria",
    ),
    "list_activity_log_actions": ("app.services._activity_log_query.query", "list_activity_log_actions"),
    "list_activity_log_actors": ("app.services._activity_log_query.query", "list_activity_log_actors"),
    "list_activity_log_entity_types": ("app.services._activity_log_query.query", "list_activity_log_entity_types"),
    "list_activity_log_entries": ("app.services._activity_log_query.query", "list_activity_log_entries"),
}
__all__ = list(_BINDINGS)


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _BINDINGS[name]
    return getattr(import_module(module_name), attribute_name)
