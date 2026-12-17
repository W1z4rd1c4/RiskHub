"""Reviewed read-model roots reject private reach-through before policy-preserving moves."""

from __future__ import annotations

from inspect import getclosurevars
from pathlib import Path

import pytest

from tests.backend.pytest._app_targets import app_module
from tests.backend.pytest.architecture._private_api_boundary import (
    load_surfaces,
    move_implementation,
    overlay_move_sandbox,
    violations,
)

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize(
    "source,caller",
    [
        (
            "from app.services._dashboard_metrics.risks import load_risks_by_cell",
            "app.api.new",
        ),
        ("from app.services._dashboard_metrics import issues", "app.api.new"),
        (
            "from app.services._monitoring_status.export_rows import apply_kri_monitoring_rows",
            "app.services.other",
        ),
        (
            "from app.services._monitoring_status import apply_kri_monitoring_rows",
            "app.api.new",
        ),
        (
            "from app.services._monitoring_status import export_rows",
            "app.services.other",
        ),
        (
            "from app.services._quarterly_comparison.composition import build_quarterly_comparison",
            "app.services.other",
        ),
        (
            "from app.services._quarterly_comparison import build_quarterly_comparison",
            "app.api.new",
        ),
    ],
)
def test_new_read_model_boundaries_reject_leaf_and_role_bypasses(source, caller):
    assert violations(source, caller, load_surfaces(ROOT))


@pytest.mark.parametrize(
    "package", ["_dashboard_metrics", "_monitoring_status", "_quarterly_comparison"]
)
def test_new_root_declarations_resolve_without_module_escape_hatches(package):
    root = app_module("app.services." + package)
    assert root.__all__ == list(root.CALLER_EXPORTS)
    for name in root.__all__:
        exported = getattr(root, name)
        assert exported is not None
        assert not hasattr(exported, "__path__")
        assert type(exported).__name__ != "module"
    with pytest.raises(AttributeError):
        getattr(root, "undeclared_read_model_name")


@pytest.mark.parametrize(
    "package,name",
    [
        ("_dashboard_metrics", "build_dashboard_summary_metrics"),
        ("_dashboard_metrics", "build_issue_summary_metrics"),
        ("_monitoring_status", "apply_kri_monitoring_rows"),
        ("_quarterly_comparison", "build_quarterly_comparison"),
        ("_dashboard_metrics", "load_risk_distribution"),
        ("_dashboard_metrics", "load_risks_by_cell"),
    ],
)
def test_root_wrapper_mutants_do_not_replace_canonical_implementation(
    monkeypatch, package, name
):
    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    root = app_module("app.services." + package)
    original = getattr(root, name)

    def forwarder(*args, **kwargs):
        return original(*args, **kwargs)

    monkeypatch.setattr(root, name, forwarder)
    with pytest.raises(AssertionError):
        locks.test_declared_read_models_bind_one_canonical_implementation()


@pytest.mark.parametrize(
    "consumer,name",
    [
        ("app.api.v1.endpoints.dashboard.summary", "build_dashboard_summary_metrics"),
        ("app.api.v1.endpoints.dashboard.issues_metrics", "build_issue_aging_metrics"),
        ("app.services.quarterly_comparison_service", "build_quarterly_comparison"),
        ("app.api.v1.endpoints.dashboard.risks", "load_risks_by_cell"),
    ],
)
def test_adapter_copy_of_canonical_read_model_is_detected(monkeypatch, consumer, name):
    """An adapter-local copy with identical code and globals still fails the identity lock."""
    from types import FunctionType

    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    module = app_module(consumer)
    canonical = getattr(module, name)
    copy = FunctionType(
        canonical.__code__,
        canonical.__globals__,
        canonical.__name__,
        canonical.__defaults__,
        canonical.__closure__,
    )
    copy.__kwdefaults__ = canonical.__kwdefaults__
    monkeypatch.setattr(module, name, copy)
    with pytest.raises(AssertionError, match=name):
        locks.test_declared_read_models_bind_one_canonical_implementation()


@pytest.mark.parametrize(
    "name", ["get_configured_risk_level_ranges", "build_risk_level_condition_from_ranges", "risk_visibility_clause"]
)
def test_cell_loader_with_private_policy_copy_is_detected(monkeypatch, name):
    """A cell loader that resolves its range or visibility policy from a private copy fails."""
    from types import FunctionType

    from app.services import _dashboard_metrics
    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    loader = _dashboard_metrics.load_risks_by_cell
    policy = getclosurevars(loader).globals[name]

    def private_copy(*args, **kwargs):
        return policy(*args, **kwargs)

    detached = FunctionType(
        loader.__code__,
        {**loader.__globals__, name: private_copy},
        loader.__name__,
        loader.__defaults__,
        loader.__closure__,
    )
    detached.__kwdefaults__ = loader.__kwdefaults__
    monkeypatch.setattr(_dashboard_metrics, "load_risks_by_cell", detached)
    with pytest.raises(AssertionError):
        locks.test_dashboard_cell_filter_reuses_configured_range_owner()


@pytest.mark.parametrize(
    "fragment",
    [
        "def derive_kri_monitoring_snapshot(row):\n    return row\n",
        "from app.services._monitoring_status import KRIMonitoringFacts\n",
        "def _int_value(value):\n    return int(value)\n",
    ],
)
def test_report_builder_owning_monitoring_derivation_is_detected(monkeypatch, fragment):
    import inspect

    from app.services import _reporting
    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    builder_module = inspect.getmodule(_reporting.get_export_builder("kris"))
    original = inspect.getsource
    monkeypatch.setattr(
        inspect,
        "getsource",
        lambda obj: original(obj) + "\n" + fragment if obj is builder_module else original(obj),
    )
    with pytest.raises(AssertionError):
        locks.test_monitoring_export_rows_are_owned_by_monitoring_status_module()


@pytest.mark.parametrize(
    "name", ["CollectionQuery", "build_grouped_collection_response", "build_grouped_collection_page"]
)
def test_endpoint_collection_contract_copy_is_detected(monkeypatch, name):
    from types import FunctionType

    from app.api.v1.endpoints import _collection as adapter
    from app.services import _collection_contracts as contracts
    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    canonical = getattr(contracts, name)
    if isinstance(canonical, type):
        copy = type(name, (canonical,), {})
    else:
        copy = FunctionType(canonical.__code__, canonical.__globals__, name, canonical.__defaults__)
    monkeypatch.setattr(adapter, name, copy, raising=False)
    with pytest.raises(AssertionError, match=name):
        locks.test_endpoint_collection_helpers_reuse_service_contracts()


def test_monitoring_classifier_reexport_keeps_its_existing_population_owner():
    from app.services import _monitoring_status, kri_populations

    assert _monitoring_status.classify_kri_breach is kri_populations.classify_kri_breach
    for projection, derive in [
        ("apply_control_monitoring_rows", "derive_control_monitoring_snapshot"),
        ("apply_kri_monitoring_rows", "derive_kri_monitoring_snapshot"),
    ]:
        dependencies = getclosurevars(getattr(_monitoring_status, projection)).globals
        assert dependencies[derive] is getattr(_monitoring_status, derive)


_READ_MODEL_MOVE_CASES = (
    ("app.services._dashboard_metrics", "build_dashboard_summary_metrics"),
    ("app.services._monitoring_status", "apply_kri_monitoring_rows"),
    ("app.services._quarterly_comparison", "build_quarterly_comparison"),
)
_READ_MODEL_MOVE_RESULTS: dict[tuple[str, str], object] = {}


def _run_read_model_move_case(base_dir: Path, package: str, exported: str):
    import os
    import subprocess
    import sys

    sandbox = base_dir / package.rsplit(".", 1)[-1] / "repo"
    journeys = [
        "test_read_model_boundary_http.py",
        "test_dashboard.py",
        "test_kri_export_population_http.py",
    ]
    overlay_move_sandbox(
        ROOT,
        sandbox,
        package,
        include_tests=True,
        copy_files=tuple(f"tests/backend/pytest/{file}" for file in journeys),
    )
    move_implementation(sandbox, package, exported)
    assert load_surfaces(sandbox) == load_surfaces(ROOT)
    for file in journeys:
        relative = Path("tests/backend/pytest") / file
        assert (sandbox / relative).read_bytes() == (ROOT / relative).read_bytes()
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "-q",
            *["../tests/backend/pytest/" + file for file in journeys],
            "-k",
            (
                "uses_canonical or historical_current_uses_stored_snapshot "
                "or empty_department_scope_marks_live_snapshot_missing "
                "or historical_overdue_uses_replayed_frequency_and_period "
                "or unavailable_historical_facts_do_not_fabricate_live_overdue_state"
            ),
        ],
        cwd=sandbox / "backend",
        env=dict(
            os.environ,
            PYTHONPATH=str(sandbox / "backend") + os.pathsep + str(sandbox),
            TEST_DATABASE_URL="sqlite+aiosqlite:///:memory:",
            DATABASE_URL="sqlite+aiosqlite:///:memory:",
            PYTHONDONTWRITEBYTECODE="1",
        ),
        capture_output=True,
        text=True,
        timeout=100,
    )


@pytest.mark.parametrize("package,exported", _READ_MODEL_MOVE_CASES)
def test_real_read_model_move_preserves_unchanged_public_journeys(
    tmp_path_factory, request, package, exported
):
    import os
    from concurrent.futures import ThreadPoolExecutor

    key = (package, exported)
    if key not in _READ_MODEL_MOVE_RESULTS:
        selected = [
            (item.callspec.params["package"], item.callspec.params["exported"])
            for item in request.session.items
            if getattr(item, "originalname", None)
            == "test_real_read_model_move_preserves_unchanged_public_journeys"
            and hasattr(item, "callspec")
        ]
        cases = tuple(dict.fromkeys(selected)) if key in selected else (key,)
        pending = [case for case in cases if case not in _READ_MODEL_MOVE_RESULTS]
        if pending:
            base_dir = tmp_path_factory.mktemp("read_model_moves")
            with ThreadPoolExecutor(max_workers=min(len(pending), os.cpu_count() or 3)) as executor:
                futures = {
                    case: executor.submit(_run_read_model_move_case, base_dir, case[0], case[1])
                    for case in pending
                }
                for case, future in futures.items():
                    _READ_MODEL_MOVE_RESULTS[case] = future.result()
    result = _READ_MODEL_MOVE_RESULTS[key]
    assert result.returncode == 0, result.stdout + result.stderr
    assert "19 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    "module_name,fragment",
    [
        # Route-owned Control count (was: "select(func.count(Control.id))").
        ("summary", "from sqlalchemy import func, select\nfrom app.models import Control"),
        # Route-owned quarterly snapshot read (was: "QuarterlyMetricSnapshot").
        ("quarterly", "from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot"),
        # Route-owned Issue population, scope and exception policy (was: "select(Issue)",
        # "get_issue_scope_clause", "issue_has_active_approved_exception" and the local
        # "_load_scoped_issues"/"_open_unsuppressed_issues"/"_issue_age_days" helpers that need them).
        ("issues_metrics", "from sqlalchemy import select\nfrom app.models import Issue"),
        ("issues_metrics", "from .....models.issue import Issue"),
        ("issues_metrics", "import sqlalchemy as sa"),
        ("issues_metrics", "from app.core.permissions import get_issue_scope_clause"),
        ("issues_metrics", "from app.services.issue_visibility_service import issue_has_active_approved_exception"),
        ("risks", "from app.models import Risk"),
        # The same dependencies by module attribute, dynamic import or a service re-export.
        ("issues_metrics", "from app.core import permissions\npermissions.get_issue_scope_clause(user)"),
        ("issues_metrics", "from app import models\nmodels.Issue"),
        ("issues_metrics", "import importlib\nimportlib.import_module('sqlalchemy').select"),
        ("issues_metrics", "from app.services.issue_deadline_service import Issue"),
        ("issues_metrics", "import app.models.issue as orm\norm.Issue"),
    ],
)
def test_endpoint_owned_policy_fragments_still_fail_with_canonical_bindings(
    monkeypatch, module_name, fragment
):
    import inspect

    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    endpoint = app_module("app.api.v1.endpoints.dashboard." + module_name)
    original = inspect.getsource
    # Keep every canonical binding intact; an additional route-owned policy dependency must fail.
    locks.test_dashboard_metric_adapters_do_not_import_metric_policy()
    monkeypatch.setattr(inspect, "getsource", lambda obj: original(obj) + "\n" + fragment
                        if obj is endpoint else original(obj))
    with pytest.raises(AssertionError):
        locks.test_dashboard_metric_adapters_do_not_import_metric_policy()


@pytest.mark.parametrize(
    "mutation",
    [
        # A local copy is called; the canonical import stays (unused).
        "\nasync def _local_summary(*args, **kwargs):\n    return None\n",
        # A local definition shadows the canonical name.
        "\nasync def build_dashboard_summary_metrics(*args, **kwargs):\n    return None\n",
    ],
    ids=["unused-canonical-import", "shadowing-copy"],
)
def test_seeded_adapter_calling_a_local_copy_fails(mutation):
    import inspect

    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    adapter = "app.api.v1.endpoints.dashboard.summary"
    package, name = "app.services._dashboard_metrics", "build_dashboard_summary_metrics"
    source = inspect.getsource(app_module(adapter))
    assert locks.adapter_calls_declared_name(source, adapter, package, name)
    if "_local_summary" in mutation:
        assert source.count(name + "(") >= 1
        source = source.replace(name + "(", "_local_summary(")
    assert not locks.adapter_calls_declared_name(source + mutation, adapter, package, name)
