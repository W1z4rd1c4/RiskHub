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
from pathlib import Path

import pytest

from tests.backend.pytest._app_targets import app_module
from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets, import_targets

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]


def _declared_read_model_implementation(package: str, name: str):
    """The declared root's binding, checked to be the package's one non-forwarding definition."""
    root = app_module(package)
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


def adapter_calls_declared_name(source: str, adapter: str, package: str, name: str) -> bool:
    """The adapter calls the declared name itself (by whatever import path), not a local copy."""
    return f"{package}.{name}" in {target for _, target in import_targets(source, adapter, calls_only=True)}


def test_declared_read_models_bind_one_canonical_implementation() -> None:
    """Root, facade and adapter bindings are the package's single, non-forwarding implementation.

    Identity, not text: a forwarder or an equivalent copy in a root, facade or
    adapter is a different object even when every behaviour test still passes. HTTP
    adapters must also call the bound name, so an unused canonical import beside a
    local copy fails; a service facade only re-exports it.
    """
    for package, name, consumers in CANONICAL_READ_MODELS:
        canonical = _declared_read_model_implementation(package, name)
        for consumer in consumers:
            module = app_module(consumer)
            assert getattr(module, name) is canonical, f"{consumer}.{name}"
            if consumer.startswith("app.api."):
                assert adapter_calls_declared_name(inspect.getsource(module), consumer, package, name), (
                    f"{consumer} does not call {package}.{name}"
                )

    quarterly = _declared_read_model_implementation("app.services._quarterly_comparison", "build_quarterly_comparison")
    owner = REPO_ROOT / "backend/app/services/_quarterly_comparison"
    dependencies = inspect.getclosurevars(quarterly).globals
    for type_name in QUARTERLY_RESULT_TYPES:
        model = dependencies[type_name]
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
        owner = inspect.getmodule(builder)
        assert owner is not None and builder.__globals__ is vars(owner)
        assert getattr(owner, name) is getattr(_monitoring_status, name)
        tree = ast.parse(inspect.getsource(owner))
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


# The actor model and the async session type are the only ORM/SQLAlchemy names an adapter needs.
_METRIC_ADAPTER_ALLOWED = ("app.models.User", "app.models.user.User", "sqlalchemy.ext.asyncio")


def _metric_policy_imports(source: str, caller: str) -> list[str]:
    """What would let a dashboard adapter compute its own metric population: an ORM model but the
    actor, a SQLAlchemy query construct or the issue scope/exception policy, by any import form
    (re-exports through a service or package root, module attributes, dynamic imports)."""
    offenders = forbidden_import_targets(source, caller, ("app.models", "sqlalchemy"), allowed=_METRIC_ADAPTER_ALLOWED)
    offenders += [
        f"{caller}:{line} reaches {target}"
        for line, target in import_targets(source, caller)
        if target.rpartition(".")[2] in _METRIC_POLICY_NAMES
    ]
    offenders += [
        f"{caller}:{node.lineno} names {node.id if isinstance(node, ast.Name) else node.attr}"
        for node in ast.walk(ast.parse(source))
        if (isinstance(node, ast.Name) and node.id in _METRIC_POLICY_NAMES)
        or (isinstance(node, ast.Attribute) and node.attr in _METRIC_POLICY_NAMES)
    ]
    return offenders


def test_dashboard_metric_adapters_do_not_import_metric_policy() -> None:
    """Dashboard adapters bind declared metric owners; they import no ORM model but the actor,
    no SQLAlchemy query construct and no issue scope/exception policy (D)."""
    offenders = {}
    for name in DASHBOARD_METRIC_ADAPTERS:
        module = app_module(_DASHBOARD + name)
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
