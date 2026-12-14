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
from importlib.util import resolve_name
from types import ModuleType, SimpleNamespace

import pytest

from tests.backend.pytest._architecture_deepening_support import REPO_ROOT
from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

pytestmark = pytest.mark.contract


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


def _module_imports(source: str, caller: str) -> set[str]:
    """Every module a source imports from, with relative imports resolved for `caller`."""
    targets = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            targets.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = resolve_name("." * node.level + module, caller.rpartition(".")[0])
            targets.add(module)
            targets.update(f"{module}.{alias.name}" for alias in node.names)
    return targets


ISSUE_SERIALIZATION = "app.services._issue_workflow.serialization"
ISSUE_LIFECYCLE = "app.services._issue_workflow.lifecycle"


def _serialization_depends_on_lifecycle(source: str) -> bool:
    return any(
        target == ISSUE_LIFECYCLE or target.startswith(ISSUE_LIFECYCLE + ".")
        for target in _module_imports(source, ISSUE_SERIALIZATION)
    )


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
    ],
)
def test_seeded_serialization_to_lifecycle_dependency_fails(seeded: str) -> None:
    source = inspect.getsource(importlib.import_module(ISSUE_SERIALIZATION))
    assert _serialization_depends_on_lifecycle(source + "\n" + seeded + "\n")
