"""Approval queue: intake, queue reads and approval read projections.

Declared caller surface; implementation modules remain package-private.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._approval_queue.contracts import ApprovalQueuePage as ApprovalQueuePage
    from app.services._approval_queue.contracts import ApprovalQueueProjection as ApprovalQueueProjection
    from app.services._approval_queue.contracts import ApprovalRequestIntakePlan as ApprovalRequestIntakePlan
    from app.services._approval_queue.counts import count_pending_approval_queue as count_pending_approval_queue
    from app.services._approval_queue.delete_context import (
        capture_delete_approval_context as capture_delete_approval_context,
    )
    from app.services._approval_queue.delete_context import (
        compare_delete_approval_context as compare_delete_approval_context,
    )
    from app.services._approval_queue.delete_context import (
        serialize_delete_approval_context as serialize_delete_approval_context,
    )
    from app.services._approval_queue.execution import create_delete_approval_request as create_delete_approval_request
    from app.services._approval_queue.projection import build_approval_read as build_approval_read
    from app.services._approval_queue.projection import (
        build_malformed_governed_terminal_read as build_malformed_governed_terminal_read,
    )
    from app.services._approval_queue.projection import (
        governed_process_actor_safe_labels as governed_process_actor_safe_labels,
    )
    from app.services._approval_queue.projection import (
        legacy_pending_change_actor_safe_labels as legacy_pending_change_actor_safe_labels,
    )
    from app.services._approval_queue.queries import list_approval_queue_page as list_approval_queue_page
    from app.services._approval_queue.queries import list_my_approval_queue_page as list_my_approval_queue_page
    from app.services._approval_queue.threat import (
        live_threat_resolver_approval_ids as live_threat_resolver_approval_ids,
    )
    from app.services._approval_queue.threat import valid_threat_approvals as valid_threat_approvals
    from app.services._approval_queue.vendor import (
        live_vendor_resolver_approval_ids as live_vendor_resolver_approval_ids,
    )
    from app.services._approval_queue.vendor import valid_vendor_approvals as valid_vendor_approvals

CALLER_EXPORTS = {
    "ApprovalQueuePage": ("service",),
    "ApprovalQueueProjection": ("service",),
    "ApprovalRequestIntakePlan": ("service",),
    "build_approval_read": ("approval_read_adapter", "service"),
    "build_malformed_governed_terminal_read": ("approval_read_adapter", "service"),
    "capture_delete_approval_context": ("service",),
    "compare_delete_approval_context": ("service",),
    "count_pending_approval_queue": ("approval_read_adapter", "endpoint", "service"),
    "create_delete_approval_request": ("endpoint", "service"),
    "governed_process_actor_safe_labels": ("approval_read_adapter", "service"),
    "legacy_pending_change_actor_safe_labels": ("approval_read_adapter", "service"),
    "list_approval_queue_page": ("endpoint", "service"),
    "list_my_approval_queue_page": ("approval_read_adapter", "endpoint", "service"),
    "live_threat_resolver_approval_ids": ("service",),
    "live_vendor_resolver_approval_ids": ("service",),
    "serialize_delete_approval_context": ("service",),
    "valid_threat_approvals": ("service",),
    "valid_vendor_approvals": ("service",),
}
CALLER_ROLES = {
    "app.api.v1.endpoints.approvals.detail": "approval_read_adapter",
    "app.api.v1.endpoints.approvals.resolve": "approval_read_adapter",
}
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "ApprovalQueuePage": lambda: import_module("app.services._approval_queue.contracts").ApprovalQueuePage,
    "ApprovalQueueProjection": lambda: import_module("app.services._approval_queue.contracts").ApprovalQueueProjection,
    "ApprovalRequestIntakePlan": lambda: import_module(
        "app.services._approval_queue.contracts"
    ).ApprovalRequestIntakePlan,
    "build_approval_read": lambda: import_module("app.services._approval_queue.projection").build_approval_read,
    "build_malformed_governed_terminal_read": lambda: import_module(
        "app.services._approval_queue.projection"
    ).build_malformed_governed_terminal_read,
    "capture_delete_approval_context": lambda: import_module(
        "app.services._approval_queue.delete_context"
    ).capture_delete_approval_context,
    "compare_delete_approval_context": lambda: import_module(
        "app.services._approval_queue.delete_context"
    ).compare_delete_approval_context,
    "count_pending_approval_queue": lambda: import_module(
        "app.services._approval_queue.counts"
    ).count_pending_approval_queue,
    "create_delete_approval_request": lambda: import_module(
        "app.services._approval_queue.execution"
    ).create_delete_approval_request,
    "governed_process_actor_safe_labels": lambda: import_module(
        "app.services._approval_queue.projection"
    ).governed_process_actor_safe_labels,
    "legacy_pending_change_actor_safe_labels": lambda: import_module(
        "app.services._approval_queue.projection"
    ).legacy_pending_change_actor_safe_labels,
    "list_approval_queue_page": lambda: import_module("app.services._approval_queue.queries").list_approval_queue_page,
    "list_my_approval_queue_page": lambda: import_module(
        "app.services._approval_queue.queries"
    ).list_my_approval_queue_page,
    "live_threat_resolver_approval_ids": lambda: import_module(
        "app.services._approval_queue.threat"
    ).live_threat_resolver_approval_ids,
    "live_vendor_resolver_approval_ids": lambda: import_module(
        "app.services._approval_queue.vendor"
    ).live_vendor_resolver_approval_ids,
    "serialize_delete_approval_context": lambda: import_module(
        "app.services._approval_queue.delete_context"
    ).serialize_delete_approval_context,
    "valid_threat_approvals": lambda: import_module("app.services._approval_queue.threat").valid_threat_approvals,
    "valid_vendor_approvals": lambda: import_module("app.services._approval_queue.vendor").valid_vendor_approvals,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
