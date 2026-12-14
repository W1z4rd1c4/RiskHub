"""Family B (identity/auth) declared caller boundaries (#254).

The table-driven lock in test_private_api_boundaries.py already rejects leaf imports
for every declared package. This file proves the family-specific parts: an internal
move inside `_orphaned_items` is tolerated without touching any caller, undeclared
root names fail for endpoints, and the narrow adapter roles stay narrow.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.backend.pytest.architecture._private_api_boundary import (
    bound_object_violations,
    caller_violations,
    copy_scanned_folders,
    load_surfaces,
    violations,
)

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]
FAMILY_B = (
    "app.services._auth_session",
    "app.services._directory_identity",
    "app.services._identity_access_lifecycle",
    "app.services._orphaned_items",
)
NEW_ENDPOINT = "app.api.v1.endpoints.renamed_identity_route"


def test_family_b_packages_are_declared() -> None:
    declared = {surface.package for surface in load_surfaces(ROOT)}
    assert set(FAMILY_B) <= declared


def test_moving_orphan_resolution_plan_inside_the_package_is_tolerated(tmp_path: Path) -> None:
    """Rename the leaf that defines two declared names; only the package initializer follows it."""
    sandbox = tmp_path / "repo"
    copy_scanned_folders(ROOT, sandbox)
    package = sandbox / "backend/app/services/_orphaned_items"
    original = package / "resolution_plan.py"
    moved = package / "remediation_plan.py"
    original_bytes = original.read_bytes()
    original.rename(moved)
    initializer = package / "__init__.py"
    wiring = initializer.read_text()
    assert wiring.count("from .resolution_plan import ") == 2
    initializer.write_text(wiring.replace("from .resolution_plan import ", "from .remediation_plan import "))
    internal_users = [
        path.name
        for path in package.glob("*.py")
        if path.name != "__init__.py" and ".resolution_plan import" in path.read_text()
    ]
    assert internal_users == []

    assert moved.read_bytes() == original_bytes
    assert not original.exists()
    caller = "backend/app/api/v1/endpoints/admin/orphans.py"
    assert (sandbox / caller).read_bytes() == (ROOT / caller).read_bytes()
    sandbox_surfaces = load_surfaces(sandbox)
    assert sandbox_surfaces == load_surfaces(ROOT)
    assert caller_violations(sandbox, sandbox_surfaces) == []

    # A caller that had followed the old leaf path is still rejected after the move.
    leaf_caller = "from app.services._orphaned_items.remediation_plan import build_resolution_plan\n"
    assert violations(leaf_caller, "app.api.v1.endpoints.admin.orphans", sandbox_surfaces)


@pytest.mark.parametrize(
    "source",
    [
        "from app.services._auth_session import resolve_jit_user",
        "from app.services._directory_identity import directory_reenable_outcome",
        "from app.services._identity_access_lifecycle import ensure_directory_reenable_allowed",
        "from app.services._orphaned_items import orphan_capability_flags",
        "import app.services._orphaned_items as orphans\norphans.resolution_requirements_for_item_type('kri')",
    ],
)
def test_endpoint_importing_undeclared_family_b_name_fails(source: str) -> None:
    assert violations(source, NEW_ENDPOINT, load_surfaces(ROOT))


@pytest.mark.parametrize(
    ("caller", "source"),
    [
        # User and access routes delegate to the lifecycle; they cannot re-own its rules.
        (
            "app.api.v1.endpoints.users.detail",
            "from app.services._directory_identity import requires_break_glass_for_reenable",
        ),
        ("app.api.v1.endpoints.access", "from app.services._orphaned_items import flag_orphaned_items"),
        (
            "app.api.v1.endpoints.directory",
            "from app.services._identity_access_lifecycle import resolve_role_for_directory_import",
        ),
        (
            "app.api.v1.endpoints.directory",
            "from app.services._identity_access_lifecycle.directory_import import resolve_role_for_directory_import",
        ),
        # Session routes delegate refresh-replay containment and JIT provisioning.
        (
            "app.api.v1.endpoints.auth.refresh",
            "from app.services._auth_session.refresh import _contain_rotated_refresh_replay",
        ),
        ("app.api.v1.endpoints.auth.sso", "from app.services._auth_session import resolve_jit_user"),
        ("app.api.v1.endpoints.auth.sso", "from app.services._auth_session.jit import resolve_jit_user"),
    ],
)
def test_identity_routes_cannot_reach_lifecycle_rules(caller: str, source: str) -> None:
    assert violations(source, caller, load_surfaces(ROOT))


IDENTITY_ROUTES = (
    "app.api.v1.endpoints.users.detail",
    "app.api.v1.endpoints.directory",
    "app.api.v1.endpoints.access",
    "app.api.v1.endpoints.auth.refresh",
    "app.api.v1.endpoints.auth.sso",
)


@pytest.mark.parametrize("caller", IDENTITY_ROUTES)
def test_identity_routes_hold_no_lifecycle_rule_object(caller: str) -> None:
    """The loaded route holds no lifecycle rule, whatever import path it could take (bound objects)."""
    from importlib import import_module

    assert bound_object_violations(import_module(caller), load_surfaces(ROOT)) == []


@pytest.mark.parametrize(
    ("caller", "source"),
    [
        # A public service re-exports the service-only rule; the import line names only that service.
        ("app.api.v1.endpoints.access", "from app.services.ad_deprovision_service import flag_orphaned_items"),
        ("app.api.v1.endpoints.users.detail", "from app.services.ad_deprovision_service import flag_orphaned_items"),
        (
            "app.api.v1.endpoints.users.detail",
            "from app.services._identity_access_lifecycle.policy import requires_break_glass_for_reenable",
        ),
        (
            "app.api.v1.endpoints.auth.refresh",
            "import importlib\ncontain = importlib.import_module('app.services._auth_session.refresh')"
            "._contain_rotated_refresh_replay",
        ),
    ],
)
def test_seeded_lifecycle_rule_reaching_a_route_by_any_path_fails(caller: str, source: str) -> None:
    from importlib import import_module
    from types import ModuleType

    route = ModuleType(caller)
    route.__dict__.update(vars(import_module(caller)))
    exec(compile(source, caller, "exec"), route.__dict__)
    assert bound_object_violations(route, load_surfaces(ROOT))


@pytest.mark.parametrize(
    ("caller", "source", "allowed"),
    [
        # Direct (ungoverned) orphan resolution belongs to the platform-admin repair adapter only.
        (NEW_ENDPOINT, "from app.services._orphaned_items import resolve_orphan", False),
        (NEW_ENDPOINT, "from app.services._orphaned_items import build_resolution_plan", False),
        ("app.api.v1.endpoints.admin.orphans", "from app.services._orphaned_items import resolve_orphan", True),
        (
            "app.api.v1.endpoints.admin.orphans",
            "from app.services._orphaned_items import submit_orphan_reassignment",
            False,
        ),
        (NEW_ENDPOINT, "from app.services._orphaned_items import submit_orphan_reassignment", True),
        # The effective platform-admin set is read by the access roster adapter only.
        (NEW_ENDPOINT, "from app.services._identity_access_lifecycle import effective_platform_admin_ids", False),
        (
            "app.api.v1.endpoints.access",
            "from app.services._identity_access_lifecycle import effective_platform_admin_ids",
            True,
        ),
        (
            "app.api.v1.endpoints.access",
            "from app.services._identity_access_lifecycle import update_user_profile",
            False,
        ),
        (NEW_ENDPOINT, "from app.services._identity_access_lifecycle import update_user_profile", True),
        # Directory identity has no default HTTP surface; the login helper resolves the default role.
        (NEW_ENDPOINT, "from app.services._directory_identity import resolve_safe_default_role", False),
        (
            "app.api.v1.endpoints.auth._shared",
            "from app.services._directory_identity import resolve_safe_default_role",
            True,
        ),
        (
            "app.api.v1.endpoints.auth._shared",
            "from app.services._directory_identity import apply_directory_profile",
            False,
        ),
        # Session routes use outcome operations, not audit recording.
        (NEW_ENDPOINT, "from app.services._auth_session import resolve_refresh_session", True),
        (NEW_ENDPOINT, "from app.services._auth_session import record_session_audit_plan", False),
    ],
)
def test_family_b_adapter_roles_stay_narrow(caller: str, source: str, allowed: bool) -> None:
    errors = violations(source, caller, load_surfaces(ROOT))
    assert (errors == []) is allowed, errors
