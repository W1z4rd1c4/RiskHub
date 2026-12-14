"""Architecture deepening locks for family B: identity, access and auth sessions."""

from __future__ import annotations

import inspect

import pytest

from tests.backend.pytest._architecture_deepening_support import (
    _defined_function_names,
    _has_varargs_forwarder,
    _imports_module,
    _imports_relative_module,
    _source,
)

pytestmark = pytest.mark.contract


def test_directory_identity_package_uses_lifecycle_module() -> None:
    from app.services import _directory_identity as directory_identity
    from app.services._directory_identity import lifecycle

    assert hasattr(lifecycle, "DirectoryProfileUpdateOutcome")
    assert hasattr(lifecycle, "DirectoryReenableOutcome")

    assert directory_identity.apply_directory_profile is lifecycle.apply_directory_profile
    assert directory_identity.requires_break_glass_for_reenable is lifecycle.requires_break_glass_for_reenable

    package_source = inspect.getsource(directory_identity)
    assert "async def apply_directory_profile" not in package_source
    assert "async def resolve_or_create_department" not in package_source


def test_identity_access_routes_use_lifecycle_module() -> None:
    from app.api.v1.endpoints import access, directory
    from app.api.v1.endpoints.users import detail as users_detail
    from app.services._identity_access_lifecycle import lifecycle

    assert hasattr(lifecycle, "IdentityImportOutcome")
    assert hasattr(lifecycle, "AccessProfileUpdateOutcome")
    assert hasattr(lifecycle, "AccessScopePlan")

    route_source = (
        inspect.getsource(users_detail)
        + inspect.getsource(directory)
        + inspect.getsource(access)
    )

    for lifecycle_function in (
        "update_user_profile",
        "import_directory_identity",
        "update_access_profile",
    ):
        assert lifecycle_function in route_source

    for leaked_rule in (
        "requires_break_glass_for_reenable(",
        "flag_orphaned_items(",
        "_resolve_role_for_import(",
    ):
        assert leaked_rule not in route_source


def test_identity_access_lifecycle_split_modules_own_decisions() -> None:
    assert {
        "ensure_identity_field_update_allowed",
        "ensure_directory_reenable_allowed",
        "ensure_remaining_global_privileged_user",
        "is_global_privileged_user",
    } <= _defined_function_names("backend/app/services/_identity_access_lifecycle/policy.py")
    assert {
        "import_directory_identity",
        "resolve_role_for_directory_import",
    } <= _defined_function_names("backend/app/services/_identity_access_lifecycle/directory_import.py")
    assert "update_user_profile" in _defined_function_names(
        "backend/app/services/_identity_access_lifecycle/profile_updates.py"
    )
    assert {
        "flag_orphaned_items_for_deactivation",
        "flag_orphaned_threats_for_ciso_role_loss",
        "role_change_removes_ciso_stewardship",
    } <= _defined_function_names(
        "backend/app/services/_identity_access_lifecycle/ciso_stewardship.py"
    )
    assert {
        "update_access_profile",
        "normalize_access_scope_update",
    } <= _defined_function_names("backend/app/services/_identity_access_lifecycle/access_scope.py")
    assert {
        "log_user_update_and_commit",
        "commit_directory_import",
    } <= _defined_function_names("backend/app/services/_identity_access_lifecycle/execution.py")
    assert "build_directory_import_response" in _defined_function_names(
        "backend/app/services/_identity_access_lifecycle/projection.py"
    )

    lifecycle_source = _source("backend/app/services/_identity_access_lifecycle/lifecycle.py")
    for leaked_implementation_detail in (
        "await db.commit()",
        "flag_orphaned_items(",
        "def _ensure_identity_field_update_allowed",
        "def _resolve_role_for_directory_import",
    ):
        assert leaked_implementation_detail not in lifecycle_source


def test_orphan_services_use_governance_definitions() -> None:
    from app.services._orphaned_items import core, governance, resolution, workflow

    assert hasattr(governance, "OrphanItemDefinition")
    assert hasattr(governance, "OrphanDetectionPlan")
    assert hasattr(governance, "OrphanResolutionRequirements")
    assert hasattr(governance, "OrphanDisplayProjection")
    assert set(governance.ORPHAN_ITEM_DEFINITIONS) >= {"risk", "control", "kri"}

    core_source = inspect.getsource(core)
    workflow_source = inspect.getsource(workflow)
    resolution_source = inspect.getsource(resolution)

    assert "load_orphan_display_projection" in core_source
    assert "orphan_capability_flags" in workflow_source
    assert "orphan_item_definition" in resolution_source


def test_orphan_resolution_requirements_come_from_governance() -> None:
    from app.services._orphaned_items import governance, resolution_plan

    assert hasattr(governance, "orphan_resolution_requirements")

    plan_source = inspect.getsource(resolution_plan)
    assert "orphan_resolution_requirements" in plan_source
    assert 'item_type in {"risk", "control"}' not in plan_source
    assert 'item_type == "kri"' not in plan_source


def test_auth_routes_use_session_outcome_module() -> None:
    from app.api.v1.endpoints.auth import refresh, sso
    from app.services._auth_session import outcomes

    assert hasattr(outcomes, "RefreshSessionOutcome")
    assert hasattr(outcomes, "SsoSessionOutcome")
    assert hasattr(outcomes, "SessionCookiePlan")
    assert hasattr(outcomes, "SessionAuditPlan")
    assert hasattr(outcomes, "resolve_refresh_session")
    assert hasattr(outcomes, "resolve_sso_start")
    assert hasattr(outcomes, "resolve_sso_exchange")
    assert hasattr(outcomes, "apply_session_cookie_plan")
    assert hasattr(outcomes, "record_session_audit_plan")

    refresh_source = inspect.getsource(refresh)
    sso_source = inspect.getsource(sso)

    assert "resolve_refresh_session" in refresh_source
    assert "resolve_sso_start" in sso_source
    assert "resolve_sso_exchange" in sso_source
    assert "_revoke_rotated_refresh_descendants" not in refresh_source
    assert "_jit_provision_user" not in sso_source


def test_auth_session_outcomes_delegate_to_split_modules() -> None:
    from app.services._auth_session import audit, cookies, jit, outcomes, refresh, sso_challenges, sso_identity

    assert hasattr(refresh, "resolve_refresh_session")
    assert hasattr(sso_challenges, "resolve_sso_start")
    assert hasattr(sso_challenges, "resolve_sso_exchange")
    assert hasattr(sso_identity, "verify_sso_identity")
    assert hasattr(jit, "resolve_jit_user")
    assert hasattr(cookies, "apply_session_cookie_plan")
    assert hasattr(audit, "record_session_audit_plan")

    for module_name in (
        "audit",
        "cookies",
        "jit",
        "refresh",
        "sso_challenges",
        "sso_identity",
    ):
        assert _imports_relative_module("backend/app/services/_auth_session/outcomes.py", module_name)

    outcome_source = inspect.getsource(outcomes)
    assert "app.api.v1.endpoints.auth" not in outcome_source


def test_auth_session_split_modules_are_not_facade_back_wrappers() -> None:
    for relative_path in (
        "backend/app/services/_auth_session/refresh.py",
        "backend/app/services/_auth_session/sso_challenges.py",
        "backend/app/services/_auth_session/jit.py",
    ):
        assert not _imports_module(relative_path, "app.services._auth_session.outcomes")
        assert "from . import outcomes" not in _source(relative_path)
        assert not _has_varargs_forwarder(relative_path)

    outcome_source = _source("backend/app/services/_auth_session/outcomes.py")
    for implementation_detail in (
        "descendant_stmt =",
        "select(RefreshToken).where",
        "SsoChallenge(",
        "normalize_business_role(",
    ):
        assert implementation_detail not in outcome_source


def test_corrective_architecture_gate_rejects_shallow_split_modules_identity() -> None:
    for relative_path in (
        "backend/app/services/_auth_session/contracts.py",
        "backend/app/services/_auth_session/sso_challenges.py",
        "backend/app/services/_auth_session/jit.py",
    ):
        source = _source(relative_path)
        assert "JSONResponse" not in source
        assert "fastapi.responses" not in source
    assert "error_response" not in _source("backend/app/services/_auth_session/contracts.py")
