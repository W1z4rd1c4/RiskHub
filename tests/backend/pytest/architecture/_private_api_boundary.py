"""Private API boundaries (#254): what callers may use, and what modules may reach.

- Declarations: `declared_packages` discovers each `app/services/_*` package that
  declares `CALLER_EXPORTS`/`CALLER_ROLES`/`CALLER_FACADES`; `load_surfaces` reads them.
  Registries: required packages, pending declarations, undeclared packages, pinned
  endpoint holdings and caller exceptions (policy in the pilot doc, "Registries and
  pinned lists").
- Caller check: `violations` (one module) and `caller_violations` (every production
  module) reject names a caller's role may not import, by any supported form.
- Bound objects: `bound_object_violations` compares a loaded caller's globals with
  the declared objects by identity, whatever import path they took.
- Dependency rules: `import_targets` is the one resolver for "does this module reach
  that module" (imports, dynamic imports, re-exports, lazy `_BINDINGS` roots, checked
  by `lazy_root_violations`); `forbidden_import_targets` and the #33 service-to-HTTP
  rule are built on it.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib.util import resolve_name
from pathlib import Path

from tests.backend.pytest._app_targets import app_module

from ._registry_policy import load_architecture_registry

_REPO_ROOT = Path(__file__).resolve().parents[4]
_REPO_ROOT_RESOLVED = _REPO_ROOT.resolve()
_DECLARATIONS = frozenset({"CALLER_EXPORTS", "CALLER_ROLES", "CALLER_FACADES"})
REQUIRED_PACKAGES = Path(__file__).with_name("_private_api_required_packages.toml")
PENDING_DECLARATIONS = Path(__file__).with_name("_private_api_pending_declarations.toml")


# Modules outside `app.api` that define HTTP routes (`@app.get` in the application
# factory); they are endpoint callers, not services.
HTTP_ADAPTERS_OUTSIDE_API = frozenset({"app.main"})


@dataclass(frozen=True)
class Surface:
    package: str
    exports: dict[str, tuple[str, ...]]
    roles: dict[str, str]
    facades: tuple[str, ...]

    def internal(self, caller: str) -> bool:
        return caller == self.package or caller.startswith(self.package + ".") or caller in self.facades

    def role(self, caller: str) -> str:
        if caller.startswith("app.api.") or caller in HTTP_ADAPTERS_OUTSIDE_API:
            return self.roles.get(caller, "endpoint")
        return "service"


def _declaration_bindings(tree: ast.Module) -> list[ast.AST]:
    """Every node that binds, mutates or reflects a declaration name anywhere in a module.

    Besides plain bindings this includes except/match captures, any use of a
    declaration other than `list(NAME)` (for `__all__`), a string naming a
    declaration (`setattr(module, "CALLER_EXPORTS", ...)`, `globals()[...]`), a
    wildcard import and a rebound `list`: each could change the declared value
    after its literal assignment.
    """
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    list_rebound = False
    found: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in _DECLARATIONS:
                continue
            owner = parents.get(node)
            projected = (
                isinstance(owner, ast.Call)
                and isinstance(owner.func, ast.Name)
                and owner.func.id == "list"
                and owner.args == [node]
                and not owner.keywords
            )
            if not projected:
                found.append(node)
            continue
        if (isinstance(node, ast.Constant) and node.value in _DECLARATIONS) or (
            isinstance(node, ast.Attribute) and node.attr in _DECLARATIONS
        ):
            found.append(node)
            continue
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            found.append(node)
            continue
        if isinstance(node, ast.Name):
            names = {node.id}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = {node.name}
        elif isinstance(node, ast.alias):
            names = {node.asname or node.name.split(".")[0]}
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names = set(node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            names = {node.name}
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names = {node.rest}
        elif isinstance(node, ast.arg):
            names = {node.arg}
        else:
            continue
        list_rebound = list_rebound or "list" in names
        if names & _DECLARATIONS:
            found.append(node)
    if list_rebound and found:
        found.append(tree)
    return found


def _compute_declared_packages(root: Path) -> tuple[str, ...]:
    services = root / "backend" / "app" / "services"
    assert services.is_dir(), f"private API services root missing: {services}"
    found = []
    for path in sorted(services.parent.rglob("*.py", recurse_symlinks=True)):
        if "__pycache__" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        if not any(name in source for name in _DECLARATIONS):
            continue
        tree = ast.parse(source, filename=str(path))
        bindings = _declaration_bindings(tree)
        if not bindings:
            continue
        relative = path.relative_to(root)
        assert path.name == "__init__.py" and path.parent.parent == services and path.parent.name.startswith("_"), (
            f"private API {relative}: declaration outside a top-level private package initializer"
        )
        literal_targets = {
            id(statement.targets[0])
            for statement in tree.body
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
        }
        assert all(id(node) in literal_targets for node in bindings), (
            f"private API {relative}: conditional, nested, annotated, augmented, imported, mutated or reflected"
            " declaration"
        )
        found.append("app.services." + path.parent.name)
    return tuple(found)


@lru_cache(maxsize=1)
def _cached_repo_declared_packages() -> tuple[str, ...]:
    return _compute_declared_packages(_REPO_ROOT)


def declared_packages(root: Path) -> tuple[str, ...]:
    """Every top-level private service package whose initializer declares its caller names.

    Discovery replaces a hand-maintained package list. Every module under
    `backend/app` is read, and discovery fails closed: a declaration anywhere else
    than a top-level `app/services/_*` package initializer, or one that is not a
    plain top-level literal assignment, is an error.
    """
    if root.resolve() == _REPO_ROOT_RESOLVED:
        return _cached_repo_declared_packages()
    return _compute_declared_packages(root)


def _package_names(values: object, label: str) -> tuple[str, ...]:
    assert isinstance(values, list), f"private API {label} packages must be a list"
    for value in values:
        assert isinstance(value, str) and value.startswith("_") and value.isidentifier(), (
            f"private API invalid {label} package {value!r}"
        )
    assert len(values) == len(set(values)), f"private API duplicate {label} package"
    return tuple(values)


def load_required_packages(path: Path = REQUIRED_PACKAGES) -> tuple[str, ...]:
    """The durable ARC-05 list of packages that must declare their caller names."""
    registry = load_architecture_registry(path, decision="ARC-05")
    assert set(registry) == {"schema_version", "kind", "decision", "packages"}, sorted(registry)
    packages = _package_names(registry["packages"], "required")
    assert packages, "private API required packages must be nonempty"
    return packages


def load_pending_declarations(path: Path = PENDING_DECLARATIONS) -> tuple[str, ...]:
    """The shrink-only list of required packages that have not declared yet (no expiry)."""
    registry = load_architecture_registry(path, decision="ARC-05")
    assert set(registry) == {"schema_version", "kind", "decision", "pending"}, sorted(registry)
    entries = registry["pending"]
    assert isinstance(entries, list), "private API pending entries must be a list"
    packages = []
    for entry in entries:
        assert isinstance(entry, dict) and set(entry) == {"package", "reason", "issue"}, (
            f"private API pending fields: {entry!r}"
        )
        assert isinstance(entry["reason"], str) and entry["reason"].strip(), f"private API pending reason: {entry!r}"
        assert entry["issue"] == "#254", f"private API pending issue reference: {entry!r}"
        packages.append(entry["package"])
    return _package_names(packages, "pending")


UNDECLARED_PACKAGES = Path(__file__).with_name("_private_api_undeclared_packages.toml")


def load_undeclared_packages(path: Path = UNDECLARED_PACKAGES) -> tuple[str, ...]:
    """The exact, shrink-only list of private packages outside the #253 classification (no expiry)."""
    registry = load_architecture_registry(path, decision="ARC-05")
    assert set(registry) == {"schema_version", "kind", "decision", "undeclared"}, sorted(registry)
    entries = registry["undeclared"]
    assert isinstance(entries, list), "private API undeclared entries must be a list"
    packages = []
    for entry in entries:
        assert isinstance(entry, dict) and set(entry) == {"package", "reason", "issue"}, (
            f"private API undeclared fields: {entry!r}"
        )
        assert isinstance(entry["reason"], str) and entry["reason"].strip(), f"private API undeclared reason: {entry!r}"
        assert entry["issue"] == "#254", f"private API undeclared issue reference: {entry!r}"
        packages.append(entry["package"])
    return _package_names(packages, "undeclared")


def private_package_drift(
    root: Path, required: tuple[str, ...], undeclared: tuple[str, ...], *, ceiling: int
) -> dict[str, list[str]]:
    """Every `app/services/_*` package is required (and so declares) or listed as undeclared, exactly."""
    services = root / "backend" / "app" / "services"
    packages = {path.parent.name for path in services.glob("_*/__init__.py")}
    declared = {package.removeprefix("app.services.") for package in declared_packages(root)}
    drift = {
        "unlisted": sorted(packages - set(required) - set(undeclared)),
        "listed_but_missing": sorted(set(undeclared) - packages),
        "listed_but_declared": sorted(set(undeclared) & declared),
        "listed_twice": sorted(set(undeclared) & set(required)),
        "over_ceiling": [f"{len(undeclared)} > {ceiling}"] if len(undeclared) > ceiling else [],
    }
    return {kind: entries for kind, entries in drift.items() if entries}


def declaration_registry_drift(
    declared: tuple[str, ...],
    required: tuple[str, ...],
    pending: tuple[str, ...],
    *,
    ceiling: int,
    floor: int = 0,
) -> dict[str, list[str]]:
    """Differences between discovery and the registries; pending must be required minus declared.

    `floor` pins the size of the required list, so a package cannot leave it
    (together with its declaration) without a visible change to the pin.
    """
    declared_names = {package.removeprefix("app.services.") for package in declared}
    drift = {
        "undeclared_not_pending": sorted(set(required) - declared_names - set(pending)),
        "stale_pending": sorted(set(pending) & declared_names),
        "pending_not_required": sorted(set(pending) - set(required)),
        "over_ceiling": [f"{len(pending)} > {ceiling}"] if len(pending) > ceiling else [],
        "under_floor": [f"{len(required)} < {floor}"] if len(required) < floor else [],
    }
    return {kind: entries for kind, entries in drift.items() if entries}


def _compute_load_surfaces(root: Path) -> tuple[Surface, ...]:
    result = []
    for package in declared_packages(root):
        path = root / "backend" / Path(*package.split(".")) / "__init__.py"
        tree = ast.parse(path.read_text(), filename=str(path))
        declarations = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if not isinstance(target, ast.Name) or target.id not in _DECLARATIONS:
                    continue
                assert target.id not in declarations, f"private API duplicate {target.id}"
                if isinstance(node.value, ast.Dict):
                    keys = [ast.literal_eval(key) for key in node.value.keys]
                    assert len(keys) == len(set(keys)), "private API duplicate declaration key"
                declarations[target.id] = ast.literal_eval(node.value)
        assert set(declarations) == _DECLARATIONS, package
        exports = declarations["CALLER_EXPORTS"]
        roles = declarations["CALLER_ROLES"]
        facades = declarations["CALLER_FACADES"]
        assert isinstance(exports, dict) and exports, "private API exports must be nonempty"
        for name, classes in exports.items():
            assert isinstance(name, str) and name.isidentifier(), "private API invalid name"
            assert isinstance(classes, tuple) and classes, "private API invalid classes"
            assert all(isinstance(value, str) and value for value in classes)
            assert len(classes) == len(set(classes)), "private API duplicate caller class"
            assert "service" in classes, "private API public surface must support service callers"
        assert isinstance(roles, dict) and isinstance(facades, tuple)
        assert all(
            isinstance(facade, str)
            and facade.startswith("app.services.")
            and all(part.isidentifier() for part in facade.split("."))
            for facade in facades
        ), "private API invalid facade"
        assert len(facades) == len(set(facades)), "private API duplicate facade"
        known = {value for classes in exports.values() for value in classes}
        for caller, role in roles.items():
            assert isinstance(caller, str) and caller.startswith("app.api."), "private API invalid caller"
            assert role in known and role != "service", "private API invalid endpoint role"
        assert known <= {"service", "endpoint", *roles.values()}, "private API unassigned caller class"
        result.append(Surface(package, exports, roles, facades))
    return tuple(result)


@lru_cache(maxsize=1)
def _cached_repo_surfaces() -> tuple[Surface, ...]:
    return _compute_load_surfaces(_REPO_ROOT)


def load_surfaces(root: Path) -> tuple[Surface, ...]:
    if root.resolve() == _REPO_ROOT_RESOLVED:
        return _cached_repo_surfaces()
    return _compute_load_surfaces(root)


def _stable_literal_maps(tree: ast.Module, parents: dict[ast.AST, ast.AST]) -> dict[str, dict]:
    """Infer only literal maps whose references stay within supported read-only forms.

    This scans whole function/branch bodies too: initialization before a mutation
    does not prove that a later dynamic import still sees the initial targets.
    """
    candidates = {}
    for statement in tree.body:
        if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Dict):
            continue
        try:
            value = ast.literal_eval(statement.value)
        except (ValueError, TypeError):
            continue
        for target in statement.targets:
            if isinstance(target, ast.Name):
                candidates[target.id] = (target, value)
    if not candidates:
        return {}
    list_is_shadowed = False
    stable_flags = {name: True for name in candidates}
    uses_list_projection: set[str] = set()
    for node in ast.walk(tree):
        if (
            (isinstance(node, ast.Name) and node.id == "list" and isinstance(node.ctx, ast.Store))
            or (isinstance(node, ast.arg) and node.arg == "list")
            or (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "list")
            or (isinstance(node, ast.alias) and (node.asname or node.name.split(".")[0]) == "list")
        ):
            list_is_shadowed = True
        if isinstance(node, ast.arg) and node.arg in candidates:
            stable_flags[node.arg] = False
        if not isinstance(node, ast.Name) or node.id not in candidates:
            continue
        name = node.id
        declaration, _ = candidates[name]
        if node is declaration or not stable_flags[name]:
            continue
        owner = parents.get(node)
        if not isinstance(node.ctx, ast.Load):
            stable_flags[name] = False
        elif isinstance(owner, ast.Subscript) and owner.value is node:
            if not isinstance(owner.ctx, ast.Load):
                stable_flags[name] = False
        elif isinstance(owner, ast.Compare) and node in owner.comparators:
            if not all(isinstance(op, (ast.In, ast.NotIn)) for op in owner.ops):
                stable_flags[name] = False
        elif isinstance(owner, ast.Call) and isinstance(owner.func, ast.Name) and owner.func.id == "list":
            # __all__ = list(_EXPORTS) is the supported metadata projection.
            if len(owner.args) == 1 and not owner.keywords:
                uses_list_projection.add(name)
            else:
                stable_flags[name] = False
        else:
            # Namespace aliasing, methods, argument escape, and unsupported
            # access cannot supply a trusted finite dynamic-import target set.
            stable_flags[name] = False
    return {
        name: value
        for name, (_, value) in candidates.items()
        if stable_flags[name] and not (list_is_shadowed and name in uses_list_projection)
    }


def _single_unconditional_targets(tree: ast.Module, parents: dict[ast.AST, ast.AST]) -> set[ast.Name]:
    """A deliberately narrow finite-value grammar, without branch-state simulation."""
    from collections import Counter

    scopes = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)

    def scope_of(node: ast.AST) -> ast.AST:
        owner = parents.get(node, tree)
        while not isinstance(owner, scopes):
            owner = parents.get(owner, tree)
        return owner

    writes = Counter()
    escaped = set()
    wildcard_scopes = set()
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names = [node.id]
        elif isinstance(node, ast.arg):
            names = [node.arg]
        elif isinstance(node, ast.alias):
            names = [node.asname or node.name.split(".")[0]]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            names = [node.name]
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names = [node.rest]
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            escaped.update(node.names)
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            wildcard_scopes.add(scope_of(node))
        for name in names:
            writes[scope_of(node), name] += 1
    allowed = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Subscript):
            continue
        scope = scope_of(node)
        if parents.get(node) is not scope or not isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for target in node.targets:
            if isinstance(target, ast.Tuple):
                allowed.update(
                    element
                    for element in target.elts
                    if isinstance(element, ast.Name)
                    and writes[scope, element.id] == 1
                    and element.id not in escaped
                    and scope not in wildcard_scopes
                )
    return allowed


# Calls that import a module named by their first (or `name=`) argument.
_DYNAMIC_IMPORTS = frozenset(
    {
        "importlib.import_module",
        "importlib.__import__",
        "builtins.__import__",
        "importlib.util.find_spec",
        "pkgutil.resolve_name",
    }
)


def _keyword(node: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def violations(
    source: str,
    caller: str,
    surfaces: tuple[Surface, ...],
    *,
    is_package: bool = False,
    exceptions: frozenset[tuple[str, str]] = frozenset(),
) -> list[str]:
    """Resolve imports and namespace aliases; reject unsupported external escapes."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"private API {caller}: unparseable source: {exc.msg}"]
    found: list[str] = []
    parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    literal_maps = _stable_literal_maps(tree, parent)
    inferable_targets = _single_unconditional_targets(tree, parent) if literal_maps else set()
    active_prefixes = tuple(
        (prefix, prefix + ".", surface)
        for surface in surfaces
        if not surface.internal(caller)
        for prefix in (surface.package, *surface.facades)
    )

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.string_targets: dict[str, set[str]] = {}
            self.bindings: dict[str, str] = {
                name: "builtins." + name for name in ("__import__", "getattr", "setattr", "delattr", "exec", "eval")
            }

        def controlled(self, name: str | None) -> bool:
            if not name or not name.startswith("app.services."):
                return False
            return any(name == prefix or name.startswith(prefix_dot) for prefix, prefix_dot, _ in active_prefixes)

        def bind(self, local: str, target: str | None) -> None:
            self.string_targets.pop(local, None)
            previous = self.bindings.get(local)
            # Conservative across branches: an unrelated assignment cannot erase a
            # possible boundary namespace. This is not a general Python type analysis.
            if self.controlled(previous):
                if target is not None and target != previous and self.controlled(target):
                    found.append(f"private API {caller}: ambiguous boundary alias {local}")
                return
            if target is None:
                self.bindings.pop(local, None)
            else:
                self.bindings[local] = target

        def full(self, node: ast.AST) -> str | None:
            if isinstance(node, ast.Name):
                return self.bindings.get(node.id)
            if isinstance(node, ast.Attribute):
                prefix = self.full(node.value)
                return None if prefix is None else prefix + "." + node.attr
            return None

        def check(self, name: str, node: ast.AST, *, namespace_ok: bool = False) -> None:
            if not name.startswith("app.services.") or (caller, name) in exceptions:
                return
            for prefix, prefix_dot, surface in active_prefixes:
                if name == prefix:
                    if not namespace_ok:
                        found.append(f"private API {caller}:{node.lineno}: escaped namespace {name}")
                elif name.startswith(prefix_dot):
                    member = name[len(prefix_dot) :]
                    # An exported value may have attributes; implementation submodules are not exports.
                    public_name = member.split(".")[0]
                    if surface.role(caller) not in surface.exports.get(public_name, ()):
                        found.append(f"private API {caller}:{node.lineno}: forbidden {name}")

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                self.check(alias.name, node, namespace_ok=True)
                self.bind(
                    alias.asname or alias.name.split(".")[0], alias.name if alias.asname else alias.name.split(".")[0]
                )

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            module = node.module or ""
            if node.level:
                package = caller if is_package else caller.rpartition(".")[0]
                try:
                    module = resolve_name("." * node.level + module, package)
                except (ImportError, ValueError):
                    found.append(f"private API {caller}:{node.lineno}: invalid relative import")
                    return
            for alias in node.names:
                target = module + "." + alias.name
                self.check(target, node, namespace_ok=True)
                self.bind(alias.asname or alias.name, target)

        def visit_Attribute(self, node: ast.Attribute) -> None:
            name = self.full(node)
            if name is not None:
                container = parent.get(node)
                namespace_ok = (isinstance(container, ast.Attribute) and container.value is node) or (
                    isinstance(container, ast.Assign) and container.value is node
                )
                self.check(name, node, namespace_ok=namespace_ok)
            self.generic_visit(node)

        def visit_Name(self, node: ast.Name) -> None:
            if not isinstance(node.ctx, ast.Load):
                self.string_targets.pop(node.id, None)
                return
            container = parent.get(node)
            if isinstance(container, ast.Attribute) and container.value is node:
                return
            if isinstance(container, ast.Assign) and container.value is node:
                return  # Namespace aliases are propagated by visit_Assign.
            name = self.full(node)
            if name is not None:
                self.check(name, node)

        def visit_Assign(self, node: ast.Assign) -> None:
            name = self.full(node.value)
            self.visit(node.value)
            for target in node.targets:
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Subscript):
                    for element in ast.walk(target):
                        if isinstance(element, ast.Name):
                            self.string_targets.pop(element.id, None)
                    mapping = literal_maps.get(getattr(node.value.value, "id", ""))
                    if isinstance(mapping, dict) and mapping:
                        for index, element in enumerate(target.elts):
                            if (
                                isinstance(element, ast.Name)
                                and element in inferable_targets
                                and all(
                                    isinstance(value, tuple) and len(value) > index and isinstance(value[index], str)
                                    for value in mapping.values()
                                )
                            ):
                                self.string_targets[element.id] = {value[index] for value in mapping.values()}
                    continue  # Inferred tuple bindings have already been handled above.
                if isinstance(target, ast.Name):
                    self.string_targets.pop(target.id, None)
                    self.bind(target.id, name)
                else:
                    self.visit(target)

        def boundary_target(self, imported: str, node: ast.AST) -> None:
            for surface in surfaces:
                if not surface.internal(caller) and any(
                    imported == prefix or imported.startswith(prefix + ".")
                    for prefix in (surface.package, *surface.facades)
                ):
                    found.append(f"private API {caller}:{node.lineno}: dynamic boundary import")

        def visit_Subscript(self, node: ast.Subscript) -> None:
            if isinstance(node.ctx, ast.Load) and self.full(node.value) == "sys.modules":
                key = node.slice
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    self.boundary_target(key.value, node)
                elif not (isinstance(key, ast.Name) and key.id == "__name__"):
                    found.append(f"private API {caller}:{node.lineno}: unresolved dynamic import")
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            function = self.full(node.func)
            if function is None and isinstance(node.func, ast.Call):
                # getattr(importlib, "import_module")(...)
                inner = node.func
                if (
                    self.full(inner.func) == "builtins.getattr"
                    and len(inner.args) >= 2
                    and isinstance(inner.args[1], ast.Constant)
                    and isinstance(inner.args[1].value, str)
                ):
                    namespace = self.full(inner.args[0])
                    function = None if namespace is None else f"{namespace}.{inner.args[1].value}"
            if function in {"builtins.exec", "builtins.eval"}:
                code = node.args[0] if node.args else None
                if not (isinstance(code, ast.Constant) and isinstance(code.value, str)):
                    found.append(f"private API {caller}:{node.lineno}: unresolved dynamic code")
                elif any(
                    prefix in code.value
                    for surface in surfaces
                    if not surface.internal(caller)
                    for prefix in (surface.package, *surface.facades)
                ):
                    found.append(f"private API {caller}:{node.lineno}: dynamic code reaches a boundary")
            if function in _DYNAMIC_IMPORTS:
                target = node.args[0] if node.args else _keyword(node, "name")
                if (
                    function == "pkgutil.resolve_name"
                    and isinstance(target, ast.Constant)
                    and isinstance(target.value, str)
                ):
                    target = ast.Constant(target.value.replace(":", "."))
                targets = (
                    {target.value}
                    if isinstance(target, ast.Constant) and isinstance(target.value, str)
                    else self.string_targets.get(getattr(target, "id", ""), set())
                )
                if targets:
                    for imported in targets:
                        if imported.startswith("."):
                            package_argument = (
                                node.args[1]
                                if len(node.args) > 1
                                else next(
                                    (keyword.value for keyword in node.keywords if keyword.arg == "package"), None
                                )
                            )
                            if isinstance(package_argument, ast.Constant) and isinstance(package_argument.value, str):
                                package = package_argument.value
                            elif isinstance(package_argument, ast.Name) and package_argument.id == "__name__":
                                package = caller
                            else:
                                found.append(f"private API {caller}:{node.lineno}: unresolved dynamic package")
                                continue
                            try:
                                imported = resolve_name(imported, package)
                            except (ImportError, ValueError):
                                found.append(f"private API {caller}:{node.lineno}: invalid dynamic relative import")
                                continue
                        self.boundary_target(imported, node)
                else:
                    found.append(
                        f"private API {caller}:{node.lineno}: unresolved dynamic import"
                        " (pass a string literal, or a name bound once from a literal target map)"
                    )
            if function in {"builtins.getattr", "builtins.setattr", "builtins.delattr"} and node.args:
                namespace = self.full(node.args[0])
                if namespace:
                    self.check(namespace, node)  # External namespace reflection is not a declared call.
            self.generic_visit(node)

        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            for expression in (*node.decorator_list, *node.args.defaults, *node.args.kw_defaults):
                if expression is not None:
                    self.visit(expression)
            if node.returns is not None:
                self.visit(node.returns)
            outer = self.bindings
            outer_targets = self.string_targets
            self.bindings = dict(outer)
            self.string_targets = {}
            for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                if argument.annotation is not None:
                    self.visit(argument.annotation)
                self.bindings.pop(argument.arg, None)
            for argument in (node.args.vararg, node.args.kwarg):
                if argument is not None:
                    self.bindings.pop(argument.arg, None)
            for child in node.body:
                self.visit(child)
            self.bindings = outer
            self.string_targets = outer_targets
            self.string_targets.pop(node.name, None)

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Lambda(self, node: ast.Lambda) -> None:
            for expression in (*node.args.defaults, *node.args.kw_defaults):
                if expression is not None:
                    self.visit(expression)
            outer, outer_targets = self.bindings, self.string_targets
            self.bindings, self.string_targets = dict(outer), {}
            for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                self.bindings.pop(argument.arg, None)
            for argument in (node.args.vararg, node.args.kwarg):
                if argument is not None:
                    self.bindings.pop(argument.arg, None)
            self.visit(node.body)
            self.bindings, self.string_targets = outer, outer_targets

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            for expression in (*node.decorator_list, *node.bases):
                self.visit(expression)
            for keyword in node.keywords:
                self.visit(keyword.value)
            outer, outer_targets = self.bindings, self.string_targets
            self.bindings, self.string_targets = dict(outer), {}
            for statement in node.body:
                self.visit(statement)
            self.bindings, self.string_targets = outer, outer_targets
            self.string_targets.pop(node.name, None)

    visitor = Visitor()

    def global_nodes(statements):
        for statement in statements:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            yield statement
            for field in ("body", "orelse", "finalbody"):
                yield from global_nodes(getattr(statement, field, []))
            for handler in getattr(statement, "handlers", []):
                yield from global_nodes(handler.body)

    globals_in_source = list(global_nodes(tree.body))
    # Python functions resolve module globals when called, not when defined.
    for node in globals_in_source:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            visitor.visit(node)
    for _ in range(len(globals_in_source) + 1):
        before = dict(visitor.bindings)
        for node in globals_in_source:
            if isinstance(node, ast.Assign):
                name = visitor.full(node.value)
                for target in node.targets:
                    if isinstance(target, ast.Name) and name is not None:
                        visitor.bind(target.id, name)
        if before == visitor.bindings:
            break
    visitor.visit(tree)
    return sorted(set(found))


# Production callers the repository-wide boundary scan covers, relative to the repository root.
SCANNED_FOLDERS = ("backend/app", "backend/scripts", "scripts")


def _compute_production_modules(root: Path) -> tuple[tuple[str, Path], ...]:
    modules: list[tuple[str, Path]] = []
    for relative in SCANNED_FOLDERS:
        folder = root / relative
        assert folder.is_dir(), f"private API scan folder missing: {folder}"
        for path in sorted(folder.rglob("*.py", recurse_symlinks=True)):
            if "__pycache__" in path.parts:
                continue
            base = root / "backend" if path.is_relative_to(root / "backend") else root
            parts = path.relative_to(base).with_suffix("").parts
            modules.append((".".join(parts[:-1] if path.name == "__init__.py" else parts), path))
    return tuple(modules)


@lru_cache(maxsize=1)
def _cached_repo_production_modules() -> tuple[tuple[str, Path], ...]:
    return _compute_production_modules(_REPO_ROOT)


def production_modules(root: Path) -> list[tuple[str, Path]]:
    """(dotted module name, path) for every production module under the scanned folders of `root`.

    Sandboxed move proofs pass their copied tree as `root`; it must contain every
    scanned folder, so a missing copy cannot shrink the scan.
    """
    if root.resolve() == _REPO_ROOT_RESOLVED:
        return list(_cached_repo_production_modules())
    return list(_compute_production_modules(root))


_REPO_FILE_VIOLATIONS_CACHE: dict[tuple[str, bool, frozenset[tuple[str, str]], Path], tuple[str, ...]] = {}


def caller_violations(
    root: Path,
    surfaces: tuple[Surface, ...] | None = None,
    *,
    exceptions: frozenset[tuple[str, str]] = frozenset(),
) -> list[str]:
    """The repository-wide caller scan: every production module under `root` against the declarations."""
    surfaces = load_surfaces(root) if surfaces is None else surfaces
    matches_repo_surfaces = surfaces == _cached_repo_surfaces()
    errors: list[str] = []
    for caller, path in production_modules(root):
        is_pkg = path.name == "__init__.py"
        if matches_repo_surfaces:
            resolved = path.resolve()
            if resolved.is_relative_to(_REPO_ROOT_RESOLVED):
                key = (caller, is_pkg, exceptions, resolved)
                cached = _REPO_FILE_VIOLATIONS_CACHE.get(key)
                if cached is None:
                    cached = tuple(
                        violations(path.read_text(), caller, surfaces, is_package=is_pkg, exceptions=exceptions)
                    )
                    _REPO_FILE_VIOLATIONS_CACHE[key] = cached
                errors.extend(cached)
                continue
        errors.extend(violations(path.read_text(), caller, surfaces, is_package=is_pkg, exceptions=exceptions))
    return errors


_OVERLAY_SKIP_NAMES = frozenset({"__pycache__", "results", "node_modules", ".venv"})


def overlay_move_sandbox(
    root: Path,
    sandbox: Path,
    package: str,
    *,
    include_scanned_folders: bool = False,
    include_tests: bool = False,
    copy_files: tuple[str, ...] = (),
) -> None:
    """Build a symlink-overlay sandbox copying only ``package`` and ``copy_files``.

    Unchanged directories and files are symlinked to ``root`` so move proofs do not
    recursively duplicate ``tests/`` or unrelated ``backend/app/`` packages while
    keeping all mutations inside ``sandbox``.
    """
    import shutil

    package_rel = Path("backend", *package.split("."))
    copied_files = {Path(rel) for rel in copy_files}
    if include_tests:
        copied_files.add(Path("tests/backend/pytest/conftest.py"))

    real_dirs: set[Path] = set()
    for target in (package_rel, *copied_files):
        parent = target.parent
        while parent != Path("."):
            real_dirs.add(parent)
            parent = parent.parent

    def _populate_dir(rel_dir: Path) -> None:
        source_dir = root / rel_dir
        dest_dir = sandbox / rel_dir
        if rel_dir == package_rel:
            shutil.copytree(source_dir, dest_dir, ignore=shutil.ignore_patterns("__pycache__"))
            return
        if rel_dir not in real_dirs:
            dest_dir.parent.mkdir(parents=True, exist_ok=True)
            dest_dir.symlink_to(source_dir)
            return
        dest_dir.mkdir(parents=True, exist_ok=True)
        for entry in sorted(source_dir.iterdir()):
            if entry.name in _OVERLAY_SKIP_NAMES:
                continue
            child_rel = rel_dir / entry.name
            if child_rel == package_rel:
                shutil.copytree(entry, sandbox / child_rel, ignore=shutil.ignore_patterns("__pycache__"))
            elif child_rel in copied_files:
                shutil.copy2(entry, sandbox / child_rel)
            elif child_rel in real_dirs:
                _populate_dir(child_rel)
            else:
                (sandbox / child_rel).symlink_to(entry)

    roots: list[Path] = [Path("backend/app")]
    if include_scanned_folders:
        roots.extend(Path(rel) for rel in SCANNED_FOLDERS if rel != "backend/app")
    if include_tests:
        roots.append(Path("tests"))
        (sandbox / "backend").mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / "backend/pytest.ini", sandbox / "backend/pytest.ini")
        alembic_ini = root / "backend/alembic.ini"
        if alembic_ini.is_file():
            (sandbox / "backend/alembic.ini").symlink_to(alembic_ini)

    for top in roots:
        _populate_dir(top)


def copy_scanned_folders(root: Path, sandbox: Path) -> None:
    """Copy the scanned production folders into a sandbox for a tolerated-move proof."""
    import shutil

    for relative in SCANNED_FOLDERS:
        shutil.copytree(
            root / relative,
            sandbox / relative,
            ignore=shutil.ignore_patterns("__pycache__", ".venv", "node_modules"),
        )


def move_implementation(sandbox: Path, package: str, exported: str) -> Path:
    """Relocate an export's current implementation in a sandbox, leaving callers untouched.

    Look up the binding before the move. A filename here would turn the proof
    that a rename is safe into a test that fails on that very rename.
    """
    target, _, attribute = module_bindings(package, sandbox)[exported].rpartition(".")
    assert target.startswith(package + ".")
    original = sandbox / "backend" / Path(*target.split(".")).with_suffix(".py")
    moved = original.with_name("relocated_" + original.name)
    assert not moved.exists()
    content = original.read_bytes()
    original.rename(moved)
    destination = target.rpartition(".")[0] + "." + moved.stem

    # Update relative and absolute imports and the lazy binding map. A package
    # may have sibling callers in addition to the exports in its initializer.
    owner = sandbox / "backend" / Path(*package.split("."))
    for path in owner.rglob("*.py"):
        namespace = ".".join(path.parent.relative_to(sandbox / "backend").parts)
        tree = ast.parse(path.read_text())
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                source = resolve_name("." * node.level + node.module, namespace)
                if source == target:
                    node.module, node.level = destination, 0
                    changed = True
            elif isinstance(node, ast.Constant) and node.value == target:
                node.value = destination
                changed = True
        if changed:
            path.write_text(ast.unparse(tree) + "\n")

    assert moved.read_bytes() == content and not original.exists()
    assert module_bindings(package, sandbox)[exported] == f"{destination}.{attribute}"
    return moved


def assert_sources(root: Path, sources: dict[str, str]) -> None:
    surfaces = load_surfaces(root)
    errors = [error for caller, source in sources.items() for error in violations(source, caller, surfaces)]
    assert not errors, "\n".join(errors)


def endpoint_dependency_violations(source: str, caller: str, *, is_package: bool = False) -> list[str]:
    """Service dependencies may not target HTTP adapters, by any form the shared resolver follows (#33)."""
    return [
        f"private API {error}"
        for error in forbidden_import_targets(source, caller, ("app.api.v1.endpoints",), is_package=is_package)
    ]


# --- Bound objects: what a loaded caller actually holds -----------------------------------
#
# The static checker sees import statements. A public module that re-exports a
# declared name (`from app.services.public import name`) hands the object to any
# caller of that module. Comparing a loaded caller's globals with the declared
# objects by identity sees the object whatever import path it took.

_PRIMITIVES = (str, bytes, int, float, complex, bool, type(None))


def exported_objects(surfaces: tuple[Surface, ...]) -> dict[int, list[tuple[Surface, str, object]]]:
    """`id(object)` -> every (surface, declared name, object) that exports it, from the loaded roots."""

    result: dict[int, list[tuple[Surface, str, object]]] = {}
    for surface in surfaces:
        package = app_module(surface.package)
        for name in surface.exports:
            value = getattr(package, name)
            if not isinstance(value, _PRIMITIVES):
                result.setdefault(id(value), []).append((surface, name, value))
    return result


def bound_object_violations(
    module: object,
    surfaces: tuple[Surface, ...],
    exported: dict[int, list[tuple[Surface, str, object]]] | None = None,
) -> list[str]:
    """Globals of a loaded caller that its role may not hold, by whatever path they arrived.

    A declared object must be declared for the caller's role in at least one package
    that exports it; a function or class defined inside a declared package that no
    package exports may not be held at all.
    """
    import inspect

    exported = exported_objects(surfaces) if exported is None else exported
    caller = module.__name__
    errors = []
    for local, value in sorted(vars(module).items()):
        if local.startswith("__") or isinstance(value, _PRIMITIVES):
            continue
        owners = [entry for entry in exported.get(id(value), ()) if entry[2] is value]
        owners = [(surface, name) for surface, name, _ in owners if not surface.internal(caller)]
        if owners:
            if not any(surface.role(caller) in surface.exports[name] for surface, name in owners):
                declared = ", ".join(f"{surface.package}.{name}" for surface, name in owners)
                errors.append(f"private API {caller}: holds {local} = {declared} outside its declared role")
            continue
        if inspect.isfunction(value) or inspect.isclass(value):
            defined_in = getattr(value, "__module__", None) or ""
            for surface in surfaces:
                if defined_in.startswith(surface.package + ".") and not surface.internal(caller):
                    errors.append(f"private API {caller}: holds undeclared {defined_in}.{value.__name__} as {local}")
    return errors


PINNED_HOLDINGS = Path(__file__).with_name("_private_api_pinned_holdings.toml")
_HOLDING = re.compile(r"private API (?P<caller>\S+): holds \S+ = (?P<declared>\S+) outside its declared role$")


def load_pinned_holdings(path: Path = PINNED_HOLDINGS) -> frozenset[tuple[str, str]]:
    """The exact, shrink-only list of (endpoint, declared object) holdings outside a role (no expiry)."""
    registry = load_architecture_registry(path, decision="ARC-05")
    assert set(registry) == {"schema_version", "kind", "decision", "holdings"}, sorted(registry)
    entries = registry["holdings"]
    assert isinstance(entries, list), "private API pinned holdings must be a list"
    result: set[tuple[str, str]] = set()
    for entry in entries:
        assert isinstance(entry, dict) and set(entry) == {"caller", "holds", "reason", "issue"}, (
            f"private API pinned holding fields: {entry!r}"
        )
        caller, holds = entry["caller"], entry["holds"]
        assert isinstance(caller, str) and caller.startswith("app.api.v1.endpoints."), f"pinned caller: {entry!r}"
        assert isinstance(holds, str) and holds.startswith("app.services._"), f"pinned holding target: {entry!r}"
        assert isinstance(entry["reason"], str) and entry["reason"].strip(), f"pinned holding reason: {entry!r}"
        assert entry["issue"] == "#254", f"pinned holding issue reference: {entry!r}"
        assert (caller, holds) not in result, f"duplicate pinned holding: {entry!r}"
        result.add((caller, holds))
    return frozenset(result)


def holding_drift(errors: list[str], pinned: frozenset[tuple[str, str]], *, ceiling: int) -> dict[str, list[str]]:
    """Bound-object violations against the pinned holdings: exact match, no growth past `ceiling`."""
    observed: set[tuple[str, str]] = set()
    unpinned = []
    for error in errors:
        match = _HOLDING.match(error)
        if match and (match["caller"], match["declared"]) in pinned:
            observed.add((match["caller"], match["declared"]))
        else:
            unpinned.append(error)
    drift = {
        "unpinned": sorted(unpinned),
        "stale_pinned": sorted(f"{caller} holds {holds}" for caller, holds in pinned - observed),
        "over_ceiling": [f"{len(pinned)} > {ceiling}"] if len(pinned) > ceiling else [],
    }
    return {kind: entries for kind, entries in drift.items() if entries}


# --- Dependency-direction import rules -------------------------------------------------
#
# `violations` above answers "may this caller use that declared name". Dependency
# rules ask a different question: "does this module reach that module at all", by
# any import form. `import_targets` resolves every dotted target a module reaches;
# each rule then matches the targets against the modules it forbids.

UNRESOLVED_DYNAMIC_IMPORT = "<unresolved dynamic import>"
# Where first-party modules live, so re-exports are read from source, not imported.
_MODULE_SEARCH_PATHS = ("backend", "scripts/security", "")


_MODULE_FILE_CACHE: dict[tuple[str, Path], Path | None] = {}


def _module_file(module: str, root: Path) -> Path | None:
    """The source file of `module`: first-party from `root`, otherwise its installed spec.

    Cached per (module, root); a sandbox gets its own root, and file contents are
    re-read by `_module_index` when they change.
    """
    key = (module, root)
    if key not in _MODULE_FILE_CACHE:
        _MODULE_FILE_CACHE[key] = _find_module_file(module, root)
    return _MODULE_FILE_CACHE[key]


def _find_module_file(module: str, root: Path) -> Path | None:
    parts = module.split(".")
    if not all(part.isidentifier() for part in parts):
        return None
    for search in _MODULE_SEARCH_PATHS:
        base = root / search / Path(*parts)
        for candidate in (base / "__init__.py", base.with_suffix(".py")):
            if candidate.is_file():
                return candidate
    if parts[0] in {"app", "release_parity_audit", "scripts", "tests"}:
        return None
    from importlib.util import find_spec

    try:
        spec = find_spec(module)
    except (ImportError, ValueError, AttributeError):
        return None
    origin = getattr(spec, "origin", None)
    return Path(origin) if origin and origin.endswith(".py") else None


# Keyed by file and modification time, so a sandbox copy or an edited file is re-read.
_BINDINGS_CACHE: dict[tuple[Path, int], tuple[dict[str, str], tuple[str, ...]]] = {}


def _literal_bindings(mapping: ast.expr) -> dict[str, tuple[str, str]] | None:
    """Read only zero-argument loaders of the form lambda: import_module("...").name."""
    if not isinstance(mapping, ast.Dict):
        return None
    bindings: dict[str, tuple[str, str]] = {}
    for key, loader in zip(mapping.keys, mapping.values, strict=True):
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str) or key.value in bindings:
            return None
        match loader:
            case ast.Lambda(
                args=ast.arguments(posonlyargs=[], args=[], vararg=None, kwonlyargs=[], kwarg=None),
                body=ast.Attribute(
                    value=ast.Call(
                        func=ast.Name(id="import_module"), args=[ast.Constant(value=str() as target)], keywords=[]
                    ),
                    attr=attribute,
                ),
            ) if all(part.isidentifier() for part in target.split(".")):
                bindings[key.value] = target, attribute
            case _:
                return None
    return bindings


def _module_index(module: str, root: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    """(names `module` binds to other modules' objects, modules it star-imports)."""
    path = _module_file(module, root)
    if path is None:
        return {}, ()
    key = (path, path.stat().st_mtime_ns)
    if key in _BINDINGS_CACHE:
        return _BINDINGS_CACHE[key]
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return {}, ()
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    bindings: dict[str, str] = {}
    stars: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bindings[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            try:
                source = resolve_name("." * node.level + (node.module or ""), package) if node.level else node.module
            except (ImportError, ValueError):
                continue
            for alias in node.names:
                if alias.name == "*":
                    stars.append(source or "")
                else:
                    bindings[alias.asname or alias.name] = f"{source}.{alias.name}"
        elif (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "_BINDINGS" for target in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            for name, (target, attribute) in (_literal_bindings(node.value) or {}).items():
                bindings[name] = f"{target}.{attribute}"

    def chain(node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return bindings.get(node.id)
        if isinstance(node, ast.Attribute):
            prefix = chain(node.value)
            return None if prefix is None else f"{prefix}.{node.attr}"
        return None

    # Module-level re-export assignments: `name = imported` or `name = imported.attribute`.
    for _ in range(4):
        for statement in tree.body:
            if isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value is not None:
                value = chain(statement.value)
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                for target in targets:
                    if value is not None and isinstance(target, ast.Name):
                        bindings[target.id] = value
    _BINDINGS_CACHE[key] = (bindings, tuple(stars))
    return _BINDINGS_CACHE[key]


def module_bindings(module: str, root: Path = _REPO_ROOT) -> dict[str, str]:
    """Names a module binds to another module's object: imports (eager, deferred or
    type-checking), module-level re-export assignments (`name = module.attribute`) and a
    literal import targets in the lazy `_BINDINGS` map. A lazy root that resolves
    names any other way is rejected by `lazy_root_violations`, so this map is complete."""
    return _module_index(module, root)[0]


def star_sources(module: str, root: Path = _REPO_ROOT) -> tuple[str, ...]:
    """Modules that `module` star-imports, so any name it does not bind may come from them."""
    return _module_index(module, root)[1]


_CANONICAL_LAZY_GETATTR = ast.dump(
    ast.parse(
        "def __getattr__(name: str) -> Any:\n"
        "    if name not in _BINDINGS:\n"
        '        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")\n'
        "    return _BINDINGS[name]()\n"
    ).body[0]
)


def lazy_root_violations(source: str, module: str) -> list[str]:
    """A module that resolves names lazily must do it only through one literal `_BINDINGS` map.

    `module_bindings` reads that map statically; any other lazy resolution (another
    map name, a computed map, a fallback in `__getattr__`) would hide what the root
    reaches from every dependency rule. A declared root's type-checking imports,
    `_BINDINGS` and `CALLER_EXPORTS` must also name the same objects.
    """
    tree = ast.parse(source)

    def binds(node: ast.AST, name: str) -> bool:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return node.name == name
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return any((alias.asname or alias.name.split(".")[0]) == name for alias in node.names)
        return isinstance(node, ast.Name) and node.id == name and not isinstance(node.ctx, ast.Load)

    def module_level(statements: list[ast.stmt]):
        # Module scope only: a class's own `__getattr__` method is not a lazy module root.
        for statement in statements:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                yield statement
                continue
            for node in ast.walk(statement):
                yield node

    getattr_bindings = [node for node in module_level(tree.body) if binds(node, "__getattr__")]
    if not getattr_bindings:
        return []
    errors: list[str] = []
    getattr_defs = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "__getattr__"]
    if len(getattr_bindings) != 1 or len(getattr_defs) != 1:
        errors.append(f"{module}: __getattr__ must be one top-level function")
    elif ast.dump(getattr_defs[0]) != _CANONICAL_LAZY_GETATTR:
        errors.append(f"{module}: __getattr__ must resolve only through _BINDINGS")
    import_module_bindings = [node for node in module_level(tree.body) if binds(node, "import_module")]
    if not (
        len(import_module_bindings) == 1
        and isinstance(import_module_bindings[0], ast.ImportFrom)
        and import_module_bindings[0].module == "importlib"
        and import_module_bindings[0] in tree.body
    ):
        errors.append(f"{module}: import_module must be importlib.import_module")
    maps = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "_BINDINGS"
    ]
    uses = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "_BINDINGS"]
    lazy = _literal_bindings(maps[0].value) if len(maps) == 1 else None
    if lazy is None:
        errors.append(f'{module}: _BINDINGS must be one top-level literal dict of lambda: import_module("...").name')
        return errors
    if len(uses) != 3:  # the literal and the two reads in the canonical __getattr__
        errors.append(f"{module}: _BINDINGS is used outside the canonical __getattr__")
    exports = next(
        (
            node.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "CALLER_EXPORTS" for target in node.targets)
        ),
        None,
    )
    if exports is None:
        return errors
    typed = {
        alias.asname or alias.name: (node.module, alias.name)
        for statement in tree.body
        if isinstance(statement, ast.If)
        and isinstance(statement.test, ast.Name)
        and statement.test.id == "TYPE_CHECKING"
        for node in statement.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    declared = set(ast.literal_eval(exports))
    for label, left, right in (
        ("TYPE_CHECKING imports", set(typed), set(lazy)),
        ("_BINDINGS", set(lazy), declared),
        ("CALLER_EXPORTS", declared, set(typed)),
    ):
        if left != right:
            errors.append(f"{module}: {label} drift {sorted(left ^ right)}")
    errors.extend(
        f"{module}: TYPE_CHECKING binds {name} to {typed[name]} but _BINDINGS to {lazy[name]}"
        for name in sorted(set(typed) & set(lazy))
        if typed[name] != lazy[name]
    )
    return errors


def resolve_reexports(target: str, root: Path = _REPO_ROOT) -> list[str]:
    """`target` and every module it is re-exported from, following package roots and modules.

    `app.services._auth_session.resolve_sso_exchange` also yields
    `app.services._auth_session.outcomes.resolve_sso_exchange` and the module that
    defines it, so a rule on the defining module also sees an import through a root.
    """
    found = [target]
    pending = [target]
    while pending and len(found) < 64:
        current = pending.pop()
        parts = current.split(".")
        for split in range(len(parts) - 1, 0, -1):
            module, name, rest = ".".join(parts[:split]), parts[split], parts[split + 1 :]
            bound = module_bindings(module, root).get(name)
            candidates = [bound] if bound is not None else [f"{star}.{name}" for star in star_sources(module, root)]
            if not candidates:
                continue
            for candidate in candidates:
                resolved = ".".join([candidate, *rest])
                if resolved not in found:
                    found.append(resolved)
                    pending.append(resolved)
            break
    return found


def import_targets(
    source: str, module: str, *, is_package: bool = False, root: Path = _REPO_ROOT, calls_only: bool = False
) -> list[tuple[int, str]]:
    """Every dotted target `module` reaches, with its line (with `calls_only`, every target it calls).

    Covers absolute and relative `import`/`from` (also deferred ones, and star
    imports, which reach the module and every public name it binds),
    `importlib.import_module`/`__import__` (with `fromlist`)/`importlib.util.find_spec`/
    `pkgutil.resolve_name`/`sys.modules[...]` with string literals (positional or
    `name=`), `getattr(namespace, "name")`, `exec`/`eval` of literal code, dotted
    attribute chains on imported names and their simple aliases, names re-exported
    through a package root (eagerly or by a literal `_BINDINGS` map, whose own
    targets a lazy root reaches) or through another module (imports, star imports,
    `name = module.attribute`). A dynamic import, `sys.modules` lookup or
    `exec`/`eval` without a literal yields `UNRESOLVED_DYNAMIC_IMPORT`, so rules fail
    closed. Not covered: imports by file path (`spec_from_file_location`) and
    namespace mutation (`globals().update(...)`); no production module uses them.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [(0, UNRESOLVED_DYNAMIC_IMPORT)]
    package = module if is_package else module.rpartition(".")[0]
    names: dict[str, set[str]] = {
        name: {f"builtins.{name}"} for name in ("__import__", "getattr", "exec", "eval", "vars")
    }
    found: list[tuple[int, str]] = []

    def add(line: int, target: str) -> None:
        found.extend((line, resolved) for resolved in resolve_reexports(target, root))

    def relative(target: str, base: str) -> str | None:
        try:
            return resolve_name(target, base) if target.startswith(".") else target
        except (ImportError, ValueError):
            return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(node.lineno, alias.name)
                local = alias.asname or alias.name.split(".")[0]
                names.setdefault(local, set()).add(alias.name if alias.asname else local)
        elif isinstance(node, ast.ImportFrom):
            base = relative("." * node.level + (node.module or ""), package)
            if base is None:
                found.append((node.lineno, UNRESOLVED_DYNAMIC_IMPORT))
                continue
            for alias in node.names:
                if alias.name == "*":
                    # A star import runs `base` and binds its public names, including
                    # the ones it binds to other modules (eagerly or lazily) or star-imports.
                    starred, pending_stars = [base], [base]
                    while pending_stars and len(starred) < 16:
                        current = pending_stars.pop()
                        add(node.lineno, current)
                        for name in module_bindings(current, root):
                            if not name.startswith("_"):
                                add(node.lineno, f"{current}.{name}")
                        for star in star_sources(current, root):
                            if star not in starred:
                                starred.append(star)
                                pending_stars.append(star)
                    continue
                add(node.lineno, f"{base}.{alias.name}")
                names.setdefault(alias.asname or alias.name, set()).add(f"{base}.{alias.name}")

    def chains(node: ast.AST) -> set[str]:
        if isinstance(node, ast.Name):
            return set(names.get(node.id, ()))
        if isinstance(node, ast.Attribute):
            return {f"{prefix}.{node.attr}" for prefix in chains(node.value)}
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            # sys.modules["package.module"]
            if "sys.modules" in chains(node.value) and isinstance(node.slice.value, str):
                return {node.slice.value}
            # vars(namespace)["name"] and namespace.__dict__["name"]
            namespace = node.value
            if isinstance(namespace, ast.Call) and "builtins.vars" in chains(namespace.func) and namespace.args:
                return {f"{prefix}.{node.slice.value}" for prefix in chains(namespace.args[0])}
            if isinstance(namespace, ast.Attribute) and namespace.attr == "__dict__":
                return {f"{prefix}.{node.slice.value}" for prefix in chains(namespace.value)}
        if isinstance(node, ast.Call):
            functions = chains(node.func)
            literal = node.args[0] if node.args else _keyword(node, "name")
            if functions & _DYNAMIC_IMPORTS:
                if isinstance(literal, ast.Constant) and isinstance(literal.value, str):
                    if "pkgutil.resolve_name" in functions:
                        return {literal.value.replace(":", ".")}
                    anchor = node.args[1] if len(node.args) > 1 and "importlib.import_module" in functions else None
                    anchor = anchor or _keyword(node, "package")
                    base = anchor.value if isinstance(anchor, ast.Constant) else package
                    target = relative(literal.value, str(base))
                    if not target:
                        return set()
                    fromlist = node.args[3] if len(node.args) > 3 else _keyword(node, "fromlist")
                    try:
                        members = ast.literal_eval(fromlist) if fromlist is not None else ()
                    except ValueError:
                        members = ()
                    return {target, *(f"{target}.{member}" for member in members if isinstance(member, str))}
            if "builtins.getattr" in functions and len(node.args) >= 2:
                attribute = node.args[1]
                if isinstance(attribute, ast.Constant) and isinstance(attribute.value, str):
                    return {f"{prefix}.{attribute.value}" for prefix in chains(node.args[0])}
        return set()

    # Simple aliases (`alias = module.attribute`) until no new binding appears.
    for _ in range(8):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                values = chains(node.value)
                for target in targets:
                    if isinstance(target, ast.Name) and not values <= names.get(target.id, set()):
                        names.setdefault(target.id, set()).update(values)
                        changed = True
        if not changed:
            break

    # A name also bound locally (def, class, parameter, other assignment) is not
    # trusted to call the imported object.
    shadowed = {
        bound
        for node in ast.walk(tree)
        for bound in (
            [node.name]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            else [node.arg]
            if isinstance(node, ast.arg)
            else [target.id for target in node.targets if isinstance(target, ast.Name)]
            if isinstance(node, ast.Assign) and not chains(node.value)
            else []
        )
    }
    # A lazy root that passes `lazy_root_violations` reaches exactly its literal
    # `_BINDINGS` targets through the canonical `__getattr__`.
    lazy_getattr = next(
        (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "__getattr__"), None
    )
    if lazy_getattr is not None and not lazy_root_violations(source, module):
        lazy_map = next(
            node
            for node in tree.body
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "_BINDINGS"
        )
        bindings = _literal_bindings(lazy_map.value)
        assert bindings is not None
        for target_module, attribute in bindings.values():
            add(lazy_map.lineno, f"{target_module}.{attribute}")

    calls: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
            for target in chains(node):
                add(node.lineno, target)
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and "sys.modules" in chains(node.value)
            and not (isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str))
            and not (isinstance(node.slice, ast.Name) and node.slice.id == "__name__")
        ):
            found.append((node.lineno, UNRESOLVED_DYNAMIC_IMPORT))
        if isinstance(node, ast.Call):
            functions = chains(node.func)
            literal = node.args[0] if node.args else _keyword(node, "name")
            is_literal = isinstance(literal, ast.Constant) and isinstance(literal.value, str)
            if functions & _DYNAMIC_IMPORTS and not is_literal:
                found.append((node.lineno, UNRESOLVED_DYNAMIC_IMPORT))
            if functions & {"builtins.exec", "builtins.eval"}:
                # Literal code is analysed as code in this module; anything else fails closed.
                if is_literal:
                    found.extend(
                        (node.lineno, target)
                        for _, target in import_targets(literal.value, module, is_package=is_package, root=root)
                    )
                else:
                    found.append((node.lineno, UNRESOLVED_DYNAMIC_IMPORT))
            base = node.func
            while isinstance(base, ast.Attribute):
                base = base.value
            if not (isinstance(base, ast.Name) and base.id in shadowed):
                calls.extend(
                    (node.lineno, resolved) for function in functions for resolved in resolve_reexports(function, root)
                )
    return sorted(set(calls if calls_only else found))


def forbidden_import_targets(
    source: str,
    module: str,
    forbidden: tuple[str, ...],
    *,
    allowed: tuple[str, ...] = (),
    is_package: bool = False,
    root: Path = _REPO_ROOT,
) -> list[str]:
    """Import-rule violations: targets inside a `forbidden` module (or unresolved dynamic imports),
    except targets inside an `allowed` module."""

    def within(target: str, prefixes: tuple[str, ...]) -> bool:
        return any(target == prefix or target.startswith(prefix + ".") for prefix in prefixes)

    return [
        f"{module}:{line} reaches {target}"
        for line, target in import_targets(source, module, is_package=is_package, root=root)
        if (target == UNRESOLVED_DYNAMIC_IMPORT or within(target, forbidden)) and not within(target, allowed)
    ]


def load_exceptions(path: Path, *, root: Path = _REPO_ROOT, today=None) -> frozenset[tuple[str, str]]:
    import tomllib
    from datetime import UTC, date, datetime

    current = today or datetime.now(UTC).date()
    packages = declared_packages(root)
    document = tomllib.loads(path.read_text())
    assert set(document) == {"exceptions"}, "private API invalid exception schema"
    result = set()
    for entry in document["exceptions"]:
        assert set(entry) == {"caller", "target", "expires", "reason"}, "private API exception fields"
        caller, target = entry["caller"], entry["target"]
        assert isinstance(caller, str) and caller.startswith("app.services."), "private API caller exception"
        assert isinstance(target, str) and any(target.startswith(package + ".") for package in packages)
        assert all(part.isidentifier() for part in (caller + "." + target).split(".")), "private API wildcard"
        assert isinstance(entry["expires"], date) and entry["expires"] >= current, "private API expired exception"
        assert isinstance(entry["reason"], str) and entry["reason"].strip(), "private API exception reason"
        assert (caller, target) not in result, "private API duplicate exception"
        result.add((caller, target))
    return frozenset(result)
