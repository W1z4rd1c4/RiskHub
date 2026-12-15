"""Approval execution: authorization, loading, side effects and resolution plans.

`app.services.approval_execution_service` composes these into the approval
resolution operations. Declared caller surface; implementation modules remain
package-private.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._approval_execution.authorization import apply_status_transition as apply_status_transition
    from app.services._approval_execution.authorization import assert_can_approve as assert_can_approve
    from app.services._approval_execution.authorization import assert_can_cancel as assert_can_cancel
    from app.services._approval_execution.authorization import assert_can_reject as assert_can_reject
    from app.services._approval_execution.constants import EDITABLE_FIELDS as EDITABLE_FIELDS
    from app.services._approval_execution.loading import (
        assert_valid_legacy_pending_changes as assert_valid_legacy_pending_changes,
    )
    from app.services._approval_execution.loading import get_approval_department_id as get_approval_department_id
    from app.services._approval_execution.loading import load_approval as load_approval
    from app.services._approval_execution.logging import log_approval_approve as log_approval_approve
    from app.services._approval_execution.privilege_context import PrivilegeContext as PrivilegeContext
    from app.services._approval_execution.privilege_context import get_privilege_context as get_privilege_context
    from app.services._approval_execution.resolution import (
        approval_cancelled_event_plan as approval_cancelled_event_plan,
    )
    from app.services._approval_execution.resolution import (
        approval_escalated_event_plan as approval_escalated_event_plan,
    )
    from app.services._approval_execution.resolution import approval_resolved_event_plan as approval_resolved_event_plan
    from app.services._approval_execution.resolution import (
        finalize_approval_resolution_plan as finalize_approval_resolution_plan,
    )
    from app.services._approval_execution.results import apply_auto_rejection as apply_auto_rejection
    from app.services._approval_execution.side_effects import apply_side_effects as apply_side_effects

CALLER_EXPORTS = {
    "EDITABLE_FIELDS": ("service",),
    "PrivilegeContext": ("endpoint", "service"),
    "apply_auto_rejection": ("service",),
    "apply_side_effects": ("service",),
    "apply_status_transition": ("service",),
    "approval_cancelled_event_plan": ("service",),
    "approval_escalated_event_plan": ("service",),
    "approval_resolved_event_plan": ("service",),
    "assert_can_approve": ("service",),
    "assert_can_cancel": ("service",),
    "assert_can_reject": ("service",),
    "assert_valid_legacy_pending_changes": ("service",),
    "finalize_approval_resolution_plan": ("service",),
    "get_approval_department_id": ("service",),
    "get_privilege_context": ("endpoint", "service"),
    "load_approval": ("service",),
    "log_approval_approve": ("service",),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "EDITABLE_FIELDS": lambda: import_module("app.services._approval_execution.constants").EDITABLE_FIELDS,
    "PrivilegeContext": lambda: import_module("app.services._approval_execution.privilege_context").PrivilegeContext,
    "apply_auto_rejection": lambda: import_module("app.services._approval_execution.results").apply_auto_rejection,
    "apply_side_effects": lambda: import_module("app.services._approval_execution.side_effects").apply_side_effects,
    "apply_status_transition": lambda: import_module(
        "app.services._approval_execution.authorization"
    ).apply_status_transition,
    "approval_cancelled_event_plan": lambda: import_module(
        "app.services._approval_execution.resolution"
    ).approval_cancelled_event_plan,
    "approval_escalated_event_plan": lambda: import_module(
        "app.services._approval_execution.resolution"
    ).approval_escalated_event_plan,
    "approval_resolved_event_plan": lambda: import_module(
        "app.services._approval_execution.resolution"
    ).approval_resolved_event_plan,
    "assert_can_approve": lambda: import_module("app.services._approval_execution.authorization").assert_can_approve,
    "assert_can_cancel": lambda: import_module("app.services._approval_execution.authorization").assert_can_cancel,
    "assert_can_reject": lambda: import_module("app.services._approval_execution.authorization").assert_can_reject,
    "assert_valid_legacy_pending_changes": lambda: import_module(
        "app.services._approval_execution.loading"
    ).assert_valid_legacy_pending_changes,
    "finalize_approval_resolution_plan": lambda: import_module(
        "app.services._approval_execution.resolution"
    ).finalize_approval_resolution_plan,
    "get_approval_department_id": lambda: import_module(
        "app.services._approval_execution.loading"
    ).get_approval_department_id,
    "get_privilege_context": lambda: import_module(
        "app.services._approval_execution.privilege_context"
    ).get_privilege_context,
    "load_approval": lambda: import_module("app.services._approval_execution.loading").load_approval,
    "log_approval_approve": lambda: import_module("app.services._approval_execution.logging").log_approval_approve,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
