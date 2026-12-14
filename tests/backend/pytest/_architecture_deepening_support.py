"""Shared helpers for the per-family architecture deepening locks (not collected: no test_ prefix)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _source(relative_path: str) -> str:
    return (REPO_ROOT / relative_path).read_text(encoding="utf-8")


def _tree(relative_path: str) -> ast.Module:
    return ast.parse(_source(relative_path), filename=relative_path)


def _defined_class_names(relative_path: str) -> set[str]:
    return {node.name for node in ast.walk(_tree(relative_path)) if isinstance(node, ast.ClassDef)}


def _defined_function_names(relative_path: str) -> set[str]:
    return {
        node.name
        for node in ast.walk(_tree(relative_path))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def _imports_module(relative_path: str, module_name: str) -> bool:
    for node in ast.walk(_tree(relative_path)):
        if isinstance(node, ast.Import):
            if any(alias.name == module_name for alias in node.names):
                return True
        if isinstance(node, ast.ImportFrom) and node.module == module_name:
            return True
    return False


def _imports_relative_module(relative_path: str, module_name: str) -> bool:
    for node in ast.walk(_tree(relative_path)):
        if isinstance(node, ast.ImportFrom) and node.level > 0 and node.module == module_name:
            return True
    return False


def _has_varargs_forwarder(relative_path: str) -> bool:
    for node in ast.walk(_tree(relative_path)):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if node.args.vararg is None and node.args.kwarg is None:
            continue
        body_source = ast.get_source_segment(_source(relative_path), node) or ""
        if "return " in body_source and ("*args" in body_source or "**kwargs" in body_source):
            return True
    return False


def _function_body_source(relative_path: str, function_name: str) -> str:
    source = _source(relative_path)
    for node in ast.walk(_tree(relative_path)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == function_name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"{function_name} not found in {relative_path}")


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


def _operation_path(operation):
    return str(Path(inspect.getfile(operation)).resolve().relative_to(REPO_ROOT))
