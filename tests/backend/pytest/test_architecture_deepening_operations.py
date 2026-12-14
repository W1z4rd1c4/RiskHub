"""Architecture deepening locks for family C: configuration, issues, vendors, deadlines,
inbox, activity log and admin telemetry."""

from __future__ import annotations

import ast
import importlib
import inspect
from types import ModuleType

import pytest

from tests.backend.pytest._architecture_deepening_support import (
    REPO_ROOT,
    _defined_class_names,
    _defined_function_names,
    _operation_path,
    _source,
)
from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

pytestmark = pytest.mark.contract


def _dependency_rule_errors(
    caller: str,
    package: str,
    names: tuple[str, ...],
    *,
    source: str | None = None,
    module: ModuleType | None = None,
) -> list[str]:
    """Import rule: `caller` takes `names` from `package`'s declared surface, not a leaf and not a copy."""
    module = module or importlib.import_module(caller)
    source = inspect.getsource(module) if source is None else source
    surfaces = load_surfaces(REPO_ROOT)
    surface = next(surface for surface in surfaces if surface.package == package)
    errors = violations(source, caller, surfaces)
    imported = {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module == package
        for alias in node.names
    }
    root = importlib.import_module(package)
    for name in names:
        if name not in imported:
            errors.append(f"{caller} does not import {name} from {package}")
        if surface.role(caller) not in surface.exports.get(name, ()):
            errors.append(f"{package} does not declare {name} for {caller}")
        if getattr(module, name, None) is not getattr(root, name):
            errors.append(f"{caller}.{name} is not {package}.{name}")
    return errors


ISSUE_REGISTER_SOURCE_CONTRACT = (
    ("app.services._issue_workflow.execution", ("resolve_contextual_issue_source",)),
    (
        "app.services._issue_workflow.source_validation",
        ("clear_issue_source_links", "ensure_issue_source_link", "resolve_issue_source_metadata"),
    ),
)
VENDOR_GOVERNANCE_LINK_AUTHORITY = ("create_vendor_link", "delete_vendor_link", "require_vendor_access")


def test_corrective_architecture_gate_rejects_shallow_split_modules_operations() -> None:
    issue_route_source = _source("backend/app/api/v1/endpoints/issues/crud/list.py")
    for leaked_listing_detail in (
        "async def load_sql_groups",
        "async def build_sql_group_filter",
        "def build_in_memory_grouped_page",
        "sortable_fields =",
        "select(Issue)",
        "can_read_risk_id",
        "issue_group_filter(",
    ):
        assert leaked_listing_detail not in issue_route_source

    update_plan_source = _source("backend/app/services/_issue_workflow/update_plans.py")
    for leaked_execution_detail in ("await db.commit()", "serialize_issue_read_for_actor", "setattr(issue"):
        assert leaked_execution_detail not in update_plan_source
    assert "IssueUpdatePlan(" in update_plan_source
    lifecycle_source = _source("backend/app/services/_issue_workflow/lifecycle.py")
    assert "def _select_exception_for_approval" not in lifecycle_source
    assert "def _select_exception_for_revocation" not in lifecycle_source


def test_riskhub_config_routes_use_lifecycle_contracts() -> None:
    from app.api.v1.endpoints.riskhub import approval_scenarios, departments, risk_types, roles
    from app.services._riskhub_config import lifecycle

    assert hasattr(lifecycle, "ConfigEntityDefinition")
    assert hasattr(lifecycle, "ConfigLifecycleOutcome")
    assert hasattr(lifecycle, "ConfigAuditPlan")
    assert hasattr(lifecycle, "build_config_audit_plan")
    assert hasattr(lifecycle, "run_config_create")
    assert hasattr(lifecycle, "run_config_update")
    assert hasattr(lifecycle, "run_config_delete")
    assert hasattr(lifecycle, "run_config_restore")

    route_source = (
        inspect.getsource(roles)
        + inspect.getsource(departments)
        + inspect.getsource(risk_types)
        + inspect.getsource(approval_scenarios)
    )
    for lifecycle_function in (
        "run_config_create",
        "run_config_update",
        "run_config_delete",
        "run_config_restore",
    ):
        assert lifecycle_function in route_source


def test_global_config_routes_use_config_lifecycle() -> None:
    from app.api.v1.endpoints.riskhub import global_config as route_module
    from app.services._riskhub_config import global_config

    assert {
        "list_all_global_configs",
        "list_global_config_category",
        "update_global_config",
    } <= _defined_function_names("backend/app/services/_riskhub_config/global_config.py")

    route_source = inspect.getsource(route_module)
    for service_function in (
        "list_all_global_configs",
        "list_global_config_category",
        "update_global_config",
    ):
        assert service_function in route_source
        assert hasattr(global_config, service_function)

    for route_owned_detail in (
        "select(GlobalConfig)",
        "build_change_set(",
        "await log_activity(",
        "await db.commit()",
        "GlobalConfigRead(",
    ):
        assert route_owned_detail not in route_source


def test_issue_routes_use_issue_register_linked_context_contracts() -> None:
    from app.api.v1.endpoints.issues.crud import contextual, create
    from app.services._issue_register import linked_context, source_mutation

    assert hasattr(linked_context, "IssueLinkedVisibility")
    assert hasattr(source_mutation, "resolve_issue_source_metadata")
    assert hasattr(source_mutation, "resolve_contextual_issue_source")
    assert hasattr(source_mutation, "ensure_issue_source_link")

    route_source = inspect.getsource(create) + inspect.getsource(contextual)
    assert "create_issue_detail" in route_source
    assert "create_contextual_issue_detail" in route_source
    # Dependency rule: issue workflow takes the register's source contract through its declared names.
    for caller, names in ISSUE_REGISTER_SOURCE_CONTRACT:
        assert _dependency_rule_errors(caller, "app.services._issue_register", names) == []


def test_vendor_link_services_use_vendor_governance_modules() -> None:
    from app.services import _register_listings as vendor_listing
    from app.services._vendor_governance import links, reports
    from app.services._vendor_links import workflow

    assert hasattr(links, "create_vendor_link")
    assert hasattr(links, "delete_vendor_link")
    assert callable(vendor_listing.list_vendor_governance)
    assert hasattr(reports, "annual_report_rows")

    service_source = inspect.getsource(workflow)
    assert "app.api.v1.endpoints" not in service_source
    # Dependency rule: vendor link workflows take vendor governance's link authority through its declared names.
    assert (
        _dependency_rule_errors(
            "app.services._vendor_links.workflow", "app.services._vendor_governance", VENDOR_GOVERNANCE_LINK_AUTHORITY
        )
        == []
    )


def test_vendor_routes_are_adapters_over_vendor_governance() -> None:
    assert {
        "list_vendor_governance",
        "build_vendor_collection_capabilities",
    } <= _defined_function_names(
        _operation_path(
            __import__("app.services._register_listings", fromlist=["list_vendor_governance"]).list_vendor_governance
        )
    )
    assert {
        "create_vendor_detail",
        "read_vendor_detail",
        "update_vendor_detail",
        "archive_vendor_detail",
        "restore_vendor_detail",
    } <= _defined_function_names("backend/app/services/_vendor_governance/lifecycle.py")
    assert {
        "assert_vendor_readable",
        "assert_vendor_update_allowed",
        "assert_vendor_delete_allowed",
    } <= _defined_function_names("backend/app/services/_vendor_governance/policy.py")
    assert "serialize_vendor_reads" in _defined_function_names("backend/app/services/_vendor_governance/projection.py")

    route_source = _source("backend/app/api/v1/endpoints/vendors/crud.py") + _source(
        "backend/app/api/v1/endpoints/vendors/lifecycle.py"
    )
    for leaked_implementation_detail in (
        "async def serialize_vendors",
        "async def serialize_grouped_vendors",
        "await log_activity(",
        "await db.commit()",
        "build_change_set(",
        "select(Vendor)",
    ):
        assert leaked_implementation_detail not in route_source


def test_deadline_services_use_deadline_execution_module() -> None:
    from app.services import issue_deadline_service, kri_deadline_service
    from app.services._deadline_execution import lifecycle

    assert hasattr(lifecycle, "DeadlineNotificationPlan")

    service_source = inspect.getsource(issue_deadline_service) + inspect.getsource(kri_deadline_service)
    assert "from app.services._deadline_execution" in service_source
    assert "from app.services.deadline_notifications" not in service_source
    assert "from app.services.deadline_runner" not in service_source


def test_deadline_execution_module_owns_execution_plans() -> None:
    assert {
        "DeadlineNotificationPlan",
    } <= _defined_class_names("backend/app/services/_deadline_execution/contracts.py")
    assert {
        "has_recent_deadline_notification",
    } <= _defined_function_names("backend/app/services/_deadline_execution/plans.py")
    assert {
        "execute_deadline_notification_plan",
        "run_deadline_items",
    } <= _defined_function_names("backend/app/services/_deadline_execution/executor.py")
    assert "increment_deadline_results" in _defined_function_names(
        "backend/app/services/_deadline_execution/results.py"
    )

    lifecycle_source = _source("backend/app/services/_deadline_execution/lifecycle.py")
    for leaked_implementation_detail in (
        "from app.services.deadline_notifications import",
        "from app.services.deadline_runner import",
        "DeadlineNotificationExecutionPlan",
    ):
        assert leaked_implementation_detail not in lifecycle_source


def test_issue_workflow_routes_use_lifecycle_module() -> None:
    from app.api.v1.endpoints.issues import exceptions, workflow
    from app.api.v1.endpoints.issues.crud import update
    from app.services._issue_workflow import lifecycle

    assert hasattr(lifecycle, "IssueWorkflowOutcome")
    assert hasattr(lifecycle, "IssueUpdatePlan")
    assert hasattr(lifecycle, "IssueExceptionSelection")
    assert hasattr(lifecycle, "IssueOutboxPlan")

    route_source = inspect.getsource(update) + inspect.getsource(workflow) + inspect.getsource(exceptions)

    for lifecycle_function in (
        "update_issue_detail",
        "assign_issue_detail",
        "start_remediation_detail",
        "update_remediation_progress_detail",
        "close_issue_detail",
        "request_exception_detail",
        "approve_exception_detail",
        "revoke_exception_detail",
    ):
        assert lifecycle_function in route_source

    assert "OutboxService.enqueue" not in route_source


def test_issue_workflow_lifecycle_uses_service_owned_helpers() -> None:
    from app.services._issue_workflow import execution, lifecycle, loading, outbox, serialization, source_validation

    assert hasattr(loading, "get_issue_with_relations")
    assert hasattr(loading, "get_writable_issue_or_404")
    assert hasattr(serialization, "serialize_refreshed_issue")
    assert hasattr(outbox, "enqueue_issue_outbox")
    assert hasattr(source_validation, "resolve_issue_source_metadata")

    lifecycle_source = inspect.getsource(lifecycle)
    execution_source = inspect.getsource(execution)
    for module_name in ("loading", "outbox", "serialization", "source_validation"):
        assert f"app.services._issue_workflow.{module_name}" in execution_source

    assert "app.api.v1.endpoints.issues" not in lifecycle_source


def test_issue_workflow_owner_validation_lives_in_dedicated_module() -> None:
    from app.services._issue_workflow import assignment

    source = _source("backend/app/services/_issue_workflow/source_validation.py")
    assert "async def validate_user_exists" not in source
    assert "async def ensure_owner_assignable" not in source

    assert hasattr(assignment, "validate_user_exists")
    assert hasattr(assignment, "ensure_owner_assignable")


def test_issue_workflow_lifecycle_no_longer_owns_update_source_mutation() -> None:
    assert "from app.services._issue_workflow.lifecycle import IssueWorkflowOutcome" not in _source(
        "backend/app/services/_issue_workflow/serialization.py"
    )

    lifecycle_source = _source("backend/app/services/_issue_workflow/lifecycle.py")
    for source_mutation_detail in (
        'if "source_type" in updates or "source_id" in updates:',
        "missing_source_id_for_concrete_switch",
        "clear_issue_source_links(",
        "ensure_issue_source_link(",
        "build_change_set(",
    ):
        assert source_mutation_detail not in lifecycle_source


def test_issue_workflow_lifecycle_delegates_mutation_execution() -> None:
    assert {
        "assign_issue_detail",
        "start_remediation_detail",
        "update_remediation_progress_detail",
        "close_issue_detail",
        "request_exception_detail",
        "approve_exception_detail",
        "revoke_exception_detail",
    } <= _defined_function_names("backend/app/services/_issue_workflow/execution.py")

    lifecycle_source = _source("backend/app/services/_issue_workflow/lifecycle.py")
    assert "IssueWorkflowService." not in lifecycle_source
    assert "db.commit(" not in lifecycle_source
    assert "_serialize_refreshed_issue" not in _defined_function_names(
        "backend/app/services/_issue_workflow/lifecycle.py"
    )
    assert "_enqueue_issue_outbox" not in _defined_function_names("backend/app/services/_issue_workflow/lifecycle.py")


def test_notification_routes_use_inbox_module() -> None:
    from app.api.v1.endpoints import notifications
    from app.services._notification_inbox import lifecycle

    assert hasattr(lifecycle, "NotificationInboxPage")
    assert hasattr(lifecycle, "NotificationReadOutcome")
    assert hasattr(lifecycle, "NotificationPreferenceOutcome")
    assert hasattr(lifecycle, "NotificationInboxOptions")

    route_source = inspect.getsource(notifications)

    for inbox_function in (
        "list_notification_inbox",
        "count_notification_inbox_unread",
        "mark_notification_read",
        "mark_all_notifications_read",
        "read_notification_preferences",
        "update_notification_preferences",
    ):
        assert inbox_function in route_source

    assert "paginate_visible_notifications" not in route_source
    assert "count_visible_unread_notifications" not in route_source


def test_activity_log_routes_use_query_module() -> None:
    assert {
        "ActivityLogQueryCriteria",
    } <= _defined_class_names("backend/app/services/_activity_log_query/criteria.py")
    assert {
        "activity_log_capabilities",
        "activity_log_department_scope",
    } <= _defined_function_names("backend/app/services/_activity_log_query/policy.py")
    assert {
        "list_activity_log_entries",
        "list_activity_log_entity_types",
        "list_activity_log_actions",
    } <= _defined_function_names("backend/app/services/_activity_log_query/query.py")
    assert "build_activity_log_response" in _defined_function_names(
        "backend/app/services/_activity_log_query/projection.py"
    )

    route_source = _source("backend/app/api/v1/endpoints/activity_log.py")
    for leaked_query_detail in (
        "select(ActivityLog)",
        "ActivityLog.description.ilike",
        "select(func.count())",
        "ActivityLogRead.model_validate",
        "get_user_department_ids(",
    ):
        assert leaked_query_detail not in route_source


def test_admin_console_routes_use_telemetry_composition_module() -> None:
    from app.api.v1.endpoints.admin import sessions, system_status
    from app.services._admin_telemetry import lifecycle

    assert hasattr(lifecycle, "SystemHealthSnapshot")
    assert hasattr(lifecycle, "SchedulerStatusSnapshot")
    assert hasattr(lifecycle, "OutboxStatusSnapshot")
    assert hasattr(lifecycle, "SystemStatsSnapshot")
    assert hasattr(lifecycle, "AdminOperationOutcome")

    route_source = "\n".join(
        (
            inspect.getsource(system_status),
            inspect.getsource(sessions),
        )
    )

    for telemetry_function in (
        "build_system_health_snapshot",
        "build_scheduler_status_snapshot",
        "build_outbox_status_snapshot",
        "build_system_stats_snapshot",
        "revoke_admin_user_sessions",
    ):
        assert telemetry_function in route_source

    for route_owned_query in (
        "select(SchedulerJobRun)",
        "select(func.count()).select_from(OutboxEvent)",
        "revoke_user_sessions(",
    ):
        assert route_owned_query not in route_source
