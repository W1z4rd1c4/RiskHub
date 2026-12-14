"""Architecture deepening locks for family C: configuration, issues, vendors, deadlines,
inbox, activity log and admin telemetry.

After #254/#255 only dependency rules remain here, expressed as import rules. Which names
each package lets callers use is declared once in its initializer (`CALLER_EXPORTS`,
`CALLER_ROLES`) and enforced by `architecture/test_private_api_boundaries.py`. The
retired name-location and source-text locks, with the behaviour tests that now carry
their decisions, are listed in the "Family C tranche" section of
`docs/development/private-api-boundary-pilot.md`.
"""

from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets, load_surfaces, violations

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]


def _dependency_rule_errors(
    caller: str,
    package: str,
    names: tuple[str, ...],
    *,
    source: str | None = None,
    module: ModuleType | SimpleNamespace | None = None,
) -> list[str]:
    """Import rule: `caller` takes `names` from `package`'s declared surface, not a leaf and not a copy."""
    module = module or importlib.import_module(caller)
    source = inspect.getsource(importlib.import_module(caller)) if source is None else source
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


DEADLINE_EXECUTION = (
    "DeadlineNotificationExecutionPlan",
    "execute_deadline_notification_plan",
    "increment_deadline_results",
    "run_deadline_items",
)

# (caller, owning package, names the caller must take from the owner's declared surface)
DEPENDENCY_RULES = {
    # Issue workflow validates and links Issue sources through the Issue register's contract.
    "issue_workflow_create_uses_register_source_contract": (
        "app.services._issue_workflow.execution",
        "app.services._issue_register",
        ("resolve_contextual_issue_source",),
    ),
    "issue_workflow_validation_uses_register_source_contract": (
        "app.services._issue_workflow.source_validation",
        "app.services._issue_register",
        ("clear_issue_source_links", "ensure_issue_source_link", "resolve_issue_source_metadata"),
    ),
    # Vendor link workflows apply vendor governance's link authority instead of their own.
    "vendor_links_use_vendor_governance_link_authority": (
        "app.services._vendor_links.workflow",
        "app.services._vendor_governance",
        ("create_vendor_link", "delete_vendor_link", "require_vendor_access"),
    ),
    # Issue and KRI deadline sweeps share one deadline execution engine.
    "issue_deadlines_use_deadline_execution": (
        "app.services.issue_deadline_service",
        "app.services._deadline_execution",
        DEADLINE_EXECUTION,
    ),
    "kri_deadlines_use_deadline_execution": (
        "app.services.kri_deadline_service",
        "app.services._deadline_execution",
        DEADLINE_EXECUTION,
    ),
}


@pytest.mark.parametrize("rule", sorted(DEPENDENCY_RULES))
def test_family_c_dependency_rules_are_import_rules(rule: str) -> None:
    caller, package, names = DEPENDENCY_RULES[rule]
    assert _dependency_rule_errors(caller, package, names) == []


@pytest.mark.parametrize("rule", sorted(DEPENDENCY_RULES))
def test_seeded_dependency_rule_violations_fail(rule: str) -> None:
    caller, package, names = DEPENDENCY_RULES[rule]
    module = importlib.import_module(caller)
    leaf_source = "".join(f"from {package}.implementation import {name}\n" for name in names)
    assert _dependency_rule_errors(caller, package, names, source=leaf_source)

    copied = SimpleNamespace(**{name: object() for name in names})
    assert _dependency_rule_errors(caller, package, names, module=copied)

    without_import = inspect.getsource(module).replace(f"from {package} import", f"from {package}_copy import")
    assert _dependency_rule_errors(caller, package, names, source=without_import)


ISSUE_SERIALIZATION = "app.services._issue_workflow.serialization"
ISSUE_LIFECYCLE = "app.services._issue_workflow.lifecycle"


def _serialization_depends_on_lifecycle(source: str) -> bool:
    return bool(forbidden_import_targets(source, ISSUE_SERIALIZATION, (ISSUE_LIFECYCLE,)))


def test_issue_serialization_does_not_depend_on_workflow_lifecycle() -> None:
    """Dependency direction: lifecycle -> execution -> serialization, never back (no import cycle)."""
    source = inspect.getsource(importlib.import_module(ISSUE_SERIALIZATION))
    assert not _serialization_depends_on_lifecycle(source)


@pytest.mark.parametrize(
    "seeded",
    [
        "from app.services._issue_workflow.lifecycle import IssueWorkflowOutcome",
        "from .lifecycle import IssueWorkflowOutcome",
        "import app.services._issue_workflow.lifecycle as lifecycle",
        "from app.services._issue_workflow import lifecycle",
        "import importlib\nimportlib.import_module('app.services._issue_workflow.lifecycle')",
        "__import__('app.services._issue_workflow.lifecycle')",
        "from .. import _issue_workflow\n_issue_workflow.lifecycle.IssueWorkflowOutcome",
        "import app.services._issue_workflow as workflow\nworkflow.lifecycle",
        "import sys\nsys.modules['app.services._issue_workflow.lifecycle']",
        "def later():\n    from . import lifecycle",
        "from .lifecycle import *",
        "from app.services._issue_workflow.lifecycle import *",
    ],
)
def test_seeded_serialization_to_lifecycle_dependency_fails(seeded: str) -> None:
    source = inspect.getsource(importlib.import_module(ISSUE_SERIALIZATION))
    assert _serialization_depends_on_lifecycle(source + "\n" + seeded + "\n")


def test_seeded_lifecycle_name_through_the_package_root_fails(tmp_path) -> None:
    """A root name bound (lazily) to the lifecycle module reaches it too."""
    import shutil

    sandbox = tmp_path / "repo"
    shutil.copytree(
        REPO_ROOT / "backend/app/services/_issue_workflow",
        sandbox / "backend/app/services/_issue_workflow",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    initializer = sandbox / "backend/app/services/_issue_workflow/__init__.py"
    source = initializer.read_text()
    seeded_binding = '"status_value": ("app.services._issue_workflow.transitions", "status_value"),'
    assert seeded_binding in source
    initializer.write_text(
        source.replace(
            seeded_binding,
            seeded_binding + '\n    "probe": ("app.services._issue_workflow.lifecycle", "IssueWorkflowOutcome"),',
        )
    )
    serialization = inspect.getsource(importlib.import_module(ISSUE_SERIALIZATION))
    seeded = serialization + "\nfrom app.services._issue_workflow import probe\n"
    assert not forbidden_import_targets(seeded, ISSUE_SERIALIZATION, (ISSUE_LIFECYCLE,))
    assert forbidden_import_targets(seeded, ISSUE_SERIALIZATION, (ISSUE_LIFECYCLE,), root=sandbox)


@pytest.mark.parametrize(
    "seeded",
    [
        "from .contracts import IssueWorkflowOutcome",
        "from app.services._issue_workflow import status_value",
    ],
)
def test_serialization_may_import_lower_workflow_modules(seeded: str) -> None:
    source = inspect.getsource(importlib.import_module(ISSUE_SERIALIZATION))
    assert not _serialization_depends_on_lifecycle(source + "\n" + seeded + "\n")
