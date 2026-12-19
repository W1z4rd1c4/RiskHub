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
import inspect
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tests.backend.pytest._app_targets import app_module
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
    if module is None or source is None:
        owner = app_module(caller)
        module = module or owner
        source = inspect.getsource(owner) if source is None else source
    surfaces = load_surfaces(REPO_ROOT)
    surface = next(surface for surface in surfaces if surface.package == package)
    errors = violations(source, caller, surfaces)
    imported = {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module == package
        for alias in node.names
    }
    root = app_module(package)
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
    leaf_source = "".join(f"from {package}.implementation import {name}\n" for name in names)
    assert _dependency_rule_errors(caller, package, names, source=leaf_source)

    copied = SimpleNamespace(**{name: object() for name in names})
    assert _dependency_rule_errors(caller, package, names, module=copied)

    copied_import = f"from {package}_copy import {', '.join(names)}"
    assert _dependency_rule_errors(caller, package, names, source=copied_import) == [
        f"{caller} does not import {name} from {package}" for name in names
    ]


ISSUE_SERIALIZATION = "app.services._issue_workflow.serialization"
ISSUE_EXECUTION = "app.services._issue_workflow.execution"


def _serialization_depends_on_execution(source: str) -> bool:
    return bool(forbidden_import_targets(source, ISSUE_SERIALIZATION, (ISSUE_EXECUTION,)))


def test_issue_serialization_does_not_depend_on_workflow_execution() -> None:
    """Dependency direction: execution -> serialization, never back (no import cycle)."""
    source = inspect.getsource(app_module(ISSUE_SERIALIZATION))
    assert not _serialization_depends_on_execution(source)


@pytest.mark.parametrize(
    "seeded",
    [
        "from app.services._issue_workflow.execution import create_issue_detail",
        "from .execution import create_issue_detail",
        "import app.services._issue_workflow.execution as execution",
        "from app.services._issue_workflow import execution",
        "from app.services._issue_workflow import create_issue_detail",
        "import importlib\nimportlib.import_module('app.services._issue_workflow.execution')",
        "__import__('app.services._issue_workflow.execution')",
        "from .. import _issue_workflow\n_issue_workflow.execution.create_issue_detail",
        "import app.services._issue_workflow as workflow\nworkflow.execution",
        "import sys\nsys.modules['app.services._issue_workflow.execution']",
        "def later():\n    from . import execution",
        "from .execution import *",
        "from app.services._issue_workflow.execution import *",
    ],
)
def test_seeded_serialization_to_execution_dependency_fails(seeded: str) -> None:
    source = inspect.getsource(app_module(ISSUE_SERIALIZATION))
    assert _serialization_depends_on_execution(source + "\n" + seeded + "\n")


def test_seeded_execution_name_through_the_package_root_fails(tmp_path) -> None:
    """A root name bound (lazily) to the execution module reaches it too."""
    sandbox = tmp_path / "repo"
    initializer = sandbox / "backend/app/services/_issue_workflow/__init__.py"
    initializer.parent.mkdir(parents=True)
    initializer.write_text(
        f'_BINDINGS = {{"probe": lambda: import_module("{ISSUE_EXECUTION}").create_issue_detail}}\n'
    )
    serialization = inspect.getsource(app_module(ISSUE_SERIALIZATION))
    seeded = serialization + "\nfrom app.services._issue_workflow import probe\n"
    assert not forbidden_import_targets(seeded, ISSUE_SERIALIZATION, (ISSUE_EXECUTION,))
    assert forbidden_import_targets(seeded, ISSUE_SERIALIZATION, (ISSUE_EXECUTION,), root=sandbox)


@pytest.mark.parametrize(
    "seeded",
    [
        "from .contracts import IssueWorkflowOutcome",
        "from app.services._issue_workflow import status_value",
    ],
)
def test_serialization_may_import_lower_workflow_modules(seeded: str) -> None:
    source = inspect.getsource(app_module(ISSUE_SERIALIZATION))
    assert not _serialization_depends_on_execution(source + "\n" + seeded + "\n")
