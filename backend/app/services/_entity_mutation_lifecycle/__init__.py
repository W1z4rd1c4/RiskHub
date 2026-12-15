"""Risk, Control and KRI create/update/archive/restore lifecycle.

Declared caller surface; implementation modules remain package-private.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._entity_mutation_lifecycle.archive_plans import archive_control_detail as archive_control_detail
    from app.services._entity_mutation_lifecycle.archive_plans import (
        archive_control_no_commit as archive_control_no_commit,
    )
    from app.services._entity_mutation_lifecycle.archive_plans import archive_kri_detail as archive_kri_detail
    from app.services._entity_mutation_lifecycle.archive_plans import archive_kri_no_commit as archive_kri_no_commit
    from app.services._entity_mutation_lifecycle.archive_plans import archive_risk_detail as archive_risk_detail
    from app.services._entity_mutation_lifecycle.archive_plans import archive_risk_no_commit as archive_risk_no_commit
    from app.services._entity_mutation_lifecycle.archive_plans import (
        assert_can_request_delete_control as assert_can_request_delete_control,
    )
    from app.services._entity_mutation_lifecycle.archive_plans import (
        assert_can_request_delete_kri as assert_can_request_delete_kri,
    )
    from app.services._entity_mutation_lifecycle.archive_plans import (
        assert_can_request_delete_risk as assert_can_request_delete_risk,
    )
    from app.services._entity_mutation_lifecycle.lifecycle import create_control_detail as create_control_detail
    from app.services._entity_mutation_lifecycle.lifecycle import create_kri_detail as create_kri_detail
    from app.services._entity_mutation_lifecycle.lifecycle import create_risk_detail as create_risk_detail
    from app.services._entity_mutation_lifecycle.lifecycle import restore_control_detail as restore_control_detail
    from app.services._entity_mutation_lifecycle.lifecycle import restore_kri_detail as restore_kri_detail
    from app.services._entity_mutation_lifecycle.lifecycle import restore_risk_detail as restore_risk_detail
    from app.services._entity_mutation_lifecycle.lifecycle import update_control_detail as update_control_detail
    from app.services._entity_mutation_lifecycle.lifecycle import update_kri_detail as update_kri_detail
    from app.services._entity_mutation_lifecycle.lifecycle import update_risk_detail as update_risk_detail

CALLER_EXPORTS = {
    "archive_control_detail": ("endpoint", "service"),
    "archive_control_no_commit": ("service",),
    "archive_kri_detail": ("endpoint", "service"),
    "archive_kri_no_commit": ("service",),
    "archive_risk_detail": ("endpoint", "service"),
    "archive_risk_no_commit": ("service",),
    "assert_can_request_delete_control": ("service",),
    "assert_can_request_delete_kri": ("service",),
    "assert_can_request_delete_risk": ("service",),
    "create_control_detail": ("endpoint", "service"),
    "create_kri_detail": ("endpoint", "service"),
    "create_risk_detail": ("endpoint", "service"),
    "restore_control_detail": ("endpoint", "service"),
    "restore_kri_detail": ("endpoint", "service"),
    "restore_risk_detail": ("endpoint", "service"),
    "update_control_detail": ("endpoint", "service"),
    "update_kri_detail": ("endpoint", "service"),
    "update_risk_detail": ("endpoint", "service"),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "archive_control_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).archive_control_detail,
    "archive_control_no_commit": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).archive_control_no_commit,
    "archive_kri_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).archive_kri_detail,
    "archive_kri_no_commit": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).archive_kri_no_commit,
    "archive_risk_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).archive_risk_detail,
    "archive_risk_no_commit": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).archive_risk_no_commit,
    "assert_can_request_delete_control": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).assert_can_request_delete_control,
    "assert_can_request_delete_kri": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).assert_can_request_delete_kri,
    "assert_can_request_delete_risk": lambda: import_module(
        "app.services._entity_mutation_lifecycle.archive_plans"
    ).assert_can_request_delete_risk,
    "create_control_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.lifecycle"
    ).create_control_detail,
    "create_kri_detail": lambda: import_module("app.services._entity_mutation_lifecycle.lifecycle").create_kri_detail,
    "create_risk_detail": lambda: import_module("app.services._entity_mutation_lifecycle.lifecycle").create_risk_detail,
    "restore_control_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.lifecycle"
    ).restore_control_detail,
    "restore_kri_detail": lambda: import_module("app.services._entity_mutation_lifecycle.lifecycle").restore_kri_detail,
    "restore_risk_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.lifecycle"
    ).restore_risk_detail,
    "update_control_detail": lambda: import_module(
        "app.services._entity_mutation_lifecycle.lifecycle"
    ).update_control_detail,
    "update_kri_detail": lambda: import_module("app.services._entity_mutation_lifecycle.lifecycle").update_kri_detail,
    "update_risk_detail": lambda: import_module("app.services._entity_mutation_lifecycle.lifecycle").update_risk_detail,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
