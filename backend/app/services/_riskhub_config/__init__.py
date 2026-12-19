"""Risk Hub configuration lifecycle: one declared caller surface, lazily bound to its modules."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._riskhub_config.approval_scenario_roles import APPROVER_ROLES as APPROVER_ROLES
    from app.services._riskhub_config.approval_scenario_roles import (
        get_approval_scenario_roles as get_approval_scenario_roles,
    )
    from app.services._riskhub_config.approval_scenarios import (
        apply_approval_scenario_changes as apply_approval_scenario_changes,
    )
    from app.services._riskhub_config.approval_scenarios import approval_scenario_to_read as approval_scenario_to_read
    from app.services._riskhub_config.approval_scenarios import (
        load_approval_scenario_for_update as load_approval_scenario_for_update,
    )
    from app.services._riskhub_config.approval_scenarios import (
        validate_fixed_approval_scenario_update as validate_fixed_approval_scenario_update,
    )
    from app.services._riskhub_config.departments import DepartmentDependencyCounts as DepartmentDependencyCounts
    from app.services._riskhub_config.departments import department_create_audit_plan as department_create_audit_plan
    from app.services._riskhub_config.departments import department_delete_audit_plan as department_delete_audit_plan
    from app.services._riskhub_config.departments import department_restore_audit_plan as department_restore_audit_plan
    from app.services._riskhub_config.departments import department_to_read as department_to_read
    from app.services._riskhub_config.departments import department_update_audit_plan as department_update_audit_plan
    from app.services._riskhub_config.departments import (
        get_department_dependency_counts as get_department_dependency_counts,
    )
    from app.services._riskhub_config.departments import (
        get_department_dependency_counts_batch as get_department_dependency_counts_batch,
    )
    from app.services._riskhub_config.departments import load_department_for_update as load_department_for_update
    from app.services._riskhub_config.departments import validate_department_manager as validate_department_manager
    from app.services._riskhub_config.global_config import (
        ensure_total_assets_value_config as ensure_total_assets_value_config,
    )
    from app.services._riskhub_config.global_config import list_all_global_configs as list_all_global_configs
    from app.services._riskhub_config.global_config import list_global_config_category as list_global_config_category
    from app.services._riskhub_config.global_config import update_global_config as update_global_config
    from app.services._riskhub_config.lifecycle import ConfigAuditPlan as ConfigAuditPlan
    from app.services._riskhub_config.lifecycle import ConfigLifecycleOutcome as ConfigLifecycleOutcome
    from app.services._riskhub_config.lifecycle import build_config_audit_plan as build_config_audit_plan
    from app.services._riskhub_config.lifecycle import run_config_create as run_config_create
    from app.services._riskhub_config.lifecycle import run_config_delete as run_config_delete
    from app.services._riskhub_config.lifecycle import run_config_noop_update as run_config_noop_update
    from app.services._riskhub_config.lifecycle import run_config_restore as run_config_restore
    from app.services._riskhub_config.lifecycle import run_config_update as run_config_update
    from app.services._riskhub_config.roles import load_role_for_update as load_role_for_update
    from app.services._riskhub_config.roles import role_to_read as role_to_read
    from app.services._riskhub_config.roles import validate_permission_ids as validate_permission_ids

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "APPROVER_ROLES": ("service",),
    "get_approval_scenario_roles": ("service",),
    "apply_approval_scenario_changes": ("service", "config_adapter"),
    "approval_scenario_to_read": ("service", "config_adapter"),
    "load_approval_scenario_for_update": ("service", "config_adapter"),
    "validate_fixed_approval_scenario_update": ("service", "config_adapter"),
    "DepartmentDependencyCounts": ("service",),
    "department_create_audit_plan": ("service", "config_adapter"),
    "department_delete_audit_plan": ("service", "config_adapter"),
    "department_restore_audit_plan": ("service", "config_adapter"),
    "department_to_read": ("service", "config_adapter"),
    "department_update_audit_plan": ("service", "config_adapter"),
    "get_department_dependency_counts": ("service", "config_adapter"),
    "get_department_dependency_counts_batch": ("service", "config_adapter"),
    "load_department_for_update": ("service", "config_adapter"),
    "validate_department_manager": ("service", "config_adapter"),
    "ensure_total_assets_value_config": ("service", "config_adapter"),
    "list_all_global_configs": ("service", "endpoint"),
    "list_global_config_category": ("service", "endpoint"),
    "update_global_config": ("service", "endpoint"),
    "ConfigAuditPlan": ("service",),
    "ConfigLifecycleOutcome": ("service",),
    "build_config_audit_plan": ("service", "config_adapter"),
    "run_config_create": ("service", "config_adapter"),
    "run_config_delete": ("service", "config_adapter"),
    "run_config_noop_update": ("service", "config_adapter"),
    "run_config_restore": ("service", "config_adapter"),
    "run_config_update": ("service", "config_adapter"),
    "load_role_for_update": ("service", "config_adapter"),
    "role_to_read": ("service", "config_adapter"),
    "validate_permission_ids": ("service", "config_adapter"),
}
CALLER_ROLES = {
    "app.api.v1.endpoints.riskhub._shared": "config_adapter",
    "app.api.v1.endpoints.riskhub.approval_scenarios": "config_adapter",
    "app.api.v1.endpoints.riskhub.departments": "config_adapter",
    "app.api.v1.endpoints.riskhub.risk_types": "config_adapter",
    "app.api.v1.endpoints.riskhub.roles": "config_adapter",
}
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "APPROVER_ROLES": lambda: import_module("app.services._riskhub_config.approval_scenario_roles").APPROVER_ROLES,
    "get_approval_scenario_roles": lambda: import_module(
        "app.services._riskhub_config.approval_scenario_roles"
    ).get_approval_scenario_roles,
    "apply_approval_scenario_changes": lambda: import_module(
        "app.services._riskhub_config.approval_scenarios"
    ).apply_approval_scenario_changes,
    "approval_scenario_to_read": lambda: import_module(
        "app.services._riskhub_config.approval_scenarios"
    ).approval_scenario_to_read,
    "load_approval_scenario_for_update": lambda: import_module(
        "app.services._riskhub_config.approval_scenarios"
    ).load_approval_scenario_for_update,
    "validate_fixed_approval_scenario_update": lambda: import_module(
        "app.services._riskhub_config.approval_scenarios"
    ).validate_fixed_approval_scenario_update,
    "DepartmentDependencyCounts": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).DepartmentDependencyCounts,
    "department_create_audit_plan": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).department_create_audit_plan,
    "department_delete_audit_plan": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).department_delete_audit_plan,
    "department_restore_audit_plan": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).department_restore_audit_plan,
    "department_to_read": lambda: import_module("app.services._riskhub_config.departments").department_to_read,
    "department_update_audit_plan": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).department_update_audit_plan,
    "get_department_dependency_counts": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).get_department_dependency_counts,
    "get_department_dependency_counts_batch": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).get_department_dependency_counts_batch,
    "load_department_for_update": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).load_department_for_update,
    "validate_department_manager": lambda: import_module(
        "app.services._riskhub_config.departments"
    ).validate_department_manager,
    "ensure_total_assets_value_config": lambda: import_module(
        "app.services._riskhub_config.global_config"
    ).ensure_total_assets_value_config,
    "list_all_global_configs": lambda: import_module(
        "app.services._riskhub_config.global_config"
    ).list_all_global_configs,
    "list_global_config_category": lambda: import_module(
        "app.services._riskhub_config.global_config"
    ).list_global_config_category,
    "update_global_config": lambda: import_module("app.services._riskhub_config.global_config").update_global_config,
    "ConfigAuditPlan": lambda: import_module("app.services._riskhub_config.lifecycle").ConfigAuditPlan,
    "ConfigLifecycleOutcome": lambda: import_module("app.services._riskhub_config.lifecycle").ConfigLifecycleOutcome,
    "build_config_audit_plan": lambda: import_module("app.services._riskhub_config.lifecycle").build_config_audit_plan,
    "run_config_create": lambda: import_module("app.services._riskhub_config.lifecycle").run_config_create,
    "run_config_delete": lambda: import_module("app.services._riskhub_config.lifecycle").run_config_delete,
    "run_config_noop_update": lambda: import_module("app.services._riskhub_config.lifecycle").run_config_noop_update,
    "run_config_restore": lambda: import_module("app.services._riskhub_config.lifecycle").run_config_restore,
    "run_config_update": lambda: import_module("app.services._riskhub_config.lifecycle").run_config_update,
    "load_role_for_update": lambda: import_module("app.services._riskhub_config.roles").load_role_for_update,
    "role_to_read": lambda: import_module("app.services._riskhub_config.roles").role_to_read,
    "validate_permission_ids": lambda: import_module("app.services._riskhub_config.roles").validate_permission_ids,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
