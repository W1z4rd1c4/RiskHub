"""KRI history bounded context (write-side, workflow-paired with `_deadline_execution`).

Declared caller surface; implementation modules remain package-private. Root
bindings resolve lazily: `_monitoring_status` imports period helpers from here
at module load, and eager re-exports would close an import cycle. Lazy lookup
also keeps `today` patchable at its clock module.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._kri_history.approval_execution import (
        apply_approved_kri_history_correction as apply_approved_kri_history_correction,
    )
    from app.services._kri_history.approval_execution import (
        apply_approved_kri_value_submission as apply_approved_kri_value_submission,
    )
    from app.services._kri_history.approval_execution import (
        record_approved_kri_current_value_edit as record_approved_kri_current_value_edit,
    )
    from app.services._kri_history.clock import today as today
    from app.services._kri_history.constants import REPORTING_GRACE_DAYS as REPORTING_GRACE_DAYS
    from app.services._kri_history.direct_application import visible_linked_vendors as visible_linked_vendors
    from app.services._kri_history.governance import (
        build_kri_value_history_activity_changes as build_kri_value_history_activity_changes,
    )
    from app.services._kri_history.governance import correct_kri_history_governance as correct_kri_history_governance
    from app.services._kri_history.governance import list_kri_history_projection as list_kri_history_projection
    from app.services._kri_history.governance import record_kri_value_governance as record_kri_value_governance
    from app.services._kri_history.periods import due_date as due_date
    from app.services._kri_history.periods import is_period_end_boundary as is_period_end_boundary
    from app.services._kri_history.periods import latest_closed_period_for_date as latest_closed_period_for_date
    from app.services._kri_history.periods import never_reported_is_overdue as never_reported_is_overdue
    from app.services._kri_history.periods import overdue_required_period_end as overdue_required_period_end
    from app.services._kri_history.periods import period_bounds_for_date as period_bounds_for_date
    from app.services._kri_history.service import KRIHistoryService as KRIHistoryService
    from app.services._kri_history.workflow import can_request_history_correction as can_request_history_correction
    from app.services._kri_history.workflow import (
        is_kri_or_parent_risk_archived as is_kri_or_parent_risk_archived,
    )

CALLER_EXPORTS = {
    "KRIHistoryService": ("kri_read_adapter", "service"),
    "REPORTING_GRACE_DAYS": ("service",),
    "apply_approved_kri_history_correction": ("service",),
    "apply_approved_kri_value_submission": ("service",),
    "build_kri_value_history_activity_changes": ("service",),
    "can_request_history_correction": ("service",),
    "correct_kri_history_governance": ("endpoint", "service"),
    "due_date": ("service",),
    "is_kri_or_parent_risk_archived": ("service",),
    "is_period_end_boundary": ("service",),
    "latest_closed_period_for_date": ("service",),
    "list_kri_history_projection": ("endpoint", "service"),
    "never_reported_is_overdue": ("service",),
    "overdue_required_period_end": ("service",),
    "period_bounds_for_date": ("service",),
    "record_approved_kri_current_value_edit": ("service",),
    "record_kri_value_governance": ("endpoint", "service"),
    "today": ("service",),
    "visible_linked_vendors": ("kri_read_adapter", "service"),
}
CALLER_ROLES = {
    "app.api.v1.endpoints.kris.crud.breaches": "kri_read_adapter",
    "app.api.v1.endpoints.kris.crud.detail": "kri_read_adapter",
    "app.api.v1.endpoints.kris.crud.due_soon": "kri_read_adapter",
    "app.api.v1.endpoints.kris.crud.overdue": "kri_read_adapter",
}
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "KRIHistoryService": lambda: import_module("app.services._kri_history.service").KRIHistoryService,
    "REPORTING_GRACE_DAYS": lambda: import_module("app.services._kri_history.constants").REPORTING_GRACE_DAYS,
    "apply_approved_kri_history_correction": lambda: import_module(
        "app.services._kri_history.approval_execution"
    ).apply_approved_kri_history_correction,
    "apply_approved_kri_value_submission": lambda: import_module(
        "app.services._kri_history.approval_execution"
    ).apply_approved_kri_value_submission,
    "build_kri_value_history_activity_changes": lambda: import_module(
        "app.services._kri_history.governance"
    ).build_kri_value_history_activity_changes,
    "can_request_history_correction": lambda: import_module(
        "app.services._kri_history.workflow"
    ).can_request_history_correction,
    "correct_kri_history_governance": lambda: import_module(
        "app.services._kri_history.governance"
    ).correct_kri_history_governance,
    "due_date": lambda: import_module("app.services._kri_history.periods").due_date,
    "is_kri_or_parent_risk_archived": lambda: import_module(
        "app.services._kri_history.workflow"
    ).is_kri_or_parent_risk_archived,
    "is_period_end_boundary": lambda: import_module("app.services._kri_history.periods").is_period_end_boundary,
    "latest_closed_period_for_date": lambda: import_module(
        "app.services._kri_history.periods"
    ).latest_closed_period_for_date,
    "list_kri_history_projection": lambda: import_module(
        "app.services._kri_history.governance"
    ).list_kri_history_projection,
    "never_reported_is_overdue": lambda: import_module("app.services._kri_history.periods").never_reported_is_overdue,
    "overdue_required_period_end": lambda: import_module(
        "app.services._kri_history.periods"
    ).overdue_required_period_end,
    "period_bounds_for_date": lambda: import_module("app.services._kri_history.periods").period_bounds_for_date,
    "record_approved_kri_current_value_edit": lambda: import_module(
        "app.services._kri_history.approval_execution"
    ).record_approved_kri_current_value_edit,
    "record_kri_value_governance": lambda: import_module(
        "app.services._kri_history.governance"
    ).record_kri_value_governance,
    "today": lambda: import_module("app.services._kri_history.clock").today,
    "visible_linked_vendors": lambda: import_module(
        "app.services._kri_history.direct_application"
    ).visible_linked_vendors,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
