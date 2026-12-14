"""Family C private boundaries (#254): config, issues, vendors, deadlines, inbox, activity log, admin.

The table-driven checker in `_private_api_boundary.py` covers these packages once they
declare `CALLER_EXPORTS`; `test_every_declared_package_rejects_seeded_bypasses` then
seeds a leaf bypass and an undeclared root name for each of them. This file adds the
family-specific proofs: an internal module move that the boundary tolerates, and the
explicit endpoint roles that keep low-level names away from other HTTP adapters.
"""

from __future__ import annotations

import ast
import shutil
from pathlib import Path

import pytest

from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]
FAMILY_C = (
    "app.services._activity_log_query",
    "app.services._admin_telemetry",
    "app.services._deadline_execution",
    "app.services._issue_register",
    "app.services._issue_workflow",
    "app.services._notification_inbox",
    "app.services._riskhub_config",
    "app.services._vendor_governance",
    "app.services._vendor_links",
)


def _caller_errors(root: Path, surfaces) -> list[str]:
    """Run the boundary checker over every production module under `root/backend/app`."""
    errors = []
    base = root / "backend"
    for path in sorted((base / "app").rglob("*.py")):
        parts = path.relative_to(base).with_suffix("").parts
        caller = ".".join(parts[:-1] if path.name == "__init__.py" else parts)
        errors.extend(violations(path.read_text(), caller, surfaces, is_package=path.name == "__init__.py"))
    return errors


def _binding_targets(initializer: Path) -> dict[str, tuple[str, str]]:
    """The literal lazy `_BINDINGS` map of a package initializer."""
    tree = ast.parse(initializer.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "_BINDINGS" for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{initializer} has no literal _BINDINGS map")


def _defines(module: Path, name: str) -> bool:
    for node in ast.parse(module.read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
    return False


def test_family_c_packages_are_declared_and_enforced() -> None:
    declared = {surface.package for surface in load_surfaces(ROOT)}
    assert set(FAMILY_C) <= declared
    assert _caller_errors(ROOT, load_surfaces(ROOT)) == []


def test_moving_inbox_operations_to_a_new_leaf_keeps_callers_and_declaration(tmp_path: Path) -> None:
    """Tolerated internal move: only the package's own binding changes; callers stay legal."""
    sandbox = tmp_path / "repo"
    shutil.copytree(ROOT / "backend/app", sandbox / "backend/app", ignore=shutil.ignore_patterns("__pycache__"))
    package = sandbox / "backend/app/services/_notification_inbox"
    original, moved = package / "lifecycle.py", package / "inbox_operations.py"
    original_bytes = original.read_bytes()
    original.rename(moved)
    initializer = package / "__init__.py"
    wiring = initializer.read_text()
    old_path, new_path = (
        "app.services._notification_inbox.lifecycle",
        "app.services._notification_inbox.inbox_operations",
    )
    assert old_path in wiring
    initializer.write_text(wiring.replace(old_path, new_path))

    assert moved.read_bytes() == original_bytes and not original.exists()
    assert load_surfaces(sandbox) == load_surfaces(ROOT)
    endpoint = "backend/app/api/v1/endpoints/notifications.py"
    assert (sandbox / endpoint).read_bytes() == (ROOT / endpoint).read_bytes()
    assert _caller_errors(sandbox, load_surfaces(sandbox)) == []
    # The moved binding is real: every target names the new leaf, which defines the name.
    targets = _binding_targets(initializer)
    assert {module for module, _ in targets.values()} == {new_path}
    assert all(_defines(moved, attribute) for _, attribute in targets.values())


def test_seeded_stale_binding_after_move_is_visible(tmp_path: Path) -> None:
    """The move proof notices a move that forgot the package's own binding."""
    sandbox = tmp_path / "repo"
    shutil.copytree(ROOT / "backend/app/services/_notification_inbox", sandbox / "_notification_inbox")
    package = sandbox / "_notification_inbox"
    (package / "lifecycle.py").rename(package / "inbox_operations.py")
    targets = _binding_targets(package / "__init__.py")
    assert {module for module, _ in targets.values()} != {"app.services._notification_inbox.inbox_operations"}


@pytest.mark.parametrize(
    ("caller", "source"),
    [
        # Undeclared names: implementation details behind a declared root.
        ("app.api.v1.endpoints.notifications", "from app.services._notification_inbox import NotificationInboxPage"),
        ("app.api.v1.endpoints.issues.workflow", "from app.services._issue_workflow import IssueWorkflowOutcome"),
        # Service-only names: no HTTP adapter may reach them.
        ("app.api.v1.endpoints.issues.workflow", "from app.services._issue_workflow import status_value"),
        ("app.api.v1.endpoints.vendors.crud", "from app.services._vendor_governance import apply_vendor_edit"),
        ("app.api.v1.endpoints.vendor_links", "from app.services._vendor_links import assign_vendors_to_kri"),
        ("app.api.v1.endpoints.riskhub.roles", "from app.services._riskhub_config import APPROVER_ROLES"),
        # Role-restricted names: only the named adapter may use them, not a new endpoint.
        ("app.api.v1.endpoints.issues.workflow", "from app.services._issue_workflow import ensure_issue_not_closed"),
        ("app.api.v1.endpoints.issues.crud.detail", "from app.services._issue_register import serialize_issue_link"),
        ("app.api.v1.endpoints.riskhub.global_config", "from app.services._riskhub_config import run_config_update"),
        ("app.api.v1.endpoints.seeded_probe", "from app.services._riskhub_config import run_config_delete"),
        # Leaf imports stay forbidden for every caller.
        (
            "app.api.v1.endpoints.seeded_probe",
            "from app.services._admin_telemetry.lifecycle import revoke_admin_user_sessions",
        ),
        ("app.services.seeded_probe", "from app.services._deadline_execution.executor import run_deadline_items"),
    ],
)
def test_seeded_family_c_endpoint_violations_fail(caller: str, source: str) -> None:
    assert violations(source, caller, load_surfaces(ROOT))


@pytest.mark.parametrize(
    ("caller", "source"),
    [
        ("app.api.v1.endpoints.issues.links", "from app.services._issue_workflow import ensure_issue_not_closed"),
        ("app.api.v1.endpoints.issues.links", "from app.services._issue_register import serialize_issue_link"),
        ("app.api.v1.endpoints.riskhub.roles", "from app.services._riskhub_config import run_config_update"),
        ("app.api.v1.endpoints.seeded_probe", "from app.services._issue_workflow import assign_issue_detail"),
        ("app.api.v1.endpoints.seeded_probe", "from app.services._admin_telemetry import revoke_admin_user_sessions"),
        ("app.services.seeded_probe", "from app.services._issue_workflow import status_value"),
    ],
)
def test_declared_family_c_names_stay_available_to_their_callers(caller: str, source: str) -> None:
    assert violations(source, caller, load_surfaces(ROOT)) == []
