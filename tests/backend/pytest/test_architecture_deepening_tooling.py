"""Architecture deepening locks for family D: tooling, core runtime and frontend text."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.backend.pytest._architecture_deepening_support import (
    REPO_ROOT,
    _assigned_names,
    _calls_private_audit_method,
    _defined_function_count,
    _defined_function_names,
    _production_frontend_import_count,
    _source,
)

pytestmark = pytest.mark.contract


def test_corrective_architecture_gate_rejects_shallow_split_modules_tooling() -> None:
    release_modules = {
        "scripts/security/release_parity_audit/toolchain.py": ("capture_toolchain",),
        "scripts/security/release_parity_audit/startup_preflight.py": (
            "detect_dev_sh_effective_node",
            "port_listeners",
        ),
        "scripts/security/release_parity_audit/screenshots.py": ("capture_login_screenshot",),
        "scripts/security/release_parity_audit/fingerprints.py": ("capture_backend_fingerprint",),
        "scripts/security/release_parity_audit/cleanup.py": ("stop_local_dev_processes", "compose_down"),
        "scripts/security/release_parity_audit/facade.py": ("release_parity_phases",),
    }
    for relative_path, required_functions in release_modules.items():
        assert _defined_function_count(relative_path) >= len(required_functions)
        for function_name in required_functions:
            assert function_name in _defined_function_names(relative_path)

    audit_source = _source("scripts/security/release_parity_audit/audit.py")
    for leaked_runtime_detail in (
        '["docker", "info"]',
        "subprocess.Popen(",
        "await page.screenshot",
        "git worktree add --detach",
        "screen -S riskhub-backend -X quit",
    ):
        assert leaked_runtime_detail not in audit_source

    prod_script = _source("scripts/security/run_prod_readiness_audit_local.sh")
    for leaked_shell_implementation in ("<<'PY'", "run_cmd()", "p3_build_push_backend_deploy"):
        assert leaked_shell_implementation not in prod_script

    logging_source = _source("backend/app/core/logging.py")
    for leaked_logging_detail in ("structlog.configure(", "root_logger.addHandler", 'open(log_path, "rb")'):
        assert leaked_logging_detail not in logging_source
    # The scheduler facade is collapsed entirely; runtime details live only in
    # scheduler_runtime (see test_scheduler_runtime_is_the_only_scheduler_home).
    assert not (REPO_ROOT / "backend/app/core/scheduler.py").exists()


def test_backend_service_modules_do_not_import_endpoint_adapters() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import endpoint_dependency_violations

    services_root = Path(__file__).resolve().parents[3] / "backend" / "app" / "services"
    offenders: list[str] = []
    for path in sorted(services_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(services_root).with_suffix("")
        parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
        caller = ".".join(("app", "services", *parts))
        offenders.extend(endpoint_dependency_violations(
            path.read_text(), caller, is_package=path.name == "__init__.py"
        ))
    assert offenders == [], "\n".join(offenders)


def test_access_user_rows_consume_workflow_projection_models() -> None:
    row_source = _source("frontend/src/components/access/AccessUserRow.tsx")
    table_source = _source("frontend/src/components/access/UsersTable.tsx")
    page_source = _source("frontend/src/pages/UsersPage.tsx")

    assert "actionModel: AccessUserActionModel" in row_source
    assert "presentationModel: AccessUserPresentationModel" in row_source
    assert "buildAccessUserActionModel(" not in row_source
    assert "buildAccessUserPresentationModel(" not in row_source

    assert "actionModelsByUserId" in table_source
    assert "presentationModelsByUserId" in table_source
    assert "accessWorkflow.actionModelsByUserId" in page_source
    assert "accessWorkflow.presentationModelsByUserId" in page_source


def test_issue_remediation_card_consumes_workflow_capability_projection() -> None:
    card_source = _source("frontend/src/components/issues/RemediationPlanCard.tsx")
    workflow_source = _source("frontend/src/components/issues/remediation/useRemediationPlanWorkflow.ts")

    assert "resolveCapabilityFlag" not in card_source
    for projected_capability in (
        "workflow.canAssignOwner",
        "workflow.canUpdateProgress",
        "workflow.canRequestException",
        "workflow.canApproveException",
        "workflow.canClose",
    ):
        assert projected_capability in card_source

    for backend_capability in (
        "can_assign_owner",
        "can_start_remediation",
        "can_update_remediation_progress",
        "can_request_exception",
        "can_approve_exception",
        "can_close",
        "can_use_owner_lookup",
    ):
        assert backend_capability in workflow_source


def test_approval_row_lock_contract_uses_ast_instead_of_source_strings() -> None:
    contract_source = _source("tests/backend/pytest/test_edit_risk_control_concurrency.py")

    assert "ast.parse" in contract_source
    assert "_compact_source" not in contract_source
    assert "re.sub" not in contract_source


def test_release_parity_runtime_commands_are_owned_by_command_module() -> None:
    runtime_source = _source("scripts/security/release_parity_audit/runtime.py")
    command_source = _source("scripts/security/release_parity_audit/runtime_commands.py")

    assert {
        "deploy_cli_prod_docker_dry_run_command",
        "backend_db_runtime_prod_dry_run_command",
        "backend_runtime_prod_dry_run_command",
        "frontend_runtime_prod_dry_run_command",
    } <= _defined_function_names("scripts/security/release_parity_audit/runtime_commands.py")
    assert "from release_parity_audit.runtime_commands import" in runtime_source

    for runtime_command_literal in (
        "./scripts/deploy.sh deploy --target docker",
        "backend/scripts/runtime/db/prod.sh",
        "backend/scripts/runtime/prod.sh",
        "frontend/scripts/runtime/prod.sh",
    ):
        assert runtime_command_literal not in runtime_source
        assert runtime_command_literal in command_source


def test_core_logging_facade_does_not_own_split_implementations() -> None:
    logging_source = _source("backend/app/core/logging.py")
    for logging_detail in (
        "def _resolve_logging_config",
        "def _build_json_formatter",
        "def _build_console_handler",
        "def _build_file_handler",
    ):
        assert logging_detail not in logging_source


def test_scheduler_runtime_is_the_only_scheduler_home() -> None:
    # The compat facade is collapsed: no second copy of runtime state, no sync
    # machinery, no callback re-injection. scheduler_runtime owns everything.
    assert not (REPO_ROOT / "backend/app/core/scheduler.py").exists()

    runtime_functions = _defined_function_names("backend/app/core/scheduler_runtime.py")
    assert {
        "configure_scheduler",
        "execute_tracked_job",
        "execute_tracked_job_with_session",
        "get_db_context",
        "get_scheduler_runtime_state",
        "setup_scheduler",
        "start_scheduler",
        "start_scheduler_async",
        "stop_scheduler",
        "stop_scheduler_async",
    } <= runtime_functions
    assert {"runtime_state", "outbox_dispatch_state"} <= _assigned_names("backend/app/core/scheduler_runtime.py")
    assert "ModuleType" not in _source("backend/app/core/scheduler_runtime.py")


def test_release_and_prod_readiness_modules_are_not_placeholder_markers() -> None:
    for relative_path in (
        "scripts/security/release_parity_audit/toolchain.py",
        "scripts/security/release_parity_audit/startup_preflight.py",
        "scripts/security/release_parity_audit/screenshots.py",
        "scripts/security/release_parity_audit/fingerprints.py",
        "scripts/security/release_parity_audit/cleanup.py",
        "scripts/security/release_parity_audit/facade.py",
    ):
        source = _source(relative_path)
        assert source.count("@dataclass") <= 2
        assert len(_defined_function_names(relative_path)) >= 1

    prod_script = _source("scripts/security/run_prod_readiness_audit_local.sh")
    assert "def score_phase" not in prod_script
    assert "matrix = json.loads(matrix_path.read_text" not in prod_script


def test_release_parity_audit_delegates_phase_implementation() -> None:
    assert {
        "capture_release_baseline",
    } <= _defined_function_names("scripts/security/release_parity_audit/baseline.py")
    assert {
        "extract_static_resolution",
    } <= _defined_function_names("scripts/security/release_parity_audit/static_resolution.py")
    assert {
        "prepare_prod_env_files",
        "prepare_deploy_cli_prod_layout",
    } <= _defined_function_names("scripts/security/release_parity_audit/env_preparation.py")
    assert not _calls_private_audit_method("scripts/security/release_parity_audit/facade.py")

    audit_source = _source("scripts/security/release_parity_audit/audit.py")
    for leaked_phase_detail in (
        "subprocess.check_output",
        ".read_text(",
        ".write_text(",
        "re.findall(",
    ):
        assert leaked_phase_detail not in audit_source


def test_frontend_workflow_helpers_are_used_by_production_code() -> None:
    for export_name in (
        "nextEntityFormStep",
        "previousEntityFormStep",
        "useApprovalQueued",
        "resetLinkPaginationOnSearch",
        "resolveLinkActionOutcome",
        "buildQuestionnaireComparisonModel",
        "buildOrphanResolutionLabel",
        "resolveOrphanStaleTarget",
    ):
        assert _production_frontend_import_count(export_name) >= 2

    # D12 / PM-2 replaced resolveSubmitOutcome with the shared queued-approval
    # notice flow. Require real consumers, not just the hook's own definition.
    for relative_path in (
        "frontend/src/pages/detail/useRiskDetailState.ts",
        "frontend/src/pages/detail/useKriDetailState.ts",
        "frontend/src/pages/controls/useControlDetailWorkflow.ts",
        "frontend/src/pages/ProcessDetailPage.tsx",
        "frontend/src/pages/VendorDetailPage.tsx",
        "frontend/src/pages/AssetDetailPage.tsx",
    ):
        source = _source(relative_path)
        assert re.search(
            r"import\s*\{[^}]*\buseApprovalQueued\b[^}]*\}\s*from\s*"
            r"['\"]@/hooks/useApprovalQueued['\"]",
            source,
        ), relative_path
        assert re.search(r"\buseApprovalQueued\s*\(", source), relative_path


def test_governed_frontend_outcomes_have_one_rule_owner() -> None:
    owner = _source("frontend/src/lib/governedMutationOutcome.ts")
    assert owner.count("function isApprovalCreatedResponse(") == 1
    for facade in ("frontend/src/types/approval.ts", "frontend/src/lib/approvalUi.ts"):
        source = _source(facade)
        assert "function isApprovalCreatedResponse(" not in source
        assert "governedMutationOutcome" in source
    for form in (
        "frontend/src/pages/processes/ProcessForm.tsx",
        "frontend/src/pages/assets/AssetForm.tsx",
        "frontend/src/pages/threats/ThreatForm.tsx",
        "frontend/src/components/vendor-form/useVendorSubmit.ts",
    ):
        source = _source(form)
        assert "governedMutationSuccess(" in source
        assert "governedMutationRejection(" in source
    for module in (
        "processApi",
        "assetApi",
        "vendorApi",
        "threatApi",
        "vendorContractApi",
        "vendorLinkApi",
        "vendorSubOutsourcingApi",
        "orphanedItemsApi",
    ):
        source = _source(f"frontend/src/services/{module}.ts")
        assert "api/governedReason" in source
        assert "JSON.stringify({ request_reason:" not in source
        assert "request_reason: requestReason" not in source
