"""Architecture deepening locks for family A: approvals and governed mutations."""

from __future__ import annotations

import inspect

import pytest

from tests.backend.pytest._architecture_deepening_support import (
    _defined_function_names,
    _function_body_source,
    _has_varargs_forwarder,
    _imports_relative_module,
    _source,
)

pytestmark = pytest.mark.contract


def test_notification_approval_helpers_no_duplicate_can_view() -> None:
    """S6.5: duplicate can_user_view_approval_resource removed; canonical consumed."""
    import importlib
    import inspect

    helpers = importlib.import_module("app.services._notification_approval_helpers")
    assert not hasattr(helpers, "can_user_view_approval_resource"), (
        "S6.5: duplicate must be deleted from _notification_approval_helpers"
    )
    src = inspect.getsource(helpers.eligible_approval_notification_recipients)
    assert "can_view_approval_resource" in src, (
        "Caller must consume approval_scenario_policy.can_view_approval_resource"
    )


def test_can_resolve_approvals_only_in_policy_or_permissions() -> None:
    """S6.6: can_resolve_approvals calls stay behind the canonical tier helper."""
    import ast
    from pathlib import Path

    repo = Path(__file__).resolve().parents[3]
    backend_app = repo / "backend" / "app"
    allowed = {
        "backend/app/services/approval_scenario_policy.py",
        "backend/app/core/_permissions/evaluation.py",
        "backend/app/core/permissions.py",
    }
    offenders: list[str] = []
    for py in backend_app.rglob("*.py"):
        rel = str(py.relative_to(repo))
        if rel in allowed:
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = (
                fn.id
                if isinstance(fn, ast.Name)
                else fn.attr
                if isinstance(fn, ast.Attribute)
                else None
            )
            if name == "can_resolve_approvals":
                offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "S6.6: can_resolve_approvals() must only be called from approval_scenario_policy "
        "or core.permissions. Offenders:\n  " + "\n  ".join(offenders)
    )


def test_resolve_approval_privilege_tier_canonical() -> None:
    """S6.6: helper exported from approval_scenario_policy."""
    import importlib

    policy = importlib.import_module("app.services.approval_scenario_policy")
    assert hasattr(policy, "resolve_approval_privilege_tier")
    assert hasattr(policy, "ApprovalPrivilegeTier")


def test_fixed_vendor_policy_uses_canonical_approval_authority() -> None:
    """Vendor governance must not create a second direct permission seam."""
    import ast
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[3]
        / "backend/app/services/_governed_mutations/fixed_vendor_policy.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    referenced_names = {
        node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
    }
    assert "can_resolve_approvals" not in referenced_names
    assert "approval_privilege_tier" in referenced_names


def test_entity_mutation_routes_use_lifecycle_interface() -> None:
    from app.api.v1.endpoints.controls.crud import archive as control_archive
    from app.api.v1.endpoints.controls.crud import update as control_update
    from app.api.v1.endpoints.kris.crud import archive as kri_archive
    from app.api.v1.endpoints.kris.crud import update as kri_update
    from app.api.v1.endpoints.risks.crud import archive as risk_archive
    from app.api.v1.endpoints.risks.crud import update as risk_update
    from app.services._entity_mutation_lifecycle import lifecycle

    assert hasattr(lifecycle, "EntityMutationOutcome")

    route_source = (
        inspect.getsource(risk_update)
        + inspect.getsource(risk_archive)
        + inspect.getsource(control_update)
        + inspect.getsource(control_archive)
        + inspect.getsource(kri_update)
        + inspect.getsource(kri_archive)
    )

    for lifecycle_function in (
        "update_risk_detail",
        "archive_risk_detail",
        "update_control_detail",
        "archive_control_detail",
        "update_kri_detail",
        "archive_kri_detail",
    ):
        assert lifecycle_function in route_source

    for approval_choreography in (
        "create_approval_request_with_audit",
        "build_approval_queued_response",
        "load_approval_scenario_policy",
    ):
        assert approval_choreography not in route_source


def test_entity_mutation_lifecycle_uses_split_service_modules() -> None:
    from app.services._entity_mutation_lifecycle import (
        approval_plans,
        archive_plans,
        direct_apply,
        lifecycle,
        policy,
        projection,
    )

    assert hasattr(policy, "assert_no_pending_delete")
    assert hasattr(approval_plans, "create_risk_edit_approval_if_required")
    assert hasattr(direct_apply, "reload_risk_with_relationships")
    assert hasattr(archive_plans, "assert_can_request_delete_risk")
    assert hasattr(projection, "serialize_risk_mutation_response")

    lifecycle_source = inspect.getsource(lifecycle)
    for module_name in ("approval_plans", "archive_plans", "direct_apply", "policy"):
        assert f"app.services._entity_mutation_lifecycle.{module_name}" in lifecycle_source

    direct_apply_source = inspect.getsource(direct_apply)
    assert "app.services._entity_mutation_lifecycle.projection" in direct_apply_source
    assert "app.api.v1.endpoints" not in lifecycle_source


def test_entity_mutation_split_modules_own_implementation() -> None:
    assert not _imports_relative_module(
        "backend/app/services/_entity_mutation_lifecycle/approval_plans.py",
        "lifecycle",
    )
    assert not _has_varargs_forwarder("backend/app/services/_entity_mutation_lifecycle/approval_plans.py")

    assert {
        "create_risk_edit_approval_if_required",
        "create_control_edit_approval_if_required",
        "create_kri_edit_approval_if_required",
    } <= _defined_function_names("backend/app/services/_entity_mutation_lifecycle/approval_plans.py")
    assert {
        "apply_risk_update_directly",
        "apply_control_update_directly",
        "apply_kri_update_directly",
    } <= _defined_function_names("backend/app/services/_entity_mutation_lifecycle/direct_apply.py")
    assert {
        "archive_risk_detail",
        "archive_control_detail",
        "archive_kri_detail",
    } <= _defined_function_names("backend/app/services/_entity_mutation_lifecycle/archive_plans.py")

    lifecycle_helpers = _defined_function_names("backend/app/services/_entity_mutation_lifecycle/lifecycle.py")
    assert "_create_risk_edit_approval_if_required" not in lifecycle_helpers
    assert "_create_control_edit_approval_if_required" not in lifecycle_helpers
    assert "_risk_score_change_set" not in lifecycle_helpers


def test_kri_history_routes_use_governance_interface() -> None:
    from app.api.v1.endpoints.kris import history
    from app.services._kri_history import governance

    assert hasattr(governance, "KriValueGovernanceOutcome")
    assert hasattr(governance, "KriCorrectionExecutionPlan")
    assert hasattr(governance, "KriHistoryProjection")

    route_source = inspect.getsource(history)
    for governance_function in (
        "record_kri_value_governance",
        "list_kri_history_projection",
        "correct_kri_history_governance",
    ):
        assert governance_function in route_source

    for route_owned_choreography in (
        "create_kri_history_correction_approval",
        "load_approval_scenario_policy",
        "build_kri_history_response",
    ):
        assert route_owned_choreography not in route_source


def test_kri_history_uses_service_owned_intake_and_projection() -> None:
    from app.services._kri_history import approval_intake, direct_application, governance, projection

    assert hasattr(approval_intake, "create_kri_submission_approval")
    assert hasattr(approval_intake, "create_kri_history_correction_approval")
    assert hasattr(direct_application, "apply_kri_value_directly")
    assert hasattr(projection, "serialize_kri_history_response")

    service_sources = (
        inspect.getsource(approval_intake)
        + inspect.getsource(direct_application)
        + inspect.getsource(governance)
        + inspect.getsource(projection)
    )
    assert "app.api.v1.endpoints" not in service_sources
    assert "approval_intake" in inspect.getsource(governance)


def test_kri_history_direct_application_and_routes_do_not_use_private_wrappers() -> None:
    direct_path = "backend/app/services/_kri_history/direct_application.py"
    assert not _has_varargs_forwarder(direct_path)
    assert "_apply_kri_value_directly" not in _source(direct_path)


def test_approval_kri_history_execution_delegates_to_kri_history_module() -> None:
    from app.services._kri_history import approval_execution

    assert hasattr(approval_execution, "apply_approved_kri_value_submission")
    assert hasattr(approval_execution, "apply_approved_kri_history_correction")
    assert hasattr(approval_execution, "record_approved_kri_current_value_edit")

    submission_correction_sources = (
        _source("backend/app/services/_approval_execution/kri_value_submission.py")
        + _source("backend/app/services/_approval_execution/kri_history_correction.py")
    )
    generic_edit_source = _source("backend/app/services/_approval_execution/kri_generic_edit.py")
    approval_sources = submission_correction_sources + generic_edit_source
    for leaked_kri_history_detail in (
        "KRIHistoryService",
        "capture_kri_value_mutation_snapshot",
        "build_kri_value_mutation_changes",
        "kri_value_created",
        "kri_history_corrected",
    ):
        assert leaked_kri_history_detail not in approval_sources
    assert "kri_updated" not in submission_correction_sources

    assert "apply_approved_kri_value_submission(" in approval_sources
    assert "apply_approved_kri_history_correction(" in approval_sources
    assert "record_approved_kri_current_value_edit(" in approval_sources


def test_approval_kri_vendor_assignment_delegates_to_vendor_link_module() -> None:
    from app.services._approval_execution import kri_generic_edit
    from app.services._vendor_links import kri_bridge

    # The approval path binds the vendor-link KRI bridge itself, whether it imports the
    # `_vendor_links` root or a leaf; no import line or file location is pinned.
    assert kri_generic_edit.apply_kri_vendor_assignment_change is kri_bridge.apply_kri_vendor_assignment_change

    approval_source = _source("backend/app/services/_approval_execution/kri_generic_edit.py")

    assert "apply_kri_vendor_assignment_change(" in approval_source
    for low_level_vendor_behavior in (
        "ensure_vendors_exist",
        "assign_vendors_to_kri",
    ):
        assert low_level_vendor_behavior not in approval_source


def test_approval_archive_side_effects_delegate_to_entity_lifecycle_module() -> None:
    from app.services._entity_mutation_lifecycle import archive_plans

    for lifecycle_function in (
        "archive_risk_no_commit",
        "archive_control_no_commit",
        "archive_kri_no_commit",
    ):
        assert hasattr(archive_plans, lifecycle_function)

    delete_source = _source("backend/app/services/_approval_execution/delete_side_effects.py")

    for lifecycle_function in (
        "archive_risk_no_commit(",
        "archive_control_no_commit(",
        "archive_kri_no_commit(",
    ):
        assert lifecycle_function in delete_source

    for low_level_archive_behavior in (
        ".mark_archived(",
        "risk_archived",
        "control_archived",
        "kri_archived",
        "utc_now",
    ):
        assert low_level_archive_behavior not in delete_source


def test_risk_restore_passes_display_name_before_activity_redaction() -> None:
    restore_source = _function_body_source(
        "backend/app/services/_entity_mutation_lifecycle/lifecycle.py",
        "restore_risk_detail",
    )
    adapter_source = _function_body_source("backend/app/core/audit/risk.py", "risk_restored")

    assert "risk_restored(" in restore_source
    assert "entity_name=risk_display_name(risk)" in adapter_source
    assert "safe_entity_label=risk.risk_id_code" in adapter_source


def test_approval_queue_routes_use_queue_lifecycle_module() -> None:
    """S6.3: routes consume the package directly; no `lifecycle` indirection."""
    from app.api.v1.endpoints.approvals import queue, resolve
    from app.services import _approval_queue as queue_pkg

    assert hasattr(queue_pkg, "ApprovalQueuePage")
    assert hasattr(queue_pkg, "ApprovalQueueProjection")
    assert hasattr(queue_pkg, "ApprovalRequestIntakePlan")

    route_source = inspect.getsource(queue) + inspect.getsource(resolve)
    assert "from app.services._approval_queue" in route_source
    assert "from app.services._approval_queue.lifecycle" not in route_source


def test_approval_queue_lifecycle_uses_service_owned_helpers() -> None:
    """S6.3: the package root resolves to service-owned helpers; no lifecycle aggregator."""
    import importlib
    import importlib.util

    from app.services import _approval_queue as queue_pkg

    owners = {
        "ApprovalQueuePage": "contracts",
        "ApprovalQueueProjection": "contracts",
        "ApprovalRequestIntakePlan": "contracts",
        "count_pending_approval_queue": "counts",
        "create_delete_approval_request": "execution",
        "list_approval_queue_page": "queries",
        "list_my_approval_queue_page": "queries",
    }
    for name, module_name in owners.items():
        owner = importlib.import_module(f"app.services._approval_queue.{module_name}")
        assert getattr(queue_pkg, name) is getattr(owner, name), name

    assert importlib.util.find_spec("app.services._approval_queue.lifecycle") is None


def test_approval_queue_lifecycle_delegates_intake_query_projection() -> None:
    """S6.3: __init__ never inlines write-side logic; banned strings stay banned."""
    package_source = _source("backend/app/services/_approval_queue/__init__.py")
    for leaked_implementation_detail in (
        "create_approval_request_with_audit",
        "select(ApprovalRequest)",
        "def _build_delete_intake_plan",
        "def _approval_queue_page",
    ):
        assert leaked_implementation_detail not in package_source


def test_auto_reject_kri_approval_consolidated() -> None:
    """Bonus #75: byte-identical duplicates removed; canonical lives in results."""
    import importlib

    history = importlib.import_module("app.services._approval_execution.kri_history_correction")
    submission = importlib.import_module("app.services._approval_execution.kri_value_submission")
    results = importlib.import_module("app.services._approval_execution.results")
    assert not hasattr(history, "_auto_reject_kri_approval"), (
        "Bonus #75: duplicate must be deleted from kri_history_correction"
    )
    assert not hasattr(submission, "_auto_reject_kri_approval"), (
        "Bonus #75: duplicate must be deleted from kri_value_submission"
    )
    assert hasattr(results, "auto_reject_kri_approval"), (
        "Bonus #75: canonical helper must live in _approval_execution.results"
    )


def test_endpoint_shim_build_approval_read_repointed() -> None:
    """S6.2: endpoint copy deleted; resolve+detail consume queue projection."""
    import importlib
    import inspect

    shared = importlib.import_module("app.api.v1.endpoints.approvals._shared")
    resolve = importlib.import_module("app.api.v1.endpoints.approvals.resolve")
    detail = importlib.import_module("app.api.v1.endpoints.approvals.detail")
    projection = importlib.import_module("app.services._approval_queue.projection")
    assert not hasattr(shared, "_build_approval_read"), (
        "S6.2: endpoint copy of _build_approval_read must be deleted"
    )
    assert hasattr(projection, "build_approval_read"), "canonical must remain"
    src = inspect.getsource(resolve) + inspect.getsource(detail)
    assert "build_approval_read" in src, "endpoints must consume canonical helper"
    assert "_build_approval_read" not in src, "endpoints must not call deleted shim"


def test_legacy_risk_status_refusal_precedes_effects_after_authority_and_staleness():
    helper = _function_body_source(
        "backend/app/services/_approval_execution/helpers.py", "apply_whitelisted_pending_changes"
    )
    assert helper.index("reject_if_stale_pending_change(") < helper.index("validate_changes(changes)")
    assert helper.index("validate_changes(changes)") < helper.index("setattr(target,")
    risk_edit = _function_body_source(
        "backend/app/services/_approval_execution/edit_risk_control.py", "_apply_edit_risk_control"
    )
    assert "validate_changes=_validate_risk_edit_status" in risk_edit
    restore = _function_body_source(
        "backend/app/services/_entity_mutation_lifecycle/lifecycle.py", "restore_risk_detail"
    )
    assert restore.index("_ensure_department_access(") < restore.index("risk_restore_status_unsupported")
    assert restore.index("risk_restore_status_unsupported") < restore.index("risk.mark_restored(")
    assert restore.index("risk_restore_status_unsupported") < restore.index("await risk_restored(")
