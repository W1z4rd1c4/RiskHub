from __future__ import annotations

from pathlib import Path

import pytest

from tests.backend.pytest._app_targets import app_module, app_object
from tests.backend.pytest.architecture._private_api_boundary import (
    HTTP_ADAPTERS_OUTSIDE_API,
    PENDING_DECLARATIONS,
    REQUIRED_PACKAGES,
    assert_sources,
    bound_object_violations,
    caller_violations,
    declaration_registry_drift,
    declared_packages,
    endpoint_dependency_violations,
    exported_objects,
    holding_drift,
    load_exceptions,
    load_pending_declarations,
    load_pinned_holdings,
    load_required_packages,
    load_surfaces,
    move_implementation,
    violations,
)

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]

# Pins on the private API registries. Policy (one statement): pilot doc,
# docs/development/private-api-boundary-pilot.md, "Registries and pinned lists".
# Seeded registry tests use synthetic registries, never the real files' entries.
PENDING_DECLARATION_CEILING = 0
REQUIRED_PACKAGE_FLOOR = 25
PINNED_HOLDING_CEILING = 0
UNDECLARED_PACKAGE_CEILING = 11


@pytest.mark.parametrize(
    ("caller", "violation"),
    [
        (
            "app.api.v1.endpoints.risk_questionnaires.questionnaire",
            "from app.services.risk_questionnaire_service import open_questionnaire_for_user as bypass\nbypass(None)\n",
        ),
        (
            "app.api.v1.endpoints.risk_questionnaires.questionnaire",
            "import app.services.risk_questionnaire_service as escaped\n"
            "operation = escaped.open_questionnaire_for_user\noperation(None)\n",
        ),
        (
            "app.api.v1.endpoints.risk_questionnaires.clarifications",
            "from app.services._risk_questionnaires import "
            "respond_to_questionnaire_clarification as bypass\nbypass(None)\n",
        ),
        (
            "app.api.v1.endpoints.executions",
            "from app.services._control_execution import linked_risk_names_for_visible_ids as bypass\nbypass(None)\n",
        ),
        (
            "app.api.v1.endpoints.risks.control_links",
            "import app.services._control_execution as governance\ngovernance.visible_linked_risk_names(None, set())\n",
        ),
    ],
)
def test_real_endpoint_sources_reject_aliased_low_level_access(caller: str, violation: str) -> None:
    """The questionnaire and Control-execution adapters as shipped pass; one aliased low-level call fails.

    Replaces the retired source-text locks on these routes (#255): the role-scoped
    declaration, not a list of banned substrings, decides what an endpoint may call.
    """
    import inspect

    source = inspect.getsource(app_module(caller))
    assert_sources(ROOT, {caller: source})
    with pytest.raises(AssertionError, match="private API"):
        assert_sources(ROOT, {caller: source + "\n" + violation})


@pytest.mark.parametrize(
    "source",
    [
        "import app.api.v1.endpoints as web",
        "from app.api.v1.endpoints import users as web",
        "from ..api.v1 import endpoints as web",
        "import app.api as web\nhandler = web.v1.endpoints.users",
        "from importlib import import_module as load\nload('app.api.v1.endpoints.users')",
        "def broken(:",
    ],
)
def test_service_inversion_rejects_real_dependencies(source: str) -> None:
    assert endpoint_dependency_violations(source, "app.services.example")


@pytest.mark.parametrize(
    "source",
    [
        "import sys\nsys.modules['app.api.v1.endpoints.users']",
        "import importlib\ngetattr(importlib, 'import_module')('app.api.v1.endpoints.users')",
        "import importlib.util\nimportlib.util.find_spec('app.api.v1.endpoints.users')",
        "exec('from app.api.v1.endpoints import users')",
    ],
)
def test_service_inversion_follows_dynamic_forms(source: str) -> None:
    """#33 runs on the shared dependency-rule resolver, so it sees every form the resolver follows."""
    assert endpoint_dependency_violations(source, "app.services.example")


def test_service_inversion_allows_caller_metadata_strings() -> None:
    source = "CALLER_ROLES = {'app.api.v1.endpoints.example': 'query_adapter'}"
    assert endpoint_dependency_violations(source, "app.services.example") == []


@pytest.mark.parametrize(
    "source",
    [
        "from app.services._risk_questionnaires import missing",
        "from app.services._risk_questionnaires.policy import can_send_questionnaire",
        "from app.services._risk_questionnaires import open_questionnaire_for_user as operation",
        "import app.services._risk_questionnaires as api\napi.open_questionnaire_for_user(None)",
        "from ...services import _risk_questionnaires as api\napi.open_questionnaire_for_user(None)",
        "from app.services._risk_questionnaires import *",
        "import app.services._risk_questionnaires as api\ngetattr(api, 'read_questionnaire_detail')",
        "from importlib import import_module as load\nload('app.services._risk_questionnaires')",
        "import app.services._risk_questionnaires as api\nconsume(api)",
        "import app.services._risk_questionnaires as api\nif flag:\n api = unrelated\n"
        "api.open_questionnaire_for_user(None)",
        # Dynamic forms the dependency-rule resolver also follows (R2-Spec-O1, R2-Std-S1).
        "import sys\nsys.modules['app.services._risk_questionnaires.lifecycle']",
        "import sys\nsys.modules['app.services._risk_questionnaires'].open_questionnaire_for_user(None)",
        "import sys\nsys.modules[computed]",
        "import importlib.util\nimportlib.util.find_spec('app.services._risk_questionnaires.lifecycle')",
        "import importlib.util\nspec = importlib.util.find_spec('app.services._risk_questionnaires.lifecycle')\n"
        "importlib.util.module_from_spec(spec)",
        "import pkgutil\npkgutil.resolve_name('app.services._risk_questionnaires.lifecycle:read_questionnaire_detail')",
        "exec('from app.services._risk_questionnaires.lifecycle import open_questionnaire_for_user')",
        "eval('__import__(\"app.services._risk_questionnaires\")')",
        "exec(code)",
        "import importlib\ngetattr(importlib, 'import_module')('app.services._risk_questionnaires.lifecycle')",
        "import importlib\nimportlib.import_module(name='app.services._risk_questionnaires.lifecycle')",
    ],
)
def test_new_endpoint_cannot_escape_restrictive_default(source: str) -> None:
    assert violations(source, "app.api.endpoints.renamed", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "source",
    [
        "from app.services._risk_questionnaires import read_questionnaire_detail as operation\noperation(None)",
        "import app.services._risk_questionnaires as api\napi.read_questionnaire_detail(None)",
    ],
)
def test_new_endpoint_may_use_declared_lifecycle_surface(source: str) -> None:
    assert violations(source, "app.api.endpoints.renamed", load_surfaces(ROOT)) == []


def test_exports_resolve_without_implementation_location_pins() -> None:

    for surface in load_surfaces(ROOT):
        package = app_module(surface.package)
        assert package.__all__ == list(surface.exports)
        for name in surface.exports:
            assert getattr(package, name) is not None
        for facade_name in surface.facades:
            facade = app_module(facade_name)
            assert facade.__all__ == package.__all__
            for name in surface.exports:
                assert getattr(facade, name) is getattr(package, name)


def test_function_resolves_later_module_boundary_import() -> None:
    source = "def call():\n q.open_questionnaire_for_user()\nimport app.services._risk_questionnaires as q\ncall()"
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "argument", ["'app.services._risk_questionnaires'", "package='app.services._risk_questionnaires'"]
)
def test_relative_dynamic_import_uses_supplied_package(argument: str) -> None:
    source = "from importlib import import_module\nmodule = import_module('.workflow', " + argument + ")"
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


def test_internal_module_move_preserves_real_http_journey(tmp_path: Path) -> None:
    """Move implementation only; execute the existing authorized/denied HTTP callers unchanged."""
    import os
    import shutil
    import subprocess
    import sys

    sandbox = tmp_path / "repo"
    shutil.copytree(ROOT / "backend/app", sandbox / "backend/app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        ROOT / "tests", sandbox / "tests", ignore=shutil.ignore_patterns("__pycache__", "results", "node_modules")
    )
    shutil.copy2(ROOT / "backend/pytest.ini", sandbox / "backend/pytest.ini")
    move_implementation(sandbox, "app.services._risk_questionnaires", "open_questionnaire_detail")
    assert load_surfaces(sandbox) == load_surfaces(ROOT)
    journey = "tests/backend/pytest/api/v1/test_risk_questionnaires.py"
    assert (sandbox / journey).read_bytes() == (ROOT / journey).read_bytes()
    environment = os.environ.copy()
    environment.update(
        {
            "PYTHONPATH": str(sandbox / "backend") + os.pathsep + str(sandbox),
            "TEST_DATABASE_URL": "sqlite+aiosqlite:///:memory:",
            "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
        }
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--config-file",
            "pytest.ini",
            "--no-cov",
            "-q",
            "../" + journey + "::test_open_questionnaire_transitions_for_eligible_user_and_is_idempotent",
            "../" + journey + "::test_open_questionnaire_forbidden_for_ineligible_user",
        ],
        cwd=sandbox / "backend",
        env=environment,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout


def test_all_service_and_endpoint_callers_use_declared_pilot_boundaries() -> None:
    exceptions = load_exceptions(Path(__file__).with_name("_private_api_exceptions.toml"))
    errors = caller_violations(ROOT, exceptions=exceptions)
    assert errors == [], "\n".join(errors)


def test_sandbox_scan_cannot_silently_skip_a_scanned_folder(tmp_path: Path) -> None:
    """A move proof that copies only part of the tree cannot pass on a smaller scan."""
    _copy_declared_initializers(tmp_path)
    (tmp_path / "backend/scripts").mkdir()
    with pytest.raises(AssertionError, match="scan folder missing"):
        caller_violations(tmp_path)
    (tmp_path / "scripts").mkdir()
    assert caller_violations(tmp_path) == []
    (tmp_path / "scripts/seeded.py").write_text("from app.services._risk_questionnaires.lifecycle import x\n")
    assert caller_violations(tmp_path)


_SEEDED_EXCEPTION = """[[exceptions]]
caller = "app.services._authorization_capabilities.risks"
target = "app.services._risk_questionnaires.policy.can_send_questionnaire"
expires = 2026-12-05
reason = "Seeded reviewed leaf dependency."
"""


def test_exception_expiry_and_endpoint_scope_are_enforced(tmp_path: Path) -> None:
    from datetime import date

    path = tmp_path / "exceptions.toml"
    path.write_text(_SEEDED_EXCEPTION)
    assert load_exceptions(path, today=date(2026, 12, 5)) == frozenset(
        {
            (
                "app.services._authorization_capabilities.risks",
                "app.services._risk_questionnaires.policy.can_send_questionnaire",
            )
        }
    )
    with pytest.raises(AssertionError, match="expired"):
        load_exceptions(path, today=date(2026, 12, 6))
    seeded_caller = "app.services._authorization_capabilities.risks"
    path.write_text(_SEEDED_EXCEPTION.replace(seeded_caller, "app.api.endpoints.new"))
    with pytest.raises(AssertionError, match="caller exception"):
        load_exceptions(path, today=date(2026, 10, 11))


def test_reviewed_exception_list_is_empty() -> None:
    """Retired leaf imports may not silently return through a renewed exception."""
    assert load_exceptions(Path(__file__).with_name("_private_api_exceptions.toml")) == frozenset()


@pytest.mark.parametrize(
    ("caller", "leaf", "declared"),
    [
        (
            "app.services._authorization_capabilities.risks",
            "from app.services._risk_questionnaires.policy import can_send_questionnaire",
            "from app.services._risk_questionnaires import can_send_questionnaire",
        ),
        (
            "app.services._authorization_capabilities.controls",
            "def build(control):\n from app.services._control_execution.workflow import control_is_executable\n"
            " return control_is_executable(control)",
            "def build(control):\n from app.services._control_execution import control_is_executable\n"
            " return control_is_executable(control)",
        ),
    ],
)
def test_capability_projections_use_declared_names_not_leaf_modules(caller: str, leaf: str, declared: str) -> None:
    surfaces = load_surfaces(ROOT)
    assert violations(leaf, caller, surfaces)
    assert violations(declared, caller, surfaces) == []


@pytest.mark.parametrize("caller", ["app.core.example", "app.jobs.worker", "scripts.local_cli"])
def test_non_service_production_callers_cannot_import_implementation(caller: str) -> None:
    source = "from app.services._risk_questionnaires.lifecycle import read_questionnaire_detail"
    assert violations(source, caller, load_surfaces(ROOT))


def test_internal_dynamic_import_cannot_hide_cross_package_target() -> None:
    surfaces = load_surfaces(ROOT)
    caller = "app.services._risk_questionnaires.workflow"
    assert violations("from importlib import import_module\nimport_module(name)", caller, surfaces)
    assert violations(
        "from importlib import import_module\nimport_module('.workflow', 'app.services._control_execution')",
        caller,
        surfaces,
    )
    assert (
        violations(
            "from importlib import import_module\nimport_module('.policy', 'app.services._risk_questionnaires')",
            caller,
            surfaces,
        )
        == []
    )


@pytest.mark.parametrize(
    "mutation, diagnostic",
    [
        ('"op": ("service",),', "duplicate declaration key"),
        ('"nonexistent": ("endpoint",),', "support service callers"),
        ('"nonexistent": ("service", "service"),', "duplicate caller class"),
        ('"nonexistent": ("service", "unassigned"),', "unassigned caller class"),
    ],
)
def test_invalid_declaration_mutations_fail_closed(tmp_path: Path, mutation: str, diagnostic: str) -> None:
    _seed_package(
        tmp_path, "_seeded", _SEEDED_DECLARATION.replace("CALLER_EXPORTS = {", "CALLER_EXPORTS = {" + mutation)
    )
    with pytest.raises(AssertionError, match=diagnostic):
        load_surfaces(tmp_path)


def test_missing_export_binding_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import _risk_questionnaires as package

    monkeypatch.delattr(package, "read_questionnaire_detail")
    with pytest.raises(AttributeError, match="read_questionnaire_detail"):
        test_exports_resolve_without_implementation_location_pins()


@pytest.mark.parametrize(
    "mutation",
    [
        '_EXPORTS["op"] = ("app.services._risk_questionnaires.workflow", "open_questionnaire_for_user")',
        '_EXPORTS.update({"op": ("app.services._risk_questionnaires.workflow", "open_questionnaire_for_user")})',
        'alias = _EXPORTS\nalias["op"] = ("app.services._risk_questionnaires.workflow", "open_questionnaire_for_user")',
        '_EXPORTS = {"op": ("app.services._risk_questionnaires.workflow", "open_questionnaire_for_user")}',
    ],
)
def test_mutated_dynamic_target_map_cannot_hide_private_import(mutation: str) -> None:
    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        + mutation
        + '\nmodule_name, attr = _EXPORTS["op"]\n'
        "module = import_module(module_name)\nmodule.open_questionnaire_for_user(None)\n"
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "mutation",
    [
        'if flag:\n _EXPORTS["op"] = ("app.services._risk_questionnaires.workflow", "open_questionnaire_for_user")',
        'def change():\n _EXPORTS["op"] = ("app.services._risk_questionnaires.workflow", '
        '"open_questionnaire_for_user")\nchange()',
    ],
)
def test_later_branch_or_function_target_map_mutation_is_not_trusted(mutation: str) -> None:
    test_mutated_dynamic_target_map_cannot_hide_private_import(mutation)


def test_dynamic_target_map_function_parameter_shadow_is_not_trusted() -> None:
    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'def call(_EXPORTS):\n module_name, attr = _EXPORTS["op"]\n import_module(module_name)\n'
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


def test_immutable_internal_lazy_export_map_remains_supported() -> None:
    source = (ROOT / "backend/app/services/_riskhub_config/__init__.py").read_text()
    assert violations(source, "app.services._riskhub_config", load_surfaces(ROOT), is_package=True) == []


def test_shadowed_list_cannot_smuggle_target_map_mutation() -> None:
    mutation = (
        'def list(value):\n value["op"] = ("app.services._risk_questionnaires.workflow", '
        '"open_questionnaire_for_user")\n return []\n__all__ = list(_EXPORTS)'
    )
    test_mutated_dynamic_target_map_cannot_hide_private_import(mutation)


@pytest.mark.parametrize(
    "function",
    [
        "def run(module_name):\n return import_module(module_name)",
        'def run(module_name="math"):\n return import_module(module_name)',
        "run = lambda module_name: import_module(module_name)",
    ],
)
def test_inner_parameter_does_not_inherit_outer_inferred_import_target(function: str) -> None:
    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'module_name, attr = _EXPORTS["op"]\n' + function + '\nrun("app.services._risk_questionnaires.workflow")\n'
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "mutation",
    [
        'module_name: str = "app.services._risk_questionnaires.workflow"',
        'module_name += ".unexpected"',
        'for module_name in ["app.services._risk_questionnaires.workflow"]:\n pass',
        '(module_name := "app.services._risk_questionnaires.workflow")',
        'module_name, attr = external_targets["op"]',
    ],
)
def test_unsupported_target_rebinding_invalidates_finite_inference(mutation: str) -> None:
    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'module_name, attr = _EXPORTS["op"]\n' + mutation + "\nimport_module(module_name)\n"
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


def test_unexecuted_branch_cannot_replace_unknown_target_with_trusted_inference() -> None:
    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'module_name = "app.services._risk_questionnaires.workflow"\n'
        'if False:\n module_name, attr = _EXPORTS["op"]\nimport_module(module_name)\n'
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "binding",
    [
        "for module_name in []:\n pass",
        "match incoming:\n case module_name:\n  pass",
        "try:\n pass\nexcept Exception as module_name:\n pass",
        "from external_plugin import *",
        'def change():\n global module_name\n module_name = "app.services._risk_questionnaires.workflow"\nchange()',
    ],
)
def test_finite_target_requires_one_unconditional_unescaped_binding(binding: str) -> None:
    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'module_name, attr = _EXPORTS["op"]\n' + binding + "\nimport_module(module_name)\n"
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


_SEEDED_CALLERS = {
    "endpoint": "app.api.v1.endpoints.seeded_boundary_probe",
    "service": "app.services.seeded_boundary_probe",
}
_SEEDED_UNDECLARED = "seeded_undeclared_name"


def _registry_drift(tree: Path, required: Path, pending: Path, *, ceiling: int = 0, floor: int = 0):
    """Registry drift for the declarations discovered under `tree` and two registry files."""
    return declaration_registry_drift(
        declared_packages(tree),
        load_required_packages(required),
        load_pending_declarations(pending),
        ceiling=ceiling,
        floor=floor,
    )


def test_private_api_declaration_registries_match_discovery() -> None:
    drift = _registry_drift(
        ROOT,
        REQUIRED_PACKAGES,
        PENDING_DECLARATIONS,
        ceiling=PENDING_DECLARATION_CEILING,
        floor=REQUIRED_PACKAGE_FLOOR,
    )
    assert drift == {}
    # The pending list is empty, so every required package is declared.
    required = set(load_required_packages())
    assert required <= {package.removeprefix("app.services.") for package in declared_packages(ROOT)}


def _declared_leaf_probe(surface) -> tuple[str, str]:
    """A declared name and the implementation module that defines it, read from the loaded package."""

    package = app_module(surface.package)
    for name in sorted(surface.exports):
        value = getattr(package, name)
        module = getattr(value, "__module__", None)
        if getattr(value, "__name__", None) != name or not isinstance(module, str):
            continue
        if not module.startswith(surface.package + "."):
            continue
        if module[len(surface.package) + 1 :].split(".")[0] in surface.exports:
            continue  # A leaf named like a declared value would make the probe ambiguous.
        if getattr(app_module(module), name, None) is value:
            return name, module
    raise AssertionError(f"{surface.package} declares no name defined in an implementation module")


@pytest.mark.parametrize("package", declared_packages(ROOT))
def test_every_declared_package_rejects_seeded_bypasses(package: str) -> None:
    """Runs for each discovered declaration, so a new tranche is covered by declaring alone."""
    surfaces = load_surfaces(ROOT)
    surface = next(surface for surface in surfaces if surface.package == package)
    name, leaf = _declared_leaf_probe(surface)
    assert _SEEDED_UNDECLARED not in surface.exports
    for caller in _SEEDED_CALLERS.values():
        assert violations(f"from {leaf} import {name}", caller, surfaces), (caller, leaf)
    assert violations(f"from {package} import {_SEEDED_UNDECLARED}", _SEEDED_CALLERS["endpoint"], surfaces)

    declared = f"from {package} import {name}"
    assert violations(declared, _SEEDED_CALLERS["service"], surfaces) == []
    classes = surface.exports[name]
    allowed_endpoints = [_SEEDED_CALLERS["endpoint"]] if "endpoint" in classes else []
    allowed_endpoints += [caller for caller, role in sorted(surface.roles.items()) if role in classes]
    for caller in allowed_endpoints:
        assert violations(declared, caller, surfaces) == [], caller
    if not allowed_endpoints:
        assert violations(declared, _SEEDED_CALLERS["endpoint"], surfaces)


_SEEDED_DECLARATION = (
    'CALLER_EXPORTS = {"op": ("service",)}\nCALLER_ROLES = {}\nCALLER_FACADES = ()\n__all__ = ["op"]\n'
)


def _seed_package(root: Path, relative: str, initializer: str) -> Path:
    package = root / "backend/app/services" / relative
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(initializer)
    return package


def test_seeded_package_is_discovered_and_enforced_without_checker_edit(tmp_path: Path) -> None:
    seeded = _seed_package(tmp_path, "_seeded", '"""Seeded."""\n' + _SEEDED_DECLARATION + "from .leaf import op\n")
    (seeded / "leaf.py").write_text("def op():\n    return None\n")
    _seed_package(tmp_path, "_undeclared", '"""No caller declaration."""\n')
    assert declared_packages(tmp_path) == ("app.services._seeded",)
    surfaces = load_surfaces(tmp_path)
    assert violations("from app.services._seeded.leaf import op", _SEEDED_CALLERS["service"], surfaces)
    assert violations("from app.services._seeded.leaf import op", _SEEDED_CALLERS["endpoint"], surfaces)
    assert violations("from app.services._seeded import other", _SEEDED_CALLERS["endpoint"], surfaces)
    assert violations("from app.services._seeded import op", _SEEDED_CALLERS["service"], surfaces) == []
    # A declaring package outside the required list is enforced and causes no registry drift.
    pending = tmp_path / "pending.toml"
    pending.write_text(_pending_registry())
    required = tmp_path / "required.toml"
    required.write_text(_required_registry("_required"))
    _seed_package(tmp_path, "_required", '"""Required and declared."""\n' + _SEEDED_DECLARATION)
    assert _registry_drift(tmp_path, required, pending) == {}


@pytest.mark.parametrize(
    ("relative", "initializer"),
    [
        ("_seeded", "if flag:\n    " + _SEEDED_DECLARATION.replace("\n", "\n    ")),
        ("_seeded", "def build():\n    CALLER_EXPORTS = {}\n" + _SEEDED_DECLARATION),
        ("_seeded", _SEEDED_DECLARATION.replace("CALLER_EXPORTS =", "CALLER_EXPORTS: dict =")),
        ("_seeded", _SEEDED_DECLARATION + 'CALLER_EXPORTS |= {"more": ("service",)}\n'),
        ("_seeded", _SEEDED_DECLARATION.replace("CALLER_ROLES = {}", "CALLER_ROLES = ROLES = {}")),
        ("_seeded", _SEEDED_DECLARATION.replace("CALLER_ROLES = {}\n", "from .roles import CALLER_ROLES\n")),
        ("_seeded/sub", _SEEDED_DECLARATION),
        ("_seeded", _SEEDED_DECLARATION + 'CALLER_EXPORTS.update({"more": ("service",)})\n'),
        ("_seeded", _SEEDED_DECLARATION + 'CALLER_EXPORTS["more"] = ("service",)\n'),
        ("_seeded", _SEEDED_DECLARATION + "del CALLER_FACADES\nCALLER_FACADES = ()\n"),
        ("_seeded", _SEEDED_DECLARATION + "register(CALLER_ROLES)\n"),
        ("_seeded", _SEEDED_DECLARATION + "try:\n    pass\nexcept Exception as CALLER_ROLES:\n    pass\n"),
        ("_seeded", _SEEDED_DECLARATION + "match value:\n    case CALLER_ROLES:\n        pass\n"),
        ("_seeded", _SEEDED_DECLARATION + "match value:\n    case [*CALLER_ROLES]:\n        pass\n"),
        ("_seeded", _SEEDED_DECLARATION + "match value:\n    case {**CALLER_ROLES}:\n        pass\n"),
        (
            "_seeded",
            "import sys\n" + _SEEDED_DECLARATION + 'setattr(sys.modules[__name__], "CALLER_EXPORTS", {})\n',
        ),
        ("_seeded", _SEEDED_DECLARATION + 'globals()["CALLER_EXPORTS"] = {}\n'),
        ("_seeded", "import sys\n" + _SEEDED_DECLARATION + "sys.modules[__name__].CALLER_EXPORTS = {}\n"),
        ("_seeded", _SEEDED_DECLARATION + "from .more import *\n"),
        ("_seeded", "def list(value):\n    value.clear()\n    return []\n" + _SEEDED_DECLARATION),
    ],
    ids=[
        "conditional",
        "function",
        "annotated",
        "augmented",
        "chained",
        "imported",
        "nested-package",
        "method-call",
        "item-assignment",
        "deleted",
        "argument-escape",
        "except-capture",
        "match-capture",
        "match-star",
        "match-rest",
        "setattr-string",
        "globals-string",
        "module-attribute",
        "wildcard-import",
        "shadowed-list",
    ],
)
def test_seeded_declaration_outside_one_top_level_literal_fails_closed(
    tmp_path: Path, relative: str, initializer: str
) -> None:
    _seed_package(tmp_path, relative, initializer)
    with pytest.raises(AssertionError, match="private API .*declaration"):
        declared_packages(tmp_path)


def test_seeded_declaration_in_leaf_module_fails_closed(tmp_path: Path) -> None:
    package = _seed_package(tmp_path, "_seeded", '"""Seeded."""\n')
    (package / "leaf.py").write_text(_SEEDED_DECLARATION)
    with pytest.raises(AssertionError, match="private API .*declaration"):
        declared_packages(tmp_path)


def _copy_declared_initializers(target: Path) -> None:
    import shutil

    for package in declared_packages(ROOT):
        relative = Path("backend", *package.split("."), "__init__.py")
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target / relative)


def _pending_registry(*packages: str) -> str:
    """A synthetic pending registry, so seeded cases never depend on which packages are still pending."""
    header = 'schema_version = 1\nkind = "architecture"\ndecision = "ARC-05"\n'
    if not packages:
        return header + "pending = []\n"
    entries = "".join(
        f'\n[[pending]]\npackage = "{package}"\nreason = "Seeded pending reason."\nissue = "#254"\n'
        for package in packages
    )
    return header + entries


def _required_registry(*packages: str) -> str:
    listed = "".join(f'  "{package}",\n' for package in packages)
    return f'schema_version = 1\nkind = "architecture"\ndecision = "ARC-05"\npackages = [\n{listed}]\n'


def test_seeded_dropped_required_declaration_fails(tmp_path: Path) -> None:
    _copy_declared_initializers(tmp_path)
    required = tmp_path / "required.toml"
    required.write_text(_required_registry(*(package.rpartition(".")[2] for package in declared_packages(ROOT))))
    pending = tmp_path / "pending.toml"
    pending.write_text(_pending_registry())
    assert _registry_drift(tmp_path, required, pending, floor=REQUIRED_PACKAGE_FLOOR) == {}
    _seed_package(tmp_path, "_quarterly_comparison", '"""Declaration removed."""\n')
    drift = _registry_drift(tmp_path, required, pending, floor=REQUIRED_PACKAGE_FLOOR)
    assert drift == {"undeclared_not_pending": ["_quarterly_comparison"]}


def test_seeded_required_package_dropped_with_its_declaration_fails(tmp_path: Path) -> None:
    """Removing a package from the required list and its declaration together is not silent."""
    _copy_declared_initializers(tmp_path)
    remaining = [
        package.rpartition(".")[2] for package in declared_packages(ROOT) if package != "app.services._vendor_links"
    ]
    required = tmp_path / "required.toml"
    required.write_text(_required_registry(*remaining))
    pending = tmp_path / "pending.toml"
    pending.write_text(_pending_registry())
    _seed_package(tmp_path, "_vendor_links", '"""Declaration removed."""\n')
    # Without the floor the two registries and discovery still agree.
    assert _registry_drift(tmp_path, required, pending) == {}
    assert _registry_drift(tmp_path, required, pending, floor=REQUIRED_PACKAGE_FLOOR) == {
        "under_floor": [f"{REQUIRED_PACKAGE_FLOOR - 1} < {REQUIRED_PACKAGE_FLOOR}"]
    }


def test_seeded_stale_pending_entry_fails(tmp_path: Path) -> None:
    (tmp_path / "backend/app/services").mkdir(parents=True)
    pending = tmp_path / "pending.toml"
    pending.write_text(_pending_registry("_seeded_pending"))
    required = tmp_path / "required.toml"
    required.write_text(_required_registry("_seeded_pending"))
    assert _registry_drift(tmp_path, required, pending, ceiling=1) == {}
    _seed_package(tmp_path, "_seeded_pending", '"""Newly declared."""\n' + _SEEDED_DECLARATION)
    assert "app.services._seeded_pending" in {surface.package for surface in load_surfaces(tmp_path)}
    drift = _registry_drift(tmp_path, required, pending, ceiling=1)
    assert drift == {"stale_pending": ["_seeded_pending"]}


def test_seeded_pending_growth_beyond_ceiling_fails(tmp_path: Path) -> None:
    # At the real ceiling, one entry more than the pin fails, and an entry that is not required fails.
    fillers = tuple(f"_seeded_pending_{index}" for index in range(PENDING_DECLARATION_CEILING))
    path = tmp_path / "pending.toml"
    path.write_text(_pending_registry(*fillers))
    ceiling = PENDING_DECLARATION_CEILING
    assert declaration_registry_drift((), fillers, load_pending_declarations(path), ceiling=ceiling) == {}
    path.write_text(_pending_registry(*fillers, "_local_auth"))
    assert declaration_registry_drift(
        (), fillers, load_pending_declarations(path), ceiling=PENDING_DECLARATION_CEILING
    ) == {
        "pending_not_required": ["_local_auth"],
        "over_ceiling": [f"{PENDING_DECLARATION_CEILING + 1} > {PENDING_DECLARATION_CEILING}"],
    }
    # Once a tranche lowers the pin, the same entries no longer fit: a retired entry cannot return.
    pair = ("_seeded_first", "_seeded_second")
    path.write_text(_pending_registry(*pair))
    assert declaration_registry_drift((), pair, load_pending_declarations(path), ceiling=2) == {}
    assert declaration_registry_drift((), pair, load_pending_declarations(path), ceiling=1) == {
        "over_ceiling": ["2 > 1"]
    }


def test_empty_pending_registry_loads_and_matches_a_fully_declared_tree(tmp_path: Path) -> None:
    path = tmp_path / "pending.toml"
    path.write_text(_pending_registry())
    assert load_pending_declarations(path) == ()
    assert declaration_registry_drift(("app.services._done",), ("_done",), (), ceiling=0) == {}


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        ('reason = "Seeded pending reason."', 'reason = " "', "pending reason"),
        ('issue = "#254"', 'issue = "#999"', "pending issue"),
        ('issue = "#254"', 'issue = "#254"\nexpires_at = "2027-01-31"', "pending fields"),
        ('package = "_seeded_second"', 'package = "_seeded_first"', "duplicate pending"),
        ('package = "_seeded_first"', 'package = "seeded_first"', "pending package"),
        ('kind = "architecture"', 'kind = "temporary_exceptions"', "expected kind=architecture"),
        ('decision = "ARC-05"', 'decision = "ARC-05"\nexpires_at = "2099-01-01"', "expiry belongs"),
        ("pending = []", "", "kind', 'schema_version"),
    ],
)
def test_pending_registry_fails_closed(tmp_path: Path, old: str, new: str, diagnostic: str) -> None:
    original = _pending_registry() if old == "pending = []" else _pending_registry("_seeded_first", "_seeded_second")
    assert old in original
    path = tmp_path / "pending.toml"
    path.write_text(original)
    load_pending_declarations(path)  # The unseeded registry is valid.
    path.write_text(original.replace(old, new, 1))
    with pytest.raises(AssertionError, match=diagnostic):
        load_pending_declarations(path)


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        ('kind = "architecture"', 'kind = "temporary_exceptions"', "expected kind=architecture"),
        ('decision = "ARC-05"', 'decision = "ARC-05"\nexpires_at = "2099-01-01"', "expiry belongs"),
        ('  "_admin_telemetry",', '  "_admin_telemetry",\n  "_admin_telemetry",', "duplicate required"),
        ('  "_admin_telemetry",', '  "app.services._admin_telemetry",', "required package"),
    ],
)
def test_required_registry_is_durable_and_fails_closed(tmp_path: Path, old: str, new: str, diagnostic: str) -> None:
    original = REQUIRED_PACKAGES.read_text()
    assert old in original
    path = tmp_path / REQUIRED_PACKAGES.name
    path.write_text(original.replace(old, new, 1))
    with pytest.raises(AssertionError, match=diagnostic):
        load_required_packages(path)


@pytest.mark.parametrize("target", ["os:getcwd", "app.main", "app.main:app.router", "app..main:app"])
def test_seeded_targets_reject_external_modules_and_attribute_chains(target):
    with pytest.raises(ValueError):
        app_object(target)


def test_import_must_belong_to_the_checkout_before_loading(tmp_path, monkeypatch):
    import app

    shadow = tmp_path / "shadowed_fixture.py"
    shadow.write_text("raise AssertionError('The shadow module must not execute')\n")
    monkeypatch.setattr(app, "__path__", [str(tmp_path), *app.__path__])
    with pytest.raises(ImportError, match="Unexpected source"):
        app_module("app.shadowed_fixture")


def _loaded_caller(caller: str, target: str):
    """Model the binding by identity on an unregistered caller, without executing source."""
    from types import ModuleType

    module = ModuleType(caller)
    module.operation = app_object(target)
    return module


def endpoint_modules() -> list[str]:
    import pkgutil

    import app.api.v1.endpoints as endpoints

    walked = [info.name for info in pkgutil.walk_packages(endpoints.__path__, endpoints.__name__ + ".")]
    return [*walked, *sorted(HTTP_ADAPTERS_OUTSIDE_API)]


def _real_endpoint_holdings() -> list[str]:

    surfaces = load_surfaces(ROOT)
    exported = exported_objects(surfaces)
    modules = endpoint_modules()
    assert len(modules) > 100
    return [error for name in modules for error in bound_object_violations(app_module(name), surfaces, exported)]


def test_endpoints_hold_only_objects_declared_for_their_role() -> None:
    """Whatever import path it took, an endpoint holds no undeclared private object and no
    declared object outside its role."""
    pinned = load_pinned_holdings()
    assert holding_drift(_real_endpoint_holdings(), pinned, ceiling=PINNED_HOLDING_CEILING) == {}


@pytest.mark.parametrize(
    ("adapter", "package", "public_module", "name"),
    [
        ("controls.crud.detail", "_control_execution", "authorization_capabilities", "control_capabilities"),
        ("dashboard.quarterly", "_quarterly_comparison", "quarterly_comparison_service", "build_quarterly_comparison"),
    ],
)
def test_specialized_read_adapter_only_gets_its_declared_operation(
    adapter: str, package: str, public_module: str, name: str
) -> None:
    surfaces = load_surfaces(ROOT)
    caller = f"app.api.v1.endpoints.{adapter}"
    other = "app.api.v1.endpoints.seeded_probe"
    root = f"app.services.{package}"
    surface = next(item for item in surfaces if item.package == root)
    assert {key for key, roles in surface.exports.items() if surface.role(caller) in roles} == {name}
    assert [endpoint for endpoint in surface.roles if surface.role(endpoint) == surface.role(caller)] == [caller]
    direct = f"from {root} import {name}"
    assert violations(direct, caller, surfaces) == []
    assert violations(direct, other, surfaces)
    # The same object reaches the endpoint via the stable public module.
    reexport = f"app.services.{public_module}:{name}"
    assert bound_object_violations(_loaded_caller(caller, reexport), surfaces) == []
    assert bound_object_violations(_loaded_caller(other, reexport), surfaces)


_SEEDED_HOLDING = (
    "private API app.api.v1.endpoints.seeded_probe: holds flag_orphaned_items = "
    "app.services._orphaned_items.flag_orphaned_items outside its declared role"
)
_SEEDED_REGISTRY = """schema_version = 1
kind = "architecture"
decision = "ARC-05"

[[holdings]]
caller = "app.api.v1.endpoints.seeded_probe"
holds = "app.services._orphaned_items.flag_orphaned_items"
reason = "Seeded holding."
issue = "#254"
"""


def test_seeded_holding_drift_fails(tmp_path: Path) -> None:
    path = tmp_path / "holdings.toml"
    path.write_text(_SEEDED_REGISTRY)
    pinned = load_pinned_holdings(path)
    assert holding_drift([_SEEDED_HOLDING], pinned, ceiling=1) == {}
    assert holding_drift([_SEEDED_HOLDING], frozenset(), ceiling=PINNED_HOLDING_CEILING) == {
        "unpinned": [_SEEDED_HOLDING]
    }
    # Even an exact pin cannot restore an exception after the ceiling drops to zero.
    assert holding_drift([_SEEDED_HOLDING], pinned, ceiling=PINNED_HOLDING_CEILING) == {"over_ceiling": ["1 > 0"]}
    caller, target = next(iter(pinned))
    assert holding_drift([], pinned, ceiling=1) == {"stale_pinned": [f"{caller} holds {target}"]}
    retargeted = _SEEDED_HOLDING.replace("seeded_probe", "other_probe")
    assert holding_drift([retargeted], pinned, ceiling=1) == {
        "stale_pinned": [f"{caller} holds {target}"],
        "unpinned": [retargeted],
    }


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        ('issue = "#254"', 'issue = "#254"\nexpires = 2027-01-31', "pinned holding fields"),
        ('issue = "#254"', 'issue = "#999"', "pinned holding issue"),
        ('reason = "Seeded holding."', 'reason = " "', "pinned holding reason"),
        ('caller = "app.api.v1.endpoints.seeded_probe"', 'caller = "app.services.x"', "pinned caller"),
        ('holds = "app.services._orphaned_items.flag_orphaned_items"', 'holds = "app.api.x"', "pinned holding target"),
    ],
)
def test_pinned_holdings_registry_fails_closed(tmp_path: Path, old: str, new: str, diagnostic: str) -> None:
    assert old in _SEEDED_REGISTRY
    path = tmp_path / "holdings.toml"
    path.write_text(_SEEDED_REGISTRY.replace(old, new, 1))
    with pytest.raises(AssertionError, match=diagnostic):
        load_pinned_holdings(path)


@pytest.mark.parametrize(
    ("caller", "source", "target", "static"),
    [
        # A service-only or role-restricted name re-exported by a public service module:
        # the import statement names a public module, so only the bound object shows it.
        (
            "app.api.v1.endpoints.kris.history",
            "from app.services.kri_deadline_service import KRIHistoryService",
            "app.services.kri_deadline_service:KRIHistoryService",
            False,
        ),
        (
            "app.api.v1.endpoints.seeded_probe",
            "from app.services.ad_deprovision_service import flag_orphaned_items",
            "app.services.ad_deprovision_service:flag_orphaned_items",
            False,
        ),
        # An undeclared implementation object reached by a dynamic import.
        (
            "app.api.v1.endpoints.seeded_probe",
            "import importlib\nflags = importlib.import_module('app.services._orphaned_items.governance')"
            ".orphan_capability_flags",
            "app.services._orphaned_items.governance:orphan_capability_flags",
            True,
        ),
    ],
)
def test_seeded_object_laundered_past_its_role_is_caught(caller: str, source: str, target: str, static: bool) -> None:
    surfaces = load_surfaces(ROOT)
    assert bool(violations(source, caller, surfaces)) is static
    assert bound_object_violations(_loaded_caller(caller, target), surfaces)


@pytest.mark.parametrize(
    ("caller", "target"),
    [
        ("app.api.v1.endpoints.kris.crud.due_soon", "app.services.kri_deadline_service:KRIHistoryService"),
        ("app.api.v1.endpoints.seeded_probe", "app.services._orphaned_items:get_orphan_stats"),
    ],
)
def test_object_held_within_its_role_is_allowed(caller: str, target: str) -> None:
    assert bound_object_violations(_loaded_caller(caller, target), load_surfaces(ROOT)) == []


def _reexport_sandbox(root: Path) -> Path:
    """A private `_pkgx` whose `forbidden` leaf is re-exported by public modules in each supported form."""
    services = root / "backend/app/services"
    (services / "_pkgx").mkdir(parents=True)
    (root / "backend/app/__init__.py").write_text("")
    (services / "__init__.py").write_text("")
    (services / "_pkgx/forbidden.py").write_text("def f(): ...\n")
    (services / "_pkgx/__init__.py").write_text("from .forbidden import f as f\n")
    (services / "pub_root.py").write_text("from app.services._pkgx import f\n")
    (services / "pub_chain.py").write_text("from app.services.pub_root import f\n")
    (services / "pub_attribute.py").write_text("import app.services._pkgx.forbidden as _impl\nf = _impl.f\n")
    (services / "pub_star.py").write_text("from app.services._pkgx.forbidden import *\n")
    return root


@pytest.mark.parametrize(
    "seeded",
    [
        "from app.services.pub_chain import f",
        "from app.services.pub_attribute import f",
        "from app.services.pub_star import f",
        "from app.services.pub_star import *",
        "from app.services._pkgx import *",
    ],
    ids=["public-chain", "attribute-reexport", "star-reexport", "star-of-star-reexport", "star-of-root"],
)
def test_dependency_rule_follows_public_reexports(tmp_path: Path, seeded: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets

    root = _reexport_sandbox(tmp_path)
    forbidden = ("app.services._pkgx.forbidden",)
    assert forbidden_import_targets(seeded, "app.services._pkgx.other", forbidden, root=root)
    assert (
        forbidden_import_targets(
            "from app.services.pub_root import g", "app.services._pkgx.other", forbidden, root=root
        )
        == []
    )


# Mutate a representative root, so a change to any real package's wiring or
# formatting cannot silently invalidate the probes. The full scan below still
# checks every production root independently.
_LAZY_ROOT = "app.services._seeded"
_LAZY_SOURCE = """from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._seeded.impl import op as op
    from app.services._seeded.impl import other as other

CALLER_EXPORTS = {
    "op": ("service",),
    "other": ("service",),
}
_BINDINGS = {
    "op": lambda: import_module("app.services._seeded.impl").op,
    "other": lambda: import_module("app.services._seeded.impl").other,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
"""
_LAZY_FIRST = '    "op": lambda: import_module("app.services._seeded.impl").op,\n'
_LAZY_RETURN = "    return _BINDINGS[name]()\n"


def test_lazy_roots_resolve_only_through_their_literal_bindings_map() -> None:
    """Dependency rules read `_BINDINGS` statically, so it must be the only lazy resolution."""
    from tests.backend.pytest.architecture._private_api_boundary import lazy_root_violations, production_modules

    lazy = [
        (module, path) for module, path in production_modules(ROOT) if "__getattr__" in path.read_text(encoding="utf-8")
    ]
    assert len(lazy) >= 19
    errors = [error for module, path in lazy for error in lazy_root_violations(path.read_text(), module)]
    assert errors == []


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        # A differently named map with its own resolver.
        ("_BINDINGS", "_LAZY", "_BINDINGS must be one top-level literal"),
        ("_BINDINGS = {", "_EXTRA: dict = {}\n_BINDINGS = {**_EXTRA,", "_BINDINGS must be one top-level literal"),
        (_LAZY_FIRST, _LAZY_FIRST * 2, "_BINDINGS must be one top-level literal"),
        (_LAZY_FIRST, _LAZY_FIRST.replace("lambda:", "lambda arg=None:"), "_BINDINGS must be one top-level literal"),
        (
            _LAZY_FIRST,
            _LAZY_FIRST.replace('"app.services._seeded.impl"', "path"),
            "_BINDINGS must be one top-level literal",
        ),
        (_LAZY_FIRST, _LAZY_FIRST.replace(".op,", ".op(),"), "_BINDINGS must be one top-level literal"),
        (
            "\n\ndef __getattr__",
            "\n_BINDINGS.update({'x': ('app.services._x', 'y')})\n\ndef __getattr__",
            "used outside",
        ),
        ("\n\ndef __getattr__", "\n_BINDINGS = dict(_BINDINGS)\n\ndef __getattr__", "_BINDINGS must be one"),
        (
            _LAZY_RETURN,
            _LAZY_RETURN.replace("return ", "value = ") + "    return value or import_module('app.services._x')\n",
            "resolve only through _BINDINGS",
        ),
        ("\n\ndef __getattr__", "\n\n__getattr__ = print\n\ndef __getattr__", "one top-level function"),
        ("\n\ndef __getattr__", "\n\ndef import_module(name):\n    return name\n\ndef __getattr__", "importlib"),
        # Drift between the three name lists, pair by pair, and between their targets.
        (_LAZY_FIRST, "", "TYPE_CHECKING imports drift"),
        ('    "op": ("service",),\n', "", "_BINDINGS drift"),
        (
            "    from app.services._seeded.impl import op as op\n",
            "",
            "CALLER_EXPORTS drift",
        ),
        (_LAZY_FIRST, _LAZY_FIRST.replace("impl", "other_impl", 1), "TYPE_CHECKING binds op"),
    ],
    ids=[
        "renamed-map",
        "computed-map",
        "duplicate-export",
        "loader-arguments",
        "computed-module",
        "invoked-export",
        "mutated-map",
        "rebound-map",
        "getattr-fallback",
        "getattr-rebound",
        "shadowed-import-module",
        "typing-vs-bindings",
        "bindings-vs-exports",
        "exports-vs-typing",
        "target-drift",
    ],
)
def test_seeded_lazy_root_drift_fails(old: str, new: str, diagnostic: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import lazy_root_violations

    source = _LAZY_SOURCE
    assert lazy_root_violations(source, _LAZY_ROOT) == []
    assert old in source
    seeded = source.replace(old, new) if old == "_BINDINGS" else source.replace(old, new, 1)
    errors = lazy_root_violations(seeded, _LAZY_ROOT)
    assert any(diagnostic in error for error in errors), errors


def test_class_getattr_is_not_a_lazy_module_root() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import lazy_root_violations

    source = "class Proxy:\n    def __getattr__(self, name):\n        return name\n"
    assert lazy_root_violations(source, "app.services.proxy") == []


@pytest.mark.parametrize(
    "seeded",
    [
        "import importlib.util\nimportlib.util.find_spec('app.services._auth_session.outcomes')",
        "import pkgutil\npkgutil.resolve_name('app.services._auth_session.outcomes:resolve_sso_start')",
        "exec('from app.services._auth_session.outcomes import resolve_sso_start')",
        "exec(code)",
        "import sys\nsys.modules[computed]",
        "__import__('app.services._auth_session', fromlist=['outcomes'])",
        "import importlib\nimportlib.import_module(name='app.services._auth_session.outcomes')",
        "import app.services._auth_session.outcomes as leaf\nvars(leaf)['resolve_sso_start']",
        "from app.services._auth_session import outcomes\noutcomes.__dict__['resolve_sso_start']",
    ],
)
def test_dependency_rule_resolves_dynamic_forms(seeded: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets

    module, forbidden = "app.services._auth_session.refresh", ("app.services._auth_session.outcomes",)
    errors = forbidden_import_targets(seeded, module, forbidden)
    assert errors
    assert all("<unresolved" in error or "outcomes" in error for error in errors), errors


def test_literal_keyword_dynamic_import_is_resolved_not_rejected() -> None:
    """`import_module(name="json")` names its target; only a computed target is unresolved."""
    surfaces = load_surfaces(ROOT)
    caller = "app.services.seeded_service"
    assert violations("import importlib\nimportlib.import_module(name='json')", caller, surfaces) == []
    (error,) = violations("import importlib\nimportlib.import_module(target)", caller, surfaces)
    assert "pass a string literal" in error


def test_every_private_package_is_required_or_listed_undeclared() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_undeclared_packages, private_package_drift

    drift = private_package_drift(
        ROOT, load_required_packages(), load_undeclared_packages(), ceiling=UNDECLARED_PACKAGE_CEILING
    )
    assert drift == {}


@pytest.mark.parametrize(
    ("seed", "expected"),
    [
        ("new-package", {"unlisted": ["_seeded_new"]}),
        ("listed-package-declares", {"listed_but_declared": ["_seeded_listed"]}),
        ("listed-package-removed", {"listed_but_missing": ["_seeded_gone"]}),
        ("over-ceiling", {"over_ceiling": ["2 > 1"]}),
    ],
)
def test_seeded_private_package_drift_fails(tmp_path: Path, seed: str, expected: dict[str, list[str]]) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import private_package_drift

    _seed_package(tmp_path, "_seeded_required", '"""Required and declared."""\n' + _SEEDED_DECLARATION)
    _seed_package(tmp_path, "_seeded_listed", '"""Listed, undeclared."""\n')
    required, undeclared, ceiling = ("_seeded_required",), ("_seeded_listed",), 1
    assert private_package_drift(tmp_path, required, undeclared, ceiling=ceiling) == {}
    if seed == "new-package":
        _seed_package(tmp_path, "_seeded_new", '"""A new private package that does not declare."""\n')
    elif seed == "listed-package-declares":
        _seed_package(tmp_path, "_seeded_listed", '"""Now declared."""\n' + _SEEDED_DECLARATION)
    elif seed == "listed-package-removed":
        undeclared += ("_seeded_gone",)
        ceiling = 2
    else:
        _seed_package(tmp_path, "_seeded_second", '"""Listed, undeclared."""\n')
        undeclared += ("_seeded_second",)
    assert private_package_drift(tmp_path, required, undeclared, ceiling=ceiling) == expected


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        ('issue = "#254"', 'issue = "#254"\nexpires = 2027-01-31', "undeclared fields"),
        ('issue = "#254"', 'issue = "#1"', "undeclared issue"),
        ('reason = "Outside the #253 classification; follow-up."', 'reason = " "', "undeclared reason"),
        ('owner = "RiskHub Maintainer"', 'owner = " "', "undeclared owner"),
        ('expires_on = "2027-06-30"', 'expires_on = "2020-01-01"', "expired"),
        ('expires_on = "2027-06-30"', 'expires_on = "not-a-date"', "invalid expires_on"),
        ("max_external_leaf_imports = 1", "max_external_leaf_imports = -1", "max_external_leaf_imports"),
        ('package = "_config"', 'package = "_access_workflow"', "duplicate undeclared"),
        ('package = "_config"', 'package = "config"', "invalid undeclared package"),
    ],
)
def test_undeclared_registry_fails_closed(tmp_path: Path, old: str, new: str, diagnostic: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import UNDECLARED_PACKAGES, load_undeclared_packages

    original = UNDECLARED_PACKAGES.read_text()
    assert old in original
    path = tmp_path / UNDECLARED_PACKAGES.name
    path.write_text(original.replace(old, new, 1))
    with pytest.raises(AssertionError, match=diagnostic):
        load_undeclared_packages(path)


def test_undeclared_packages_external_leaf_imports_do_not_exceed_ratchet() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import (
        load_undeclared_package_ratchets,
        undeclared_leaf_import_violations,
    )

    ratchets = load_undeclared_package_ratchets()
    assert len(ratchets) <= UNDECLARED_PACKAGE_CEILING
    assert undeclared_leaf_import_violations(ROOT, ratchets) == []


def test_seeded_undeclared_leaf_import_growth_fails(tmp_path: Path) -> None:
    from datetime import date

    from tests.backend.pytest.architecture._private_api_boundary import (
        UndeclaredPackageRatchet,
        undeclared_leaf_import_violations,
    )

    pkg = _seed_package(tmp_path, "_seeded_undeclared", '"""Undeclared."""\n')
    (pkg / "leaf.py").write_text("VALUE = 1\n")
    (tmp_path / "backend/scripts").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    ratchets = (
        UndeclaredPackageRatchet(
            package="_seeded_undeclared",
            owner="RiskHub Maintainer",
            expires_on=date(2027, 6, 30),
            max_external_leaf_imports=0,
            reason="Seeded ratchet.",
            issue="#254",
        ),
    )
    assert undeclared_leaf_import_violations(tmp_path, ratchets) == []
    # Internal leaf import inside the same package does not count as external bypass.
    (pkg / "other.py").write_text("from app.services._seeded_undeclared.leaf import VALUE\n")
    assert undeclared_leaf_import_violations(tmp_path, ratchets) == []
    # External leaf import exceeding the ratchet fails.
    (tmp_path / "backend/app/services/caller.py").write_text(
        "from app.services._seeded_undeclared.leaf import VALUE\n"
    )
    errors = undeclared_leaf_import_violations(tmp_path, ratchets)
    assert errors == [
        "private API undeclared _seeded_undeclared: external leaf imports 1 > max_external_leaf_imports=0"
    ]


def test_seeded_undeclared_from_package_leaf_import_fails(tmp_path: Path) -> None:
    from datetime import date

    from tests.backend.pytest.architecture._private_api_boundary import (
        UndeclaredPackageRatchet,
        undeclared_leaf_import_violations,
    )

    pkg = _seed_package(tmp_path, "_seeded_undeclared", '"""Undeclared."""\nPUBLIC_API = 1\n')
    (pkg / "leaf.py").write_text("VALUE = 1\n")
    subpkg = pkg / "subpkg"
    subpkg.mkdir()
    (subpkg / "__init__.py").write_text("SUB_VALUE = 2\n")
    (tmp_path / "backend/scripts").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    ratchets = (
        UndeclaredPackageRatchet(
            package="_seeded_undeclared",
            owner="RiskHub Maintainer",
            expires_on=date(2027, 6, 30),
            max_external_leaf_imports=0,
            reason="Seeded ratchet.",
            issue="#254",
        ),
    )

    # Importing a non-module package-root symbol does not count as a leaf bypass.
    caller_file = tmp_path / "backend/app/services/caller.py"
    caller_file.write_text("from app.services._seeded_undeclared import PUBLIC_API\n")
    assert undeclared_leaf_import_violations(tmp_path, ratchets) == []

    # Importing a leaf module via `from pkg import leaf` MUST trigger a violation.
    caller_file.write_text("from app.services._seeded_undeclared import leaf\n")
    assert undeclared_leaf_import_violations(tmp_path, ratchets) == [
        "private API undeclared _seeded_undeclared: external leaf imports 1 > max_external_leaf_imports=0"
    ]

    # Importing both a leaf module and a subpackage increments for each matching submodule.
    caller_file.write_text("from app.services._seeded_undeclared import PUBLIC_API, leaf, subpkg\n")
    assert undeclared_leaf_import_violations(tmp_path, ratchets) == [
        "private API undeclared _seeded_undeclared: external leaf imports 2 > max_external_leaf_imports=0"
    ]


@pytest.mark.parametrize(
    "relative",
    [
        "backend/app/core/seeded_module.py",
        "backend/app/services/public_service.py",
        "backend/app/services/sub/__init__.py",
    ],
)
def test_declaration_outside_a_private_package_fails_closed(tmp_path: Path, relative: str) -> None:
    (tmp_path / "backend/app/services").mkdir(parents=True)
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_SEEDED_DECLARATION)
    with pytest.raises(AssertionError, match="declaration outside a top-level private package"):
        declared_packages(tmp_path)


def test_application_routes_are_endpoint_callers() -> None:
    """`app.main` defines routes (`@app.get`), so it receives the default endpoint role."""
    surfaces = load_surfaces(ROOT)
    source = "from app.services._quarterly_comparison import build_quarterly_comparison\n"
    assert violations(source, "app.main", surfaces)
    assert violations(source, "app.services.seeded_service", surfaces) == []
    assert violations((ROOT / "backend/app/main.py").read_text(), "app.main", surfaces) == []
