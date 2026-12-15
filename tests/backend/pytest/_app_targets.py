"""Resolve declarative test references only to modules in this checkout's app."""

from importlib.util import find_spec
from pathlib import Path
from pkgutil import resolve_name
from types import ModuleType

APP = Path(__file__).resolve().parents[3] / "backend/app"


def _check_origin(name: str) -> None:
    parts = name.split(".")
    if parts[0] != "app" or not all(part.isidentifier() for part in parts):
        raise ValueError(f"Expected a RiskHub application module, got {name!r}")

    # Looking up a submodule can import its parent. Check each parent first,
    # including packages that were already loaded before this test started.
    for depth in range(1, len(parts) + 1):
        current = ".".join(parts[:depth])
        path = APP.joinpath(*parts[1:depth])
        spec = find_spec(current)
        if spec is None or not spec.origin:
            raise ImportError(f"Missing application module {current}")
        source = Path(spec.origin).resolve()
        if not source.is_relative_to(APP) or source not in {path / "__init__.py", path.with_suffix(".py")}:
            raise ImportError(f"Unexpected source for application module {current}")


def app_module(name: str) -> ModuleType:
    _check_origin(name)
    module = resolve_name(f"{name}:")
    if not isinstance(module, ModuleType):
        raise TypeError(f"Expected an application module for {name}")
    return module


def app_object(reference: str) -> object:
    """Resolve a single module:attribute pair without executing a source fragment."""
    name, _, attribute = reference.partition(":")
    if not attribute.isidentifier():
        raise ValueError("Expected one attribute name")
    _check_origin(name)
    return resolve_name(reference)
