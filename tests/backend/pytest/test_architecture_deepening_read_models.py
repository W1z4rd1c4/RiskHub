"""Read-model, listing and reporting locks that declarations and behaviour tests cannot express.

#254/#255: the name-location pins and source-text checks on the declared packages
(`_risk_questionnaires`, `_control_execution`, `_register_listings`, `_reporting`,
`_dashboard_metrics`, `_monitoring_status`, `_quarterly_comparison`) are retired in
favour of the package declarations, the declared-boundary checker and HTTP behaviour
tests. Each retired lock and its pointer is listed in
docs/development/private-api-boundary-pilot.md ("Tooling and frontend tranche").

What remains is runtime object identity (one canonical implementation: an equivalent
duplicate returns the same sample values, so no behaviour test can see it) and AST
dependency rules. Seeded violations for every lock here live in
tests/backend/pytest/architecture/test_read_model_boundaries.py and
test_reporting_listing_boundaries.py.
"""

from __future__ import annotations

import ast
import inspect
from dataclasses import is_dataclass
from importlib import import_module
from importlib.util import resolve_name

import pytest

from tests.backend.pytest._architecture_deepening_support import (
    REPO_ROOT,
    _declared_read_model_implementation,
)

pytestmark = pytest.mark.contract

_DASHBOARD = "app.api.v1.endpoints.dashboard."
_LIST_ROUTES = {
    "risk": "app.api.v1.endpoints.risks.crud.list",
    "control": "app.api.v1.endpoints.controls.crud.list",
    "kri": "app.api.v1.endpoints.kris.crud.list",
    "issue": "app.api.v1.endpoints.issues.crud.list",
    "vendor": "app.api.v1.endpoints.vendors.crud",
}

# (declared package, declared name, modules whose binding must be that same object)
CANONICAL_READ_MODELS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("app.services._dashboard_metrics", "build_dashboard_summary_metrics", (_DASHBOARD + "summary",)),
    ("app.services._dashboard_metrics", "build_available_periods", (_DASHBOARD + "quarterly",)),
    ("app.services._dashboard_metrics", "build_committee_summary_metrics", (_DASHBOARD + "committee",)),
    ("app.services._dashboard_metrics", "build_issue_summary_metrics", (_DASHBOARD + "issues_metrics",)),
    ("app.services._dashboard_metrics", "build_issue_aging_metrics", (_DASHBOARD + "issues_metrics",)),
    ("app.services._dashboard_metrics", "build_issue_severity_metrics", (_DASHBOARD + "issues_metrics",)),
    ("app.services._dashboard_metrics", "load_risk_distribution", (_DASHBOARD + "risks",)),
    ("app.services._dashboard_metrics", "load_risks_by_cell", (_DASHBOARD + "risks",)),
    ("app.services._monitoring_status", "apply_control_monitoring_rows", ()),
    ("app.services._monitoring_status", "apply_kri_monitoring_rows", ()),
    (
        "app.services._quarterly_comparison",
        "build_quarterly_comparison",
        ("app.services.quarterly_comparison_service", _DASHBOARD + "quarterly"),
    ),
    ("app.services._register_listings", "plan_risk_listing", (_LIST_ROUTES["risk"],)),
    ("app.services._register_listings", "plan_control_listing", ()),
    ("app.services._register_listings", "plan_kri_listing", ()),
    ("app.services._register_listings", "plan_issue_listing", (_LIST_ROUTES["issue"],)),
    ("app.services._register_listings", "plan_vendor_listing", ()),
    ("app.services._register_listings", "build_control_listing_plan", (_LIST_ROUTES["control"],)),
    ("app.services._register_listings", "build_kri_listing_plan", (_LIST_ROUTES["kri"],)),
    ("app.services._register_listings", "build_register_listing_plan", ()),
    (
        "app.services._register_listings",
        "execute_register_listing_plan",
        tuple(_LIST_ROUTES[entity] for entity in ("risk", "control", "kri", "issue")),
    ),
    ("app.services._register_listings", "list_vendor_governance", (_LIST_ROUTES["vendor"],)),
)

# Typed quarterly results the composition returns; one definition each inside the package.
QUARTERLY_RESULT_TYPES = ("QuarterMetricComposition", "SnapshotSourceDecision")


def test_declared_read_models_bind_one_canonical_implementation() -> None:
    """Root, facade and adapter bindings are the package's single, non-forwarding implementation.

    Identity, not text: a forwarder or an equivalent copy in a root, facade or
    adapter is a different object even when every behaviour test still passes.
    """
    for package, name, consumers in CANONICAL_READ_MODELS:
        canonical = _declared_read_model_implementation(package, name)
        for consumer in consumers:
            assert getattr(import_module(consumer), name) is canonical, f"{consumer}.{name}"

    quarterly = _declared_read_model_implementation("app.services._quarterly_comparison", "build_quarterly_comparison")
    owner = REPO_ROOT / "backend/app/services/_quarterly_comparison"
    for type_name in QUARTERLY_RESULT_TYPES:
        model = quarterly.__globals__[type_name]
        assert is_dataclass(model)
        assert model.__module__.startswith("app.services._quarterly_comparison.")
        definitions = [
            node
            for path in owner.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.ClassDef) and node.name == type_name
        ]
        assert len(definitions) == 1, f"{type_name} must have one canonical definition"


def test_monitoring_export_rows_are_owned_by_monitoring_status_module() -> None:
    """Report builders bind the declared monitoring projection and own no monitoring derivation (D)."""
    from app.services import _monitoring_status, _reporting

    forbidden = {
        "derive_control_monitoring_snapshot",
        "derive_kri_monitoring_snapshot",
        "ControlMonitoringFacts",
        "KRIMonitoringFacts",
        "_datetime_or_none",
        "_date_or_none",
        "_str_or_none",
        "_int_value",
        "_float_value",
    }
    for resource, name in (("controls", "apply_control_monitoring_rows"), ("kris", "apply_kri_monitoring_rows")):
        builder = _reporting.get_export_builder(resource)
        assert builder.__globals__[name] is getattr(_monitoring_status, name)
        tree = ast.parse(inspect.getsource(inspect.getmodule(builder)))
        defined = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        }
        referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        imported = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        }
        assert not ((defined | referenced | imported) & forbidden), builder.__module__


DASHBOARD_METRIC_ADAPTERS = ("summary", "quarterly", "committee", "issues_metrics", "risks")
# Population, scope and exception policy that belongs to `_dashboard_metrics`.
_METRIC_POLICY_NAMES = frozenset({"get_issue_scope_clause", "issue_has_active_approved_exception"})


def _metric_policy_imports(source: str, caller: str) -> list[str]:
    """Imports that would let a dashboard adapter compute its own metric population."""
    offenders: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "sqlalchemy" or alias.name.startswith("app.models"):
                    offenders.append(f"import {alias.name}")
            continue
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        if node.level:
            module = resolve_name("." * node.level + module, caller.rpartition(".")[0])
        for alias in node.names:
            orm_model = module.split(".")[:2] == ["app", "models"] and alias.name != "User"
            query_builder = module.split(".")[0] == "sqlalchemy" and module != "sqlalchemy.ext.asyncio"
            if orm_model or query_builder or alias.name in _METRIC_POLICY_NAMES:
                offenders.append(f"from {module} import {alias.name}")
    return offenders


def test_dashboard_metric_adapters_do_not_import_metric_policy() -> None:
    """Dashboard adapters bind declared metric owners; they import no ORM model but the actor,
    no SQLAlchemy query construct and no issue scope/exception policy (D)."""
    offenders = {}
    for name in DASHBOARD_METRIC_ADAPTERS:
        module = import_module(_DASHBOARD + name)
        found = _metric_policy_imports(inspect.getsource(module), module.__name__)
        if found:
            offenders[module.__name__] = found
    assert offenders == {}


def test_endpoint_collection_helpers_reuse_service_contracts() -> None:
    """The endpoint collection adapter re-uses the one service collection contract, never a copy."""
    from app.api.v1.endpoints import _collection as adapter
    from app.services import _collection_contracts as contracts

    for name in (
        "CollectionQuery",
        "CollectionListingDefinition",
        "build_grouped_collection_response",
        "build_grouped_collection_page",
    ):
        canonical = getattr(contracts, name)
        assert getattr(adapter, name, canonical) is canonical, name


def test_dashboard_cell_filter_reuses_configured_range_owner() -> None:
    """Distribution and drilldown share the configured net-level range and Risk visibility owners."""
    from app.core.permissions import risk_visibility_clause
    from app.services import _dashboard_metrics, risk_levels

    for name in ("load_risk_distribution", "load_risks_by_cell"):
        loader_globals = getattr(_dashboard_metrics, name).__globals__
        assert loader_globals["get_configured_risk_level_ranges"] is risk_levels.get_configured_risk_level_ranges
        assert (
            loader_globals["build_risk_level_condition_from_ranges"]
            is risk_levels.build_risk_level_condition_from_ranges
        )
        assert loader_globals["risk_visibility_clause"] is risk_visibility_clause
