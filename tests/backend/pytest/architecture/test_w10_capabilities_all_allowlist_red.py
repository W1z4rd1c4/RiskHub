from __future__ import annotations

import ast
from pathlib import Path

import pytest

from ._registry_policy import load_architecture_registry

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_APP = REPO_ROOT / "backend/app"
CAPABILITIES_PACKAGE = BACKEND_APP / "services/_authorization_capabilities"
CAPABILITIES_INIT = CAPABILITIES_PACKAGE / "__init__.py"
CAPABILITIES_FACADE = BACKEND_APP / "services/authorization_capabilities.py"
ALLOWLIST_PATH = REPO_ROOT / "tests/backend/pytest/architecture/_capabilities_all_allowlist.toml"
ADR_001 = REPO_ROOT / "docs/adr/ADR-001-capabilities-module-unification.md"
CAPABILITY_MODULES = frozenset(
    {"app.services._authorization_capabilities", "app.services.authorization_capabilities"}
)


def _module_all_names(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets):
            continue
        if not isinstance(node.value, ast.List):
            continue
        names: list[str] = []
        for element in node.value.elts:
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                names.append(element.value)
        return names
    raise AssertionError("__all__ assignment not found")


def _load_declaration() -> tuple[list[str], list[str]]:
    registry = load_architecture_registry(ALLOWLIST_PATH, decision="ADR-001")
    assert set(registry) == {
        "schema_version",
        "kind",
        "decision",
        "adr_interface_names",
        "public_names",
    }, sorted(registry)
    names = registry["public_names"]
    assert isinstance(names, list) and all(isinstance(name, str) and name.isidentifier() for name in names)
    assert len(names) == len(set(names)), "duplicate capability export"
    interface = registry["adr_interface_names"]
    assert isinstance(interface, list) and set(interface) <= set(names), "ADR interface must be exported"
    adr_text = ADR_001.read_text(encoding="utf-8")
    for name in interface:
        assert f"`{name}" in adr_text, f"{name} is not named by ADR-001"
    return names, interface


def _declared_public_names() -> list[str]:
    return _load_declaration()[0]


def _consumed_capability_names(source: str) -> set[str]:
    """Names a production caller takes from the private package or its public facade."""
    if "authorization_capabilities" not in source:
        return set()
    tree = ast.parse(source)
    consumed: set[str] = set()
    module_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in CAPABILITY_MODULES:
            consumed.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            module_aliases.update(
                alias.asname for alias in node.names if alias.name in CAPABILITY_MODULES and alias.asname
            )
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            owner = ast.unparse(node.value)
            if owner in module_aliases or owner in CAPABILITY_MODULES:
                consumed.add(node.attr)
    return consumed


def _unconsumed(declared: list[str], sources: dict[str, str]) -> list[str]:
    consumed: set[str] = set()
    for source in sources.values():
        consumed |= _consumed_capability_names(source)
    return [name for name in declared if name not in consumed]


def _production_callers() -> dict[str, str]:
    return {
        str(path.relative_to(REPO_ROOT)): path.read_text(encoding="utf-8")
        for path in sorted(BACKEND_APP.rglob("*.py"))
        if "__pycache__" not in path.parts
        and not path.is_relative_to(CAPABILITIES_PACKAGE)
        and path != CAPABILITIES_FACADE
    }


def test_capabilities_public_exports_match_allowlist() -> None:
    assert _module_all_names(CAPABILITIES_INIT) == _declared_public_names()


def test_capabilities_public_exports_allowlist_has_minimal_schema() -> None:
    _declared_public_names()


def test_every_declared_capability_export_has_a_production_caller() -> None:
    names, interface = _load_declaration()
    assert _unconsumed([name for name in names if name not in interface], _production_callers()) == []


def test_unconsumed_capability_export_is_reported() -> None:
    sources = {
        "other_caller.py": "from app.services._authorization_capabilities import unused_export\n",
        "caller.py": (
            "from app.services.authorization_capabilities import risk_capabilities\n"
            "import app.services._authorization_capabilities as capabilities\n"
            "capabilities.control_capabilities\n"
        ),
    }
    declared = ["risk_capabilities", "control_capabilities", "dead_export"]
    assert _unconsumed(declared, sources) == ["dead_export"]


def test_facade_and_private_package_are_not_counted_as_callers() -> None:
    """A facade re-export alone must not keep an unused name alive."""
    callers = _production_callers()
    facade = str(CAPABILITIES_FACADE.relative_to(REPO_ROOT))
    package = str(CAPABILITIES_PACKAGE.relative_to(REPO_ROOT)) + "/"
    assert facade not in callers
    assert not [path for path in callers if path.startswith(package)]
    assert "backend/app/api/v1/endpoints/auth/me.py" in callers
    assert "risk_capabilities" in _consumed_capability_names(CAPABILITIES_FACADE.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "replacement",
    [
        'kind = "temporary_exceptions"',
        'kind = "architecture"\nexpires_at = "2099-01-01"',
    ],
)
def test_capability_export_registry_cannot_change_policy(tmp_path: Path, monkeypatch, replacement: str) -> None:
    import sys

    path = tmp_path / "_capabilities_all_allowlist.toml"
    path.write_text(ALLOWLIST_PATH.read_text(encoding="utf-8").replace('kind = "architecture"', replacement))
    monkeypatch.setattr(sys.modules[__name__], "ALLOWLIST_PATH", path)
    with pytest.raises(AssertionError):
        _declared_public_names()
