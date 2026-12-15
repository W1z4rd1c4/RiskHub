"""Issue register projections and source links: one declared caller surface, lazily bound."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._issue_register.constants import source_type_value as source_type_value
    from app.services._issue_register.grouping import ISSUE_GROUP_NO_PROCESS as ISSUE_GROUP_NO_PROCESS
    from app.services._issue_register.grouping import ISSUE_GROUP_UNCATEGORIZED as ISSUE_GROUP_UNCATEGORIZED
    from app.services._issue_register.grouping import ISSUE_GROUP_UNKNOWN_DEPARTMENT as ISSUE_GROUP_UNKNOWN_DEPARTMENT
    from app.services._issue_register.grouping import ISSUE_GROUP_UNKNOWN_RISK_TYPE as ISSUE_GROUP_UNKNOWN_RISK_TYPE
    from app.services._issue_register.grouping import ISSUE_GROUP_UNLINKED_VENDOR as ISSUE_GROUP_UNLINKED_VENDOR
    from app.services._issue_register.grouping import ISSUE_SQL_GROUPS as ISSUE_SQL_GROUPS
    from app.services._issue_register.grouping import issue_group_entries as issue_group_entries
    from app.services._issue_register.grouping import issue_group_fallback_value as issue_group_fallback_value
    from app.services._issue_register.grouping import issue_group_filter as issue_group_filter
    from app.services._issue_register.grouping import issue_risk_context_subquery as issue_risk_context_subquery
    from app.services._issue_register.grouping import issue_vendor_context_subquery as issue_vendor_context_subquery
    from app.services._issue_register.grouping import load_issue_sql_groups as load_issue_sql_groups
    from app.services._issue_register.linked_context import IssueLinkedVisibility as IssueLinkedVisibility
    from app.services._issue_register.linked_context import (
        build_issue_linked_visibility as build_issue_linked_visibility,
    )
    from app.services._issue_register.linked_context import issue_source_link as issue_source_link
    from app.services._issue_register.linked_context import link_display as link_display
    from app.services._issue_register.linked_context import link_matches_issue_source as link_matches_issue_source
    from app.services._issue_register.projection import serialize_issue_read_for_actor as serialize_issue_read_for_actor
    from app.services._issue_register.projection import (
        serialize_issue_summaries_for_actor as serialize_issue_summaries_for_actor,
    )
    from app.services._issue_register.serialization import active_exception as active_exception
    from app.services._issue_register.serialization import (
        serialize_exception_with_user_names as serialize_exception_with_user_names,
    )
    from app.services._issue_register.serialization import serialize_issue_link as serialize_issue_link
    from app.services._issue_register.source_mutation import ResolvedIssueSource as ResolvedIssueSource
    from app.services._issue_register.source_mutation import clear_issue_source_links as clear_issue_source_links
    from app.services._issue_register.source_mutation import ensure_issue_source_link as ensure_issue_source_link
    from app.services._issue_register.source_mutation import issue_link_department_ids as issue_link_department_ids
    from app.services._issue_register.source_mutation import (
        resolve_contextual_issue_source as resolve_contextual_issue_source,
    )
    from app.services._issue_register.source_mutation import (
        resolve_issue_source_metadata as resolve_issue_source_metadata,
    )
    from app.services._issue_register.source_mutation import (
        resolve_vendor_department_and_access as resolve_vendor_department_and_access,
    )

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "ISSUE_GROUP_NO_PROCESS": ("service",),
    "ISSUE_GROUP_UNCATEGORIZED": ("service",),
    "ISSUE_GROUP_UNKNOWN_DEPARTMENT": ("service",),
    "ISSUE_GROUP_UNKNOWN_RISK_TYPE": ("service",),
    "ISSUE_GROUP_UNLINKED_VENDOR": ("service",),
    "ISSUE_SQL_GROUPS": ("service",),
    "issue_group_entries": ("service",),
    "issue_group_fallback_value": ("service",),
    "issue_group_filter": ("service",),
    "issue_risk_context_subquery": ("service",),
    "issue_vendor_context_subquery": ("service",),
    "load_issue_sql_groups": ("service",),
    "source_type_value": ("service",),
    "IssueLinkedVisibility": ("service",),
    "build_issue_linked_visibility": ("service",),
    "issue_source_link": ("service", "link_adapter"),
    "link_display": ("service",),
    "link_matches_issue_source": ("service", "link_adapter"),
    "serialize_issue_read_for_actor": ("service", "endpoint"),
    "serialize_issue_summaries_for_actor": ("service",),
    "active_exception": ("service",),
    "serialize_exception_with_user_names": ("service",),
    "serialize_issue_link": ("service", "link_adapter"),
    "ResolvedIssueSource": ("service",),
    "clear_issue_source_links": ("service",),
    "ensure_issue_source_link": ("service",),
    "issue_link_department_ids": ("service",),
    "resolve_contextual_issue_source": ("service",),
    "resolve_issue_source_metadata": ("service",),
    "resolve_vendor_department_and_access": ("service", "link_adapter"),
}
CALLER_ROLES = {
    "app.api.v1.endpoints.issues.links": "link_adapter",
}
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "ISSUE_GROUP_NO_PROCESS": lambda: import_module("app.services._issue_register.grouping").ISSUE_GROUP_NO_PROCESS,
    "ISSUE_GROUP_UNCATEGORIZED": lambda: import_module(
        "app.services._issue_register.grouping"
    ).ISSUE_GROUP_UNCATEGORIZED,
    "ISSUE_GROUP_UNKNOWN_DEPARTMENT": lambda: import_module(
        "app.services._issue_register.grouping"
    ).ISSUE_GROUP_UNKNOWN_DEPARTMENT,
    "ISSUE_GROUP_UNKNOWN_RISK_TYPE": lambda: import_module(
        "app.services._issue_register.grouping"
    ).ISSUE_GROUP_UNKNOWN_RISK_TYPE,
    "ISSUE_GROUP_UNLINKED_VENDOR": lambda: import_module(
        "app.services._issue_register.grouping"
    ).ISSUE_GROUP_UNLINKED_VENDOR,
    "ISSUE_SQL_GROUPS": lambda: import_module("app.services._issue_register.grouping").ISSUE_SQL_GROUPS,
    "issue_group_entries": lambda: import_module("app.services._issue_register.grouping").issue_group_entries,
    "issue_group_fallback_value": lambda: import_module(
        "app.services._issue_register.grouping"
    ).issue_group_fallback_value,
    "issue_group_filter": lambda: import_module("app.services._issue_register.grouping").issue_group_filter,
    "issue_risk_context_subquery": lambda: import_module(
        "app.services._issue_register.grouping"
    ).issue_risk_context_subquery,
    "issue_vendor_context_subquery": lambda: import_module(
        "app.services._issue_register.grouping"
    ).issue_vendor_context_subquery,
    "load_issue_sql_groups": lambda: import_module("app.services._issue_register.grouping").load_issue_sql_groups,
    "source_type_value": lambda: import_module("app.services._issue_register.constants").source_type_value,
    "IssueLinkedVisibility": lambda: import_module("app.services._issue_register.linked_context").IssueLinkedVisibility,
    "build_issue_linked_visibility": lambda: import_module(
        "app.services._issue_register.linked_context"
    ).build_issue_linked_visibility,
    "issue_source_link": lambda: import_module("app.services._issue_register.linked_context").issue_source_link,
    "link_display": lambda: import_module("app.services._issue_register.linked_context").link_display,
    "link_matches_issue_source": lambda: import_module(
        "app.services._issue_register.linked_context"
    ).link_matches_issue_source,
    "serialize_issue_read_for_actor": lambda: import_module(
        "app.services._issue_register.projection"
    ).serialize_issue_read_for_actor,
    "serialize_issue_summaries_for_actor": lambda: import_module(
        "app.services._issue_register.projection"
    ).serialize_issue_summaries_for_actor,
    "active_exception": lambda: import_module("app.services._issue_register.serialization").active_exception,
    "serialize_exception_with_user_names": lambda: import_module(
        "app.services._issue_register.serialization"
    ).serialize_exception_with_user_names,
    "serialize_issue_link": lambda: import_module("app.services._issue_register.serialization").serialize_issue_link,
    "ResolvedIssueSource": lambda: import_module("app.services._issue_register.source_mutation").ResolvedIssueSource,
    "clear_issue_source_links": lambda: import_module(
        "app.services._issue_register.source_mutation"
    ).clear_issue_source_links,
    "ensure_issue_source_link": lambda: import_module(
        "app.services._issue_register.source_mutation"
    ).ensure_issue_source_link,
    "issue_link_department_ids": lambda: import_module(
        "app.services._issue_register.source_mutation"
    ).issue_link_department_ids,
    "resolve_contextual_issue_source": lambda: import_module(
        "app.services._issue_register.source_mutation"
    ).resolve_contextual_issue_source,
    "resolve_issue_source_metadata": lambda: import_module(
        "app.services._issue_register.source_mutation"
    ).resolve_issue_source_metadata,
    "resolve_vendor_department_and_access": lambda: import_module(
        "app.services._issue_register.source_mutation"
    ).resolve_vendor_department_and_access,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
