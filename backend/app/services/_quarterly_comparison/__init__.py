"""Declared read-model caller surface; policy implementation stays package-private."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._quarterly_comparison.composition import PERIOD_METRICS as PERIOD_METRICS
    from app.services._quarterly_comparison.composition import SNAPSHOT_METRICS as SNAPSHOT_METRICS
    from app.services._quarterly_comparison.composition import build_quarterly_comparison as build_quarterly_comparison
    from app.services._quarterly_comparison.periods import parse_quarter as parse_quarter

CALLER_EXPORTS = {
    "PERIOD_METRICS": ("service",),
    "SNAPSHOT_METRICS": ("service",),
    "build_quarterly_comparison": ("service", "quarterly_adapter"),
    "parse_quarter": ("service",),
}
CALLER_ROLES = {
    "app.api.v1.endpoints.dashboard.quarterly": "quarterly_adapter",
}
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "PERIOD_METRICS": lambda: import_module("app.services._quarterly_comparison.composition").PERIOD_METRICS,
    "SNAPSHOT_METRICS": lambda: import_module("app.services._quarterly_comparison.composition").SNAPSHOT_METRICS,
    "build_quarterly_comparison": lambda: import_module(
        "app.services._quarterly_comparison.composition"
    ).build_quarterly_comparison,
    "parse_quarter": lambda: import_module("app.services._quarterly_comparison.periods").parse_quarter,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
