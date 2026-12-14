"""Issue workflow lifecycle: one declared caller surface, lazily bound to its modules.

Route-facing orchestration lives in `execution.py`; lifecycle operations are
free functions in the sibling modules.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._issue_workflow.execution import approve_exception_detail as approve_exception_detail
    from app.services._issue_workflow.execution import assign_issue_detail as assign_issue_detail
    from app.services._issue_workflow.execution import close_issue_detail as close_issue_detail
    from app.services._issue_workflow.execution import create_contextual_issue_detail as create_contextual_issue_detail
    from app.services._issue_workflow.execution import create_issue_detail as create_issue_detail
    from app.services._issue_workflow.execution import request_exception_detail as request_exception_detail
    from app.services._issue_workflow.execution import revoke_exception_detail as revoke_exception_detail
    from app.services._issue_workflow.execution import start_remediation_detail as start_remediation_detail
    from app.services._issue_workflow.execution import update_issue_detail as update_issue_detail
    from app.services._issue_workflow.execution import (
        update_remediation_progress_detail as update_remediation_progress_detail,
    )
    from app.services._issue_workflow.loading import get_readable_issue_or_404 as get_readable_issue_or_404
    from app.services._issue_workflow.loading import get_writable_issue_or_404 as get_writable_issue_or_404
    from app.services._issue_workflow.transitions import ensure_issue_not_closed as ensure_issue_not_closed
    from app.services._issue_workflow.transitions import is_remediation_complete as is_remediation_complete
    from app.services._issue_workflow.transitions import status_value as status_value

_BINDINGS = {
    "create_issue_detail": ("app.services._issue_workflow.execution", "create_issue_detail"),
    "create_contextual_issue_detail": ("app.services._issue_workflow.execution", "create_contextual_issue_detail"),
    "update_issue_detail": ("app.services._issue_workflow.execution", "update_issue_detail"),
    "assign_issue_detail": ("app.services._issue_workflow.execution", "assign_issue_detail"),
    "start_remediation_detail": ("app.services._issue_workflow.execution", "start_remediation_detail"),
    "update_remediation_progress_detail": (
        "app.services._issue_workflow.execution",
        "update_remediation_progress_detail",
    ),
    "close_issue_detail": ("app.services._issue_workflow.execution", "close_issue_detail"),
    "request_exception_detail": ("app.services._issue_workflow.execution", "request_exception_detail"),
    "approve_exception_detail": ("app.services._issue_workflow.execution", "approve_exception_detail"),
    "revoke_exception_detail": ("app.services._issue_workflow.execution", "revoke_exception_detail"),
    "get_readable_issue_or_404": ("app.services._issue_workflow.loading", "get_readable_issue_or_404"),
    "get_writable_issue_or_404": ("app.services._issue_workflow.loading", "get_writable_issue_or_404"),
    "ensure_issue_not_closed": ("app.services._issue_workflow.transitions", "ensure_issue_not_closed"),
    "is_remediation_complete": ("app.services._issue_workflow.transitions", "is_remediation_complete"),
    "status_value": ("app.services._issue_workflow.transitions", "status_value"),
}
__all__ = list(_BINDINGS)


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _BINDINGS[name]
    return getattr(import_module(module_name), attribute_name)
