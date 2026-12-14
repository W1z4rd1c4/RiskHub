from __future__ import annotations

import ast
from pathlib import Path

import pytest

from ._registry_policy import load_architecture_registry

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
ENDPOINTS = REPO_ROOT / "backend/app/api/v1/endpoints"
BASELINE = Path(__file__).parent / "_auth_idiom_baseline.toml"
# Exact pin of the ADR-011 registry (2026-12-14 review). Retiring a helper trims
# both this pin and the TOML in the same change; any other difference fails, so a
# retired helper cannot quietly return. Growing it needs an ADR-011 supersession.
POLICY_HELPER_CEILING: dict[str, frozenset[str]] = {
    "backend/app/api/v1/endpoints/access.py": frozenset({"_require_access_user_write", "_require_privileged"}),
    "backend/app/api/v1/endpoints/directory.py": frozenset({"_require_directory_admin"}),
}
ROUTE_DECORATORS = {"get", "post", "put", "patch", "delete"}
PERMISSION_DEPENDENCIES = {"require_permission", "require_business_permission"}
CONTEXT_DEPENDENCIES = {
    "get_cro_user",
    "get_current_committee_user",
    "get_current_user",
    "get_current_user_optional",
    "get_privilege_context",
}


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_route_handler(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        if isinstance(decorator.func, ast.Attribute) and decorator.func.attr in ROUTE_DECORATORS:
            return True
    return False


def _dependency_name(default: ast.AST) -> str | None:
    if not isinstance(default, ast.Call) or _call_name(default.func) != "Depends" or not default.args:
        return None
    target = default.args[0]
    if isinstance(target, ast.Call):
        return _call_name(target.func)
    return _call_name(target)


def _dependency_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    defaults = [*node.args.defaults, *(default for default in node.args.kw_defaults if default is not None)]
    return {name for default in defaults if (name := _dependency_name(default)) is not None}


def _body_helper_calls(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    helper_calls: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and (name := _call_name(child.func)) and name.startswith("_require_"):
            helper_calls.add(name)
    return helper_calls


def _forbidden_inline_role_checks(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[int]:
    lines: list[int] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.If):
            continue
        test = ast.unparse(child.test)
        if "current_user.is_admin" in test or "current_user.role ==" in test or "current_user.role.name ==" in test:
            lines.append(child.lineno)
    return lines


def _load_policy_helpers(path: Path = BASELINE) -> dict[str, frozenset[str]]:
    registry = load_architecture_registry(path, decision="ADR-011")
    assert set(registry) == {"schema_version", "kind", "decision", "policy_helpers"}, sorted(registry)
    helpers: dict[str, frozenset[str]] = {}
    for entry in registry["policy_helpers"]:
        assert set(entry) == {"path", "helpers", "contract", "rationale"}, entry
        rel_path, names = entry["path"], entry["helpers"]
        assert rel_path.startswith("backend/app/api/v1/endpoints/") and (REPO_ROOT / rel_path).is_file(), entry
        assert rel_path not in helpers, f"duplicate {rel_path}"
        assert names and all(isinstance(name, str) and name.startswith("_require_") for name in names), entry
        assert len(names) == len(set(names)), entry
        for key in ("contract", "rationale"):
            assert isinstance(entry[key], str) and entry[key].strip(), entry
        assert (REPO_ROOT / entry["contract"]).is_file(), entry
        helpers[rel_path] = frozenset(names)
    return helpers


def _registry_drift(
    helpers: dict[str, frozenset[str]],
    ceiling: dict[str, frozenset[str]] = POLICY_HELPER_CEILING,
) -> dict[str, dict[str, list[str]]]:
    """Helpers added beyond, or retired without trimming, the pinned registry."""
    paths = sorted(set(helpers) | set(ceiling))
    added = {path: sorted(helpers.get(path, frozenset()) - ceiling.get(path, frozenset())) for path in paths}
    retired = {path: sorted(ceiling.get(path, frozenset()) - helpers.get(path, frozenset())) for path in paths}
    drift = {"added": {k: v for k, v in added.items() if v}, "untrimmed": {k: v for k, v in retired.items() if v}}
    return {kind: entries for kind, entries in drift.items() if entries}


def _route_auth_findings(
    source: str,
    rel_path: str,
    policy_helpers: dict[str, frozenset[str]],
) -> tuple[list[str], set[str]]:
    """Return offenders plus the declared helpers this module still uses."""
    tree = ast.parse(source, filename=rel_path)
    allowed_helpers = policy_helpers.get(rel_path, frozenset())
    in_admin = "admin" in Path(rel_path).parts
    offenders: list[str] = []
    used_helpers: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or not _is_route_handler(node):
            continue

        dependencies = _dependency_names(node)
        helper_names = _body_helper_calls(node) | {name for name in dependencies if name.startswith("_require_")}
        accepted = bool(dependencies & (PERMISSION_DEPENDENCIES | CONTEXT_DEPENDENCIES))

        if "require_platform_admin" in dependencies:
            accepted = accepted or in_admin
            if not in_admin:
                offenders.append(f"{rel_path}:{node.lineno} require_platform_admin outside admin endpoints")

        undeclared = helper_names - allowed_helpers
        if undeclared:
            offenders.append(
                f"{rel_path}:{node.lineno} uses helper auth {sorted(undeclared)} outside {BASELINE.name}"
            )
        used_helpers |= helper_names & allowed_helpers
        accepted = accepted or bool(helper_names & allowed_helpers)

        if not accepted and (helper_names or dependencies & (PERMISSION_DEPENDENCIES | CONTEXT_DEPENDENCIES)):
            offenders.append(f"{rel_path}:{node.lineno} {node.name} has no canonical route auth idiom")

        for lineno in _forbidden_inline_role_checks(node):
            offenders.append(f"{rel_path}:{lineno} inline current_user role/admin check in {node.name}")
    return offenders, used_helpers


def test_policy_helper_registry_matches_pinned_ceiling() -> None:
    assert _load_policy_helpers() == POLICY_HELPER_CEILING
    assert _registry_drift(_load_policy_helpers()) == {}


def test_seeded_registry_growth_is_rejected(tmp_path: Path) -> None:
    grown = BASELINE.read_text(encoding="utf-8") + (
        "\n[[policy_helpers]]\n"
        'path = "backend/app/api/v1/endpoints/orphaned_items.py"\n'
        'helpers = ["_require_extra"]\n'
        'contract = "docs/security/authorization-capability-contract.json"\n'
        'rationale = "Seeded growth."\n'
    )
    path = tmp_path / BASELINE.name
    path.write_text(grown.replace('"_require_directory_admin"]', '"_require_directory_admin", "_require_more"]'))
    assert _registry_drift(_load_policy_helpers(path)) == {
        "added": {
            "backend/app/api/v1/endpoints/directory.py": ["_require_more"],
            "backend/app/api/v1/endpoints/orphaned_items.py": ["_require_extra"],
        }
    }


def test_seeded_retired_helper_cannot_be_re_added() -> None:
    """After a retirement trims the pin, restoring the helper in the TOML alone fails."""
    access = "backend/app/api/v1/endpoints/access.py"
    trimmed_pin = {**POLICY_HELPER_CEILING, access: frozenset({"_require_access_user_write"})}
    assert _registry_drift(POLICY_HELPER_CEILING, trimmed_pin) == {"added": {access: ["_require_privileged"]}}


def test_seeded_untrimmed_retirement_is_rejected() -> None:
    """A shrink must trim the pin too, so the pin never keeps room for a retired helper."""
    access = "backend/app/api/v1/endpoints/access.py"
    shrunk = {**POLICY_HELPER_CEILING, access: frozenset({"_require_access_user_write"})}
    assert _registry_drift(shrunk) == {"untrimmed": {access: ["_require_privileged"]}}


def test_route_auth_idioms_use_canonical_dependencies_or_allowlisted_helpers() -> None:
    policy_helpers = _load_policy_helpers()
    offenders: list[str] = []
    used: dict[str, set[str]] = {}

    for path in sorted(ENDPOINTS.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel_path = path.relative_to(REPO_ROOT).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            ast.parse(source)
        except SyntaxError:
            offenders.append(f"{rel_path}: unparseable endpoint module")
            continue
        found, used_helpers = _route_auth_findings(source, rel_path, policy_helpers)
        offenders.extend(found)
        used[rel_path] = used_helpers

    stale = {
        rel_path: sorted(names - used.get(rel_path, set()))
        for rel_path, names in policy_helpers.items()
        if names - used.get(rel_path, set())
    }
    assert offenders == [], "\n".join(offenders)
    assert stale == {}, f"{BASELINE.name} lists retired helpers; delete them: {stale}"


_ROUTE = """from fastapi import APIRouter, Depends
router = APIRouter()
{helper}
@router.get("/items")
async def list_items(current_user=Depends({dependency})):
{body}    return []
"""
_HELPER = "def _require_custom(user):\n    pass\n"


@pytest.mark.parametrize(
    ("rel_path", "dependency", "body", "allowed"),
    [
        # Unlisted module may not add a body-level helper, even beside a context dependency.
        ("backend/app/api/v1/endpoints/new.py", "get_current_user", "    _require_custom(current_user)\n", None),
        # A listed module may not add a different helper.
        (
            "backend/app/api/v1/endpoints/access.py",
            "get_current_user",
            "    _require_custom(current_user)\n",
            {"backend/app/api/v1/endpoints/access.py": frozenset({"_require_privileged"})},
        ),
        # Basename collisions do not inherit another module's entry.
        (
            "backend/app/api/v1/endpoints/kris/access.py",
            "get_current_user",
            "    _require_privileged(current_user)\n",
            {"backend/app/api/v1/endpoints/access.py": frozenset({"_require_privileged"})},
        ),
        # A local `_require_*` dependency counts as helper auth too.
        ("backend/app/api/v1/endpoints/new.py", "_require_custom", "", None),
        # Platform-admin gate outside admin endpoints.
        ("backend/app/api/v1/endpoints/new.py", "require_platform_admin", "", None),
    ],
)
def test_seeded_helper_auth_violations_are_rejected(rel_path, dependency, body, allowed) -> None:
    source = _ROUTE.format(helper=_HELPER, dependency=dependency, body=body)
    offenders, _ = _route_auth_findings(source, rel_path, allowed or {})
    assert offenders


def test_seeded_inline_role_check_is_rejected() -> None:
    body = "    if current_user.is_admin:\n        raise RuntimeError\n"
    source = _ROUTE.format(helper="", dependency="get_current_user", body=body)
    offenders, _ = _route_auth_findings(source, "backend/app/api/v1/endpoints/new.py", {})
    assert offenders


@pytest.mark.parametrize("dependency", ["require_governance_operator", "require_vendor_report_access"])
def test_shared_policy_dependencies_pass_the_ratchet(dependency: str) -> None:
    """Shared non-`_require_*` dependencies need no registry entry.

    Their route wiring is pinned by test_endpoint_auth_dependency_factories_red.py.
    """
    source = _ROUTE.format(helper="", dependency=dependency, body="")
    assert _route_auth_findings(source, "backend/app/api/v1/endpoints/new.py", {}) == ([], set())


def test_declared_helper_is_tracked_as_used() -> None:
    rel_path = "backend/app/api/v1/endpoints/access.py"
    source = _ROUTE.format(helper=_HELPER, dependency="get_current_user", body="    _require_custom(current_user)\n")
    offenders, used = _route_auth_findings(source, rel_path, {rel_path: frozenset({"_require_custom"})})
    assert offenders == [] and used == {"_require_custom"}


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        ('kind = "architecture"', 'kind = "temporary_exceptions"', "expected kind=architecture"),
        ('decision = "ADR-011"', 'decision = "ADR-011"\nexpires_at = "2099-01-01"', "expiry belongs"),
        ('path = "backend/app/api/v1/endpoints/directory.py"', 'path = "directory.py"', "policy_helpers|path"),
        ('helpers = ["_require_directory_admin"]', 'helpers = ["require_directory_admin"]', "helpers"),
    ],
)
def test_policy_helper_registry_fails_closed(tmp_path: Path, old: str, new: str, diagnostic: str) -> None:
    path = tmp_path / BASELINE.name
    original = BASELINE.read_text(encoding="utf-8")
    assert old in original
    path.write_text(original.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(AssertionError, match=diagnostic):
        _load_policy_helpers(path)
