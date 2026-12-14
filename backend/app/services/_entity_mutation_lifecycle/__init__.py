"""Risk, Control and KRI create/update/archive/restore lifecycle.

Declared caller surface; implementation modules remain package-private.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from app.services._entity_mutation_lifecycle.lifecycle import (
    archive_control_detail,
    archive_kri_detail,
    archive_risk_detail,
    create_control_detail,
    create_kri_detail,
    create_risk_detail,
    restore_control_detail,
    restore_kri_detail,
    restore_risk_detail,
    update_control_detail,
    update_kri_detail,
    update_risk_detail,
)

if TYPE_CHECKING:
    from app.services._entity_mutation_lifecycle.archive_plans import (
        archive_control_no_commit as archive_control_no_commit,
    )
    from app.services._entity_mutation_lifecycle.archive_plans import archive_kri_no_commit as archive_kri_no_commit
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

__all__ = [
    "archive_control_detail",
    "archive_control_no_commit",
    "archive_kri_detail",
    "archive_kri_no_commit",
    "archive_risk_detail",
    "archive_risk_no_commit",
    "assert_can_request_delete_control",
    "assert_can_request_delete_kri",
    "assert_can_request_delete_risk",
    "create_control_detail",
    "create_kri_detail",
    "create_risk_detail",
    "restore_control_detail",
    "restore_kri_detail",
    "restore_risk_detail",
    "update_control_detail",
    "update_kri_detail",
    "update_risk_detail",
]

_BINDINGS = {
    "archive_control_no_commit": ("app.services._entity_mutation_lifecycle.archive_plans", "archive_control_no_commit"),
    "archive_kri_no_commit": ("app.services._entity_mutation_lifecycle.archive_plans", "archive_kri_no_commit"),
    "archive_risk_no_commit": ("app.services._entity_mutation_lifecycle.archive_plans", "archive_risk_no_commit"),
    "assert_can_request_delete_control": (
        "app.services._entity_mutation_lifecycle.archive_plans",
        "assert_can_request_delete_control",
    ),
    "assert_can_request_delete_kri": (
        "app.services._entity_mutation_lifecycle.archive_plans",
        "assert_can_request_delete_kri",
    ),
    "assert_can_request_delete_risk": (
        "app.services._entity_mutation_lifecycle.archive_plans",
        "assert_can_request_delete_risk",
    ),
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = _BINDINGS[name]
    return getattr(import_module(module_name), attribute_name)
