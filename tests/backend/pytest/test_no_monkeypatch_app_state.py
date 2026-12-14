"""Starlette ``State`` must be patched through ``state_patch``, never monkeypatch.

Since pytest 9.2.0 ``monkeypatch.setattr`` restores from the instance
``__dict__``; ``State`` keeps attributes in a private mapping, so teardown
deletes them from the module-global ``app.state`` (docs/agent/PYTEST_RUNTIME_NOTES.md).
This AST scan rejects ``monkeypatch.setattr``/``delattr`` on a ``State`` target,
following plain, annotated and walrus name aliases of both. Fixtures that wrap
``monkeypatch`` and other indirect forms are out of its reach.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS_ROOT = Path(__file__).resolve().parent
PATCH_METHODS = {"setattr", "delattr"}


def _is_monkeypatch_factory(node: ast.expr | None) -> bool:
    """``MonkeyPatch()`` / ``pytest.MonkeyPatch()`` / ``MonkeyPatch.context()``."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr == "context":
        func = func.value
    if isinstance(func, ast.Attribute):
        return func.attr == "MonkeyPatch"
    return isinstance(func, ast.Name) and func.id == "MonkeyPatch"


def _is_monkeypatch_annotation(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr == "MonkeyPatch"
    if isinstance(node, ast.Name):
        return node.id == "MonkeyPatch"
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.rsplit(".", 1)[-1] == "MonkeyPatch"
    return False


def _is_state_expression(node: ast.expr) -> bool:
    """``<x>.state``, ``getattr(<x>, "state")`` or ``State(...)``."""
    if isinstance(node, ast.Attribute):
        return node.attr == "state"
    if isinstance(node, ast.Call):
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name == "getattr" and len(node.args) >= 2:
            attr = node.args[1]
            return isinstance(attr, ast.Constant) and attr.value == "state"
        return name == "State"
    return False


def _is_state_annotation(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr == "State"
    if isinstance(node, ast.Name):
        return node.id == "State"
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.rsplit(".", 1)[-1] == "State"
    return False


def _name_bindings(tree: ast.AST) -> list[tuple[str, ast.expr, ast.expr | None]]:
    """(name, value, annotation) for ``x = v``, ``x: T = v`` and ``(x := v)``."""
    bindings: list[tuple[str, ast.expr, ast.expr | None]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            bindings.extend(
                (target.id, node.value, None)
                for target in node.targets
                if isinstance(target, ast.Name)
            )
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if isinstance(node.target, ast.Name):
                bindings.append((node.target.id, node.value, node.annotation))
        elif isinstance(node, ast.NamedExpr):
            bindings.append((node.target.id, node.value, None))
    return bindings


def _collect_bindings(tree: ast.AST) -> tuple[set[str], set[str]]:
    """Return (monkeypatch receiver names, aliases bound to a ``State``).

    Name aliases (``mp = monkeypatch``, ``current = state``) are followed to a
    fixed point, so chains of plain or annotated assignments stay covered.
    """
    receivers = {"monkeypatch"}
    state_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.With | ast.AsyncWith):
            for item in node.items:
                if _is_monkeypatch_factory(item.context_expr) and isinstance(
                    item.optional_vars, ast.Name
                ):
                    receivers.add(item.optional_vars.id)
        elif isinstance(node, ast.arg) and _is_monkeypatch_annotation(node.annotation):
            receivers.add(node.arg)
    bindings = _name_bindings(tree)
    while True:
        before = (len(receivers), len(state_aliases))
        for name, value, annotation in bindings:
            aliased = value.id if isinstance(value, ast.Name) else None
            if (
                _is_monkeypatch_factory(value)
                or _is_monkeypatch_annotation(annotation)
                or aliased in receivers
            ):
                receivers.add(name)
            if (
                _is_state_expression(value)
                or _is_state_annotation(annotation)
                or aliased in state_aliases
            ):
                state_aliases.add(name)
        if (len(receivers), len(state_aliases)) == before:
            return receivers, state_aliases


def _targets_state(call: ast.Call, state_aliases: set[str]) -> bool:
    if not call.args:
        return False
    target = call.args[0]
    if _is_state_expression(target):
        return True
    if isinstance(target, ast.Name) and target.id in state_aliases:
        return True
    if isinstance(target, ast.Constant) and isinstance(target.value, str):
        # String form: monkeypatch.setattr("app.main.app.state.redis", value)
        return ".state." in target.value or target.value.endswith(".state")
    return False


def find_monkeypatched_state(source: str, filename: str = "<test>") -> list[str]:
    tree = ast.parse(source, filename=filename)
    receivers, state_aliases = _collect_bindings(tree)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in PATCH_METHODS
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in receivers
        ):
            continue
        if _targets_state(node, state_aliases):
            violations.append(f"{filename}:{node.lineno}: {ast.unparse(node)[:120]}")
    return violations


def test_backend_tests_never_monkeypatch_starlette_state() -> None:
    violations: list[str] = []
    for path in sorted(TESTS_ROOT.rglob("*.py")):
        violations.extend(
            find_monkeypatched_state(
                path.read_text(encoding="utf-8"),
                filename=str(path.relative_to(TESTS_ROOT)),
            )
        )
    assert not violations, (
        "Patch Starlette State through the state_patch fixture, not monkeypatch:\n"
        + "\n".join(violations)
    )


def test_scan_rejects_seeded_state_monkeypatches() -> None:
    seeded = '''
import pytest
from starlette.datastructures import State
from app.main import app


def test_a(monkeypatch):
    monkeypatch.setattr(app.state, "redis", None)
    monkeypatch.delattr(client.app.state, "settings", raising=False)
    monkeypatch.setattr("app.main.app.state.redis", None)


def test_b(mp: pytest.MonkeyPatch):
    state = app.state
    mp.setattr(state, "db_engine", None)


def test_c():
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(State(), "redis", None)
    local = pytest.MonkeyPatch()
    local.setattr(request.app.state, "redis", None)
'''
    violations = find_monkeypatched_state(seeded)
    assert sorted(int(entry.split(":")[1]) for entry in violations) == [8, 9, 10, 15, 20, 22]


def test_scan_follows_name_and_annotated_aliases() -> None:
    # Realistic alias forms the first scan missed (review S8).
    seeded = '''
import pytest
from starlette.datastructures import State
from app.main import app


def test_d(monkeypatch):
    state: State = app.state
    monkeypatch.setattr(state, "redis", None)
    mp = monkeypatch
    mp.setattr(app.state, "redis", None)
    patcher: pytest.MonkeyPatch = monkeypatch
    patcher.delattr(getattr(app, "state"), "redis")
    again = mp
    current = state
    again.setattr(current, "settings", None)
    if (walrus := monkeypatch):
        walrus.setattr(app.state, "redis", None)
'''
    violations = find_monkeypatched_state(seeded)
    assert sorted(int(entry.split(":")[1]) for entry in violations) == [9, 11, 13, 16, 18]


def test_scan_allows_state_patch_and_unrelated_monkeypatches() -> None:
    clean = '''
from app.main import app


def test_ok(monkeypatch, state_patch):
    state_patch.setattr(app.state, "redis", None)
    monkeypatch.setattr(app, "title", "x")
    monkeypatch.setattr(scheduler_runtime.runtime_state, "scheduler", None)
    monkeypatch.setattr("app.main.settings.DEBUG", True)
    setattr(app.state, "redis", None)
'''
    assert find_monkeypatched_state(clean) == []
