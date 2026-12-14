"""Family A (approvals/governed) declared caller surfaces: a tolerated move and endpoint seeds (#254)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.backend.pytest.architecture._private_api_boundary import (
    SCANNED_FOLDERS,
    caller_violations,
    copy_scanned_folders,
    load_surfaces,
    violations,
)

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]


def test_moving_kri_history_governance_inside_the_package_keeps_callers_valid(tmp_path: Path) -> None:
    """Move a declared implementation module; only the package's own wiring changes."""
    sandbox = tmp_path / "repo"
    copy_scanned_folders(ROOT, sandbox)
    package = sandbox / "backend/app/services/_kri_history"
    original = package / "governance.py"
    moved = package / "history_governance.py"
    original_bytes = original.read_bytes()
    original.rename(moved)
    rewired = []
    for path in sorted(package.glob("*.py")):
        source = path.read_text()
        updated = source.replace("app.services._kri_history.governance", "app.services._kri_history.history_governance")
        updated = updated.replace("from .governance import", "from .history_governance import")
        if updated != source:
            path.write_text(updated)
            rewired.append(path.name)

    assert "__init__.py" in rewired
    assert moved.read_bytes() == original_bytes
    assert not original.exists()
    changed_outside_package = [
        str(path.relative_to(sandbox))
        for relative in SCANNED_FOLDERS
        for path in (sandbox / relative).rglob("*.py")
        if not path.is_relative_to(package) and path.read_bytes() != (ROOT / path.relative_to(sandbox)).read_bytes()
    ]
    assert changed_outside_package == []
    assert load_surfaces(sandbox) == load_surfaces(ROOT)
    assert caller_violations(sandbox) == []

    # The same move is caught if a caller had kept the old implementation path.
    endpoint = sandbox / "backend/app/api/v1/endpoints/kris/history.py"
    endpoint.write_text(endpoint.read_text() + "\nfrom app.services._kri_history.history_governance import *\n")
    assert caller_violations(sandbox)


_DENIED = [
    # Endpoints that are not KRI read adapters may use only the history governance operations.
    ("kris.history", "_kri_history", "KRIHistoryService"),
    ("kris.history", "_kri_history", "visible_linked_vendors"),
    # Queue routes do not build approval read shapes; detail/resolve do.
    ("approvals.queue", "_approval_queue", "build_approval_read"),
    # Read adapters do not create delete approvals.
    ("approvals.detail", "_approval_queue", "create_delete_approval_request"),
    # Entity routes go through the lifecycle operations, not the archive unit-of-work helpers.
    ("risks.crud.archive", "_entity_mutation_lifecycle", "archive_risk_no_commit"),
    # Approval routes resolve through approval_execution_service, not execution internals.
    ("approvals.resolve", "_approval_execution", "apply_side_effects"),
    ("approvals.resolve", "_governed_mutations", "approve_governed_mutation"),
    # A new endpoint importing a name its package never declared.
    ("seeded_family_a", "_kri_history", "seeded_undeclared_name"),
    ("seeded_family_a", "_governed_mutations", "seeded_undeclared_name"),
]

_ALLOWED = [
    ("kris.history", "_kri_history", "record_kri_value_governance"),
    ("kris.crud.due_soon", "_kri_history", "KRIHistoryService"),
    ("approvals.queue", "_approval_queue", "list_approval_queue_page"),
    ("approvals.detail", "_approval_queue", "build_approval_read"),
    ("risks.crud.archive", "_entity_mutation_lifecycle", "archive_risk_detail"),
    ("approvals.resolve", "_approval_execution", "get_privilege_context"),
]


def _endpoint_import(endpoint: str, package: str, name: str) -> tuple[str, str]:
    return f"from app.services.{package} import {name}\n{name}\n", "app.api.v1.endpoints." + endpoint


@pytest.mark.parametrize(("endpoint", "package", "name"), _DENIED)
def test_family_a_endpoint_seeds_outside_their_declared_role_fail(endpoint: str, package: str, name: str) -> None:
    assert violations(*_endpoint_import(endpoint, package, name), load_surfaces(ROOT))


@pytest.mark.parametrize(("endpoint", "package", "name"), _ALLOWED)
def test_family_a_endpoints_may_use_their_declared_role(endpoint: str, package: str, name: str) -> None:
    assert violations(*_endpoint_import(endpoint, package, name), load_surfaces(ROOT)) == []
