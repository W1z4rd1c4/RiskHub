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

_BINDINGS = {
    "ISSUE_GROUP_NO_PROCESS": ("app.services._issue_register.grouping", "ISSUE_GROUP_NO_PROCESS"),
    "ISSUE_GROUP_UNCATEGORIZED": ("app.services._issue_register.grouping", "ISSUE_GROUP_UNCATEGORIZED"),
    "ISSUE_GROUP_UNKNOWN_DEPARTMENT": ("app.services._issue_register.grouping", "ISSUE_GROUP_UNKNOWN_DEPARTMENT"),
    "ISSUE_GROUP_UNKNOWN_RISK_TYPE": ("app.services._issue_register.grouping", "ISSUE_GROUP_UNKNOWN_RISK_TYPE"),
    "ISSUE_GROUP_UNLINKED_VENDOR": ("app.services._issue_register.grouping", "ISSUE_GROUP_UNLINKED_VENDOR"),
    "ISSUE_SQL_GROUPS": ("app.services._issue_register.grouping", "ISSUE_SQL_GROUPS"),
    "issue_group_entries": ("app.services._issue_register.grouping", "issue_group_entries"),
    "issue_group_fallback_value": ("app.services._issue_register.grouping", "issue_group_fallback_value"),
    "issue_group_filter": ("app.services._issue_register.grouping", "issue_group_filter"),
    "issue_risk_context_subquery": ("app.services._issue_register.grouping", "issue_risk_context_subquery"),
    "issue_vendor_context_subquery": ("app.services._issue_register.grouping", "issue_vendor_context_subquery"),
    "load_issue_sql_groups": ("app.services._issue_register.grouping", "load_issue_sql_groups"),
    "source_type_value": ("app.services._issue_register.constants", "source_type_value"),
    "IssueLinkedVisibility": ("app.services._issue_register.linked_context", "IssueLinkedVisibility"),
    "build_issue_linked_visibility": ("app.services._issue_register.linked_context", "build_issue_linked_visibility"),
    "issue_source_link": ("app.services._issue_register.linked_context", "issue_source_link"),
    "link_display": ("app.services._issue_register.linked_context", "link_display"),
    "link_matches_issue_source": ("app.services._issue_register.linked_context", "link_matches_issue_source"),
    "serialize_issue_read_for_actor": ("app.services._issue_register.projection", "serialize_issue_read_for_actor"),
    "serialize_issue_summaries_for_actor": (
        "app.services._issue_register.projection",
        "serialize_issue_summaries_for_actor",
    ),
    "active_exception": ("app.services._issue_register.serialization", "active_exception"),
    "serialize_exception_with_user_names": (
        "app.services._issue_register.serialization",
        "serialize_exception_with_user_names",
    ),
    "serialize_issue_link": ("app.services._issue_register.serialization", "serialize_issue_link"),
    "ResolvedIssueSource": ("app.services._issue_register.source_mutation", "ResolvedIssueSource"),
    "clear_issue_source_links": ("app.services._issue_register.source_mutation", "clear_issue_source_links"),
    "ensure_issue_source_link": ("app.services._issue_register.source_mutation", "ensure_issue_source_link"),
    "issue_link_department_ids": ("app.services._issue_register.source_mutation", "issue_link_department_ids"),
    "resolve_contextual_issue_source": (
        "app.services._issue_register.source_mutation",
        "resolve_contextual_issue_source",
    ),
    "resolve_issue_source_metadata": ("app.services._issue_register.source_mutation", "resolve_issue_source_metadata"),
    "resolve_vendor_department_and_access": (
        "app.services._issue_register.source_mutation",
        "resolve_vendor_department_and_access",
    ),
}
__all__ = list(_BINDINGS)


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _BINDINGS[name]
    return getattr(import_module(module_name), attribute_name)
