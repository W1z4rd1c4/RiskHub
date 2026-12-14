"""Shared helpers for the per-family architecture deepening locks (not collected: no test_ prefix)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _declared_read_model_implementation(package: str, name: str):
    from importlib import import_module

    root = import_module(package)
    assert name in root.CALLER_EXPORTS
    implementation = getattr(root, name)
    assert implementation.__module__.startswith(package + ".")
    owner = REPO_ROOT / "backend" / Path(*package.split("."))
    assert implementation.__name__ == name
    assert Path(inspect.getfile(implementation)).is_relative_to(owner)
    assert not any(
        parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        for parameter in inspect.signature(implementation).parameters.values()
    )
    definitions = [
        node
        for path in owner.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]
    assert len(definitions) == 1, f"{name} must have one canonical implementation"
    assert definitions[0].args.vararg is None and definitions[0].args.kwarg is None
    return implementation
