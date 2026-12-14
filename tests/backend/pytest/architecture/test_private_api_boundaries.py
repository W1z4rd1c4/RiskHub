from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tests.backend.pytest.architecture._private_api_boundary import declared_packages

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]

# Pinned ceiling on `_private_api_pending_declarations.toml` (no calendar expiry). It
# started at 18 of the 25 required packages on 2026-12-14; the family A tranche declared
# the last pending packages and set it to 0. The empty pending file and this pin stay, so
# a re-added entry fails. Seeded registry tests use synthetic registries, never the
# real file's entries.
PENDING_DECLARATION_CEILING = 0


def _existing_locks():
    path = ROOT / "tests/backend/pytest/test_architecture_deepening_read_models.py"
    spec = importlib.util.spec_from_file_location("pilot_existing_deepening", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("test_name", "caller", "violation"),
    [
        (
            "test_risk_questionnaire_routes_use_lifecycle_interface",
            "app.api.v1.endpoints.risk_questionnaires.questionnaire",
            "from app.services.risk_questionnaire_service import "
            "open_questionnaire_for_user as bypass\nbypass(None)\n",
        ),
        (
            "test_risk_questionnaire_routes_use_lifecycle_interface",
            "app.api.v1.endpoints.risk_questionnaires.questionnaire",
            "import app.services.risk_questionnaire_service as escaped\n"
            "operation = escaped.open_questionnaire_for_user\noperation(None)\n",
        ),
        (
            "test_control_execution_and_link_routes_use_governance_interface",
            "app.api.v1.endpoints.executions",
            "from app.services._control_execution import "
            "linked_risk_names_for_visible_ids as bypass\nbypass(None)\n",
        ),
    ],
)
def test_existing_endpoint_locks_reject_aliased_low_level_access(
    monkeypatch: pytest.MonkeyPatch, test_name: str, caller: str, violation: str
) -> None:
    locks = _existing_locks()
    original_getsource = locks.inspect.getsource

    def mutated_source(value):
        source = original_getsource(value)
        if getattr(value, "__name__", None) == caller:
            return source + "\n" + violation
        return source

    monkeypatch.setattr(locks.inspect, "getsource", mutated_source)
    with pytest.raises(AssertionError, match="private API"):
        getattr(locks, test_name)()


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
    from tests.backend.pytest.architecture._private_api_boundary import endpoint_dependency_violations

    assert endpoint_dependency_violations(source, "app.services.example")


def test_service_inversion_allows_caller_metadata_strings() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import endpoint_dependency_violations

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
    ],
)
def test_new_endpoint_cannot_escape_restrictive_default(source: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    assert violations(source, "app.api.endpoints.renamed", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "source",
    [
        "from app.services._risk_questionnaires import read_questionnaire_detail as operation\noperation(None)",
        "import app.services._risk_questionnaires as api\napi.read_questionnaire_detail(None)",
    ],
)
def test_new_endpoint_may_use_declared_lifecycle_surface(source: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    assert violations(source, "app.api.endpoints.renamed", load_surfaces(ROOT)) == []


def test_exports_resolve_without_implementation_location_pins() -> None:
    from importlib import import_module

    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces

    for surface in load_surfaces(ROOT):
        package = import_module(surface.package)
        assert package.__all__ == list(surface.exports)
        for name in surface.exports:
            assert getattr(package, name) is not None
        for facade_name in surface.facades:
            facade = import_module(facade_name)
            assert facade.__all__ == package.__all__
            for name in surface.exports:
                assert getattr(facade, name) is getattr(package, name)


def test_function_resolves_later_module_boundary_import() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    source = "def call():\n q.open_questionnaire_for_user()\nimport app.services._risk_questionnaires as q\ncall()"
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


@pytest.mark.parametrize(
    "argument", ["'app.services._risk_questionnaires'", "package='app.services._risk_questionnaires'"]
)
def test_relative_dynamic_import_uses_supplied_package(argument: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    source = "from importlib import import_module\nmodule = import_module('.workflow', " + argument + ")"
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


def test_internal_module_move_preserves_real_http_journey(tmp_path: Path) -> None:
    """Move implementation only; execute the existing authorized/denied HTTP callers unchanged."""
    import os
    import shutil
    import subprocess
    import sys

    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces

    sandbox = tmp_path / "repo"
    shutil.copytree(ROOT / "backend/app", sandbox / "backend/app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        ROOT / "tests", sandbox / "tests", ignore=shutil.ignore_patterns("__pycache__", "results", "node_modules")
    )
    shutil.copy2(ROOT / "backend/pytest.ini", sandbox / "backend/pytest.ini")
    owner = sandbox / "backend/app/services/_risk_questionnaires"
    original = owner / "lifecycle.py"
    moved = owner / "relocated_operations.py"
    original_bytes = original.read_bytes()
    original.rename(moved)
    wiring = owner / "__init__.py"
    source = wiring.read_text()
    assert "from .lifecycle import " in source
    wiring.write_text(source.replace("from .lifecycle import ", "from .relocated_operations import "))
    assert moved.read_bytes() == original_bytes
    assert not original.exists()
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
    from tests.backend.pytest.architecture._private_api_boundary import load_exceptions, load_surfaces, violations

    surfaces = load_surfaces(ROOT)
    exceptions = load_exceptions(Path(__file__).with_name("_private_api_exceptions.toml"))
    errors = []
    for folder in (ROOT / "backend/app", ROOT / "backend/scripts", ROOT / "scripts"):
        for path in sorted(folder.rglob("*.py")):
            base = ROOT / "backend" if path.is_relative_to(ROOT / "backend") else ROOT
            parts = path.relative_to(base).with_suffix("").parts
            caller = ".".join(parts[:-1] if path.name == "__init__.py" else parts)
            errors.extend(
                violations(
                    path.read_text(), caller, surfaces, is_package=path.name == "__init__.py", exceptions=exceptions
                )
            )
    assert errors == [], "\n".join(errors)


_SEEDED_EXCEPTION = """[[exceptions]]
caller = "app.services._authorization_capabilities.risks"
target = "app.services._risk_questionnaires.policy.can_send_questionnaire"
expires = 2026-12-05
reason = "Seeded reviewed leaf dependency."
"""


def test_exception_expiry_and_endpoint_scope_are_enforced(tmp_path: Path) -> None:
    from datetime import date

    from tests.backend.pytest.architecture._private_api_boundary import load_exceptions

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
    from tests.backend.pytest.architecture._private_api_boundary import load_exceptions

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
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    surfaces = load_surfaces(ROOT)
    assert violations(leaf, caller, surfaces)
    assert violations(declared, caller, surfaces) == []


@pytest.mark.parametrize("caller", ["app.core.example", "app.jobs.worker", "scripts.local_cli"])
def test_non_service_production_callers_cannot_import_implementation(caller: str) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    source = "from app.services._risk_questionnaires.lifecycle import read_questionnaire_detail"
    assert violations(source, caller, load_surfaces(ROOT))


def test_internal_dynamic_import_cannot_hide_cross_package_target() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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
        ('"open_questionnaire_detail": ("service",),', "duplicate declaration key"),
        ('"nonexistent": ("endpoint",),', "support service callers"),
        ('"nonexistent": ("service", "service"),', "duplicate caller class"),
        ('"nonexistent": ("service", "unassigned"),', "unassigned caller class"),
    ],
)
def test_invalid_declaration_mutations_fail_closed(tmp_path: Path, mutation: str, diagnostic: str) -> None:
    import shutil

    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces

    for package in declared_packages(ROOT):
        relative = Path("backend", *package.split("."), "__init__.py")
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
    target = tmp_path / "backend/app/services/_risk_questionnaires/__init__.py"
    target.write_text(target.read_text().replace("CALLER_EXPORTS = {", "CALLER_EXPORTS = {\n" + mutation))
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
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'def call(_EXPORTS):\n module_name, attr = _EXPORTS["op"]\n import_module(module_name)\n'
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


def test_immutable_internal_lazy_export_map_remains_supported() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    source = (
        'from importlib import import_module\n_EXPORTS = {"op": ("math", "sqrt")}\n'
        'module_name, attr = _EXPORTS["op"]\n' + mutation + "\nimport_module(module_name)\n"
    )
    assert violations(source, "app.api.endpoints.new", load_surfaces(ROOT))


def test_unexecuted_branch_cannot_replace_unknown_target_with_trusted_inference() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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


def test_private_api_declaration_registries_match_discovery() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import (
        declaration_registry_drift,
        declared_packages,
        load_pending_declarations,
        load_required_packages,
    )

    drift = declaration_registry_drift(
        declared_packages(ROOT),
        load_required_packages(),
        load_pending_declarations(),
        ceiling=PENDING_DECLARATION_CEILING,
    )
    assert drift == {}


def _declared_leaf_probe(surface) -> tuple[str, str]:
    """A declared name and the implementation module that defines it, read from the loaded package."""
    from importlib import import_module

    package = import_module(surface.package)
    for name in sorted(surface.exports):
        value = getattr(package, name)
        module = getattr(value, "__module__", None)
        if getattr(value, "__name__", None) != name or not isinstance(module, str):
            continue
        if not module.startswith(surface.package + "."):
            continue
        if module[len(surface.package) + 1 :].split(".")[0] in surface.exports:
            continue  # A leaf named like a declared value would make the probe ambiguous.
        if getattr(import_module(module), name, None) is value:
            return name, module
    raise AssertionError(f"{surface.package} declares no name defined in an implementation module")


@pytest.mark.parametrize("package", declared_packages(ROOT))
def test_every_declared_package_rejects_seeded_bypasses(package: str) -> None:
    """Runs for each discovered declaration, so a new tranche is covered by declaring alone."""
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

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
    from tests.backend.pytest.architecture._private_api_boundary import (
        declaration_registry_drift,
        declared_packages,
        load_pending_declarations,
        load_required_packages,
        load_surfaces,
        violations,
    )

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
    assert (
        declaration_registry_drift(
            ("app.services._required", *declared_packages(tmp_path)),
            load_required_packages(required),
            load_pending_declarations(pending),
            ceiling=0,
        )
        == {}
    )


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
    ],
    ids=["conditional", "function", "annotated", "augmented", "chained", "imported", "nested-package"],
)
def test_seeded_declaration_outside_one_top_level_literal_fails_closed(
    tmp_path: Path, relative: str, initializer: str
) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import declared_packages

    _seed_package(tmp_path, relative, initializer)
    with pytest.raises(AssertionError, match="private API .*declaration"):
        declared_packages(tmp_path)


def test_seeded_declaration_in_leaf_module_fails_closed(tmp_path: Path) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import declared_packages

    package = _seed_package(tmp_path, "_seeded", '"""Seeded."""\n')
    (package / "leaf.py").write_text(_SEEDED_DECLARATION)
    with pytest.raises(AssertionError, match="private API .*declaration"):
        declared_packages(tmp_path)


def _copy_declared_initializers(target: Path) -> None:
    import shutil

    from tests.backend.pytest.architecture._private_api_boundary import declared_packages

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
    from tests.backend.pytest.architecture._private_api_boundary import (
        declaration_registry_drift,
        declared_packages,
        load_pending_declarations,
        load_required_packages,
    )

    _copy_declared_initializers(tmp_path)
    required = tmp_path / "required.toml"
    required.write_text(_required_registry(*(package.rpartition(".")[2] for package in declared_packages(ROOT))))
    pending = tmp_path / "pending.toml"
    pending.write_text(_pending_registry())
    assert declaration_registry_drift(
        declared_packages(tmp_path), load_required_packages(required), load_pending_declarations(pending), ceiling=0
    ) == {}
    _seed_package(tmp_path, "_quarterly_comparison", '"""Declaration removed."""\n')
    drift = declaration_registry_drift(
        declared_packages(tmp_path), load_required_packages(required), load_pending_declarations(pending), ceiling=0
    )
    assert drift == {"undeclared_not_pending": ["_quarterly_comparison"]}


def test_seeded_stale_pending_entry_fails(tmp_path: Path) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import (
        declaration_registry_drift,
        declared_packages,
        load_pending_declarations,
        load_required_packages,
        load_surfaces,
    )

    (tmp_path / "backend/app/services").mkdir(parents=True)
    pending = tmp_path / "pending.toml"
    pending.write_text(_pending_registry("_seeded_pending"))
    required = tmp_path / "required.toml"
    required.write_text(_required_registry("_seeded_pending"))
    assert declaration_registry_drift(
        declared_packages(tmp_path), load_required_packages(required), load_pending_declarations(pending), ceiling=1
    ) == {}
    _seed_package(tmp_path, "_seeded_pending", '"""Newly declared."""\n' + _SEEDED_DECLARATION)
    assert "app.services._seeded_pending" in {surface.package for surface in load_surfaces(tmp_path)}
    drift = declaration_registry_drift(
        declared_packages(tmp_path), load_required_packages(required), load_pending_declarations(pending), ceiling=1
    )
    assert drift == {"stale_pending": ["_seeded_pending"]}


def test_seeded_pending_growth_beyond_ceiling_fails(tmp_path: Path) -> None:
    from tests.backend.pytest.architecture._private_api_boundary import (
        declaration_registry_drift,
        load_pending_declarations,
    )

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
    from tests.backend.pytest.architecture._private_api_boundary import (
        declaration_registry_drift,
        load_pending_declarations,
    )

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
    from tests.backend.pytest.architecture._private_api_boundary import load_pending_declarations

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
    from tests.backend.pytest.architecture._private_api_boundary import REQUIRED_PACKAGES, load_required_packages

    original = REQUIRED_PACKAGES.read_text()
    assert old in original
    path = tmp_path / REQUIRED_PACKAGES.name
    path.write_text(original.replace(old, new, 1))
    with pytest.raises(AssertionError, match=diagnostic):
        load_required_packages(path)
