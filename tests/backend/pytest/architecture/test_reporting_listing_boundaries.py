"""Declared reporting/listing interfaces, real internal moves and seeded negatives."""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.backend.pytest._app_targets import app_module
from tests.backend.pytest.architecture._private_api_boundary import (
    declared_packages,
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
            "from app.services._register_listings.issues import plan_issue_listing",
            "app.api.new",
        ),
        (
            "from app.services._register_listings import plan_control_listing",
            "app.api.new",
        ),
        ("from app.services._register_listings import plan_kri_listing", "app.api.new"),
        (
            "from app.services._register_listings import plan_vendor_listing",
            "app.api.new",
        ),
        (
            "from app.services._reporting.exports.rows import _issue_to_row",
            "app.services.other",
        ),
        ("from app.services._reporting import missing", "app.api.new"),
        (
            "import app.services._reporting as api\ngetattr(api, 'build_issue_export_rows')",
            "app.api.new",
        ),
    ],
)
def test_reachthrough_and_undeclared_planners_are_rejected(source, caller):
    assert violations(source, caller, load_surfaces(ROOT))


@pytest.mark.parametrize("package", ["_register_listings", "_reporting"])
def test_declared_root_exports_resolve_and_unknown_attribute_refuses(package):

    module = app_module("app.services." + package)
    assert module.__all__ == list(module.CALLER_EXPORTS)
    for name in module.__all__:
        assert getattr(module, name) is not None
    with pytest.raises(AttributeError):
        getattr(module, "definitely_undeclared")


# First imports that are not declared package roots; every declared root is added by
# discovery, so a new declaration is composed cold without editing this list.
_UNDECLARED_FIRST_IMPORTS = (
    "app.services.risk_row_criteria",
    "app.services.approval_intake",
    "app.core.approval_helpers",
    # Capability projections import declared package roots (#254), not leaf modules.
    "app.services._authorization_capabilities",
)
_DECLARED_ROOTS = declared_packages(ROOT)
_COLD_IMPORT_TARGETS = (*_UNDECLARED_FIRST_IMPORTS, *_DECLARED_ROOTS)
_COLD_IMPORT_RESULTS: dict[str, subprocess.CompletedProcess[str]] = {}
_OPENAPI_CHECK_TARGET = _COLD_IMPORT_TARGETS[0]


@pytest.mark.parametrize("first", _COLD_IMPORT_TARGETS)
def test_cold_import_order_and_mounted_endpoints(first, request):
    # Lazy roots bind nothing on import, so every declared name is resolved too:
    # first the first root's names cold, then every root's names after the app composes.
    if first not in _COLD_IMPORT_RESULTS:
        selected = [
            item.callspec.params["first"]
            for item in request.session.items
            if getattr(item, "originalname", None) == "test_cold_import_order_and_mounted_endpoints"
            and hasattr(item, "callspec")
            and "first" in item.callspec.params
        ]
        targets = tuple(dict.fromkeys(selected)) if first in selected else (first,)
        scripts = {
            target: (
                f"import importlib; first = importlib.import_module({target!r}); "
                "[getattr(first, name) for name in getattr(first, 'CALLER_EXPORTS', ())]; "
                "from app.main import app; "
                + (
                    "paths=app.openapi()['paths']; "
                    if target == _OPENAPI_CHECK_TARGET or len(targets) == 1
                    else (
                        "walk=(lambda w, rs, p='': {p+r.path for r in rs if hasattr(r, 'path')} | "
                        "{x for r in rs if hasattr(r, 'original_router') "
                        "for x in w(w, r.original_router.routes, p+r.include_context.prefix)}); "
                        "paths=walk(walk, app.routes); "
                    )
                )
                + "assert '/api/v1/issues/export' in paths; assert '/api/v1/kris/export' in paths; "
                "from app.schemas.control import ControlRead; from app.schemas.kri import KRIResponse; "
                "from app.schemas.risk import RiskRead; "
                "assert all(model.model_json_schema() for model in (ControlRead, KRIResponse, RiskRead)); "
                f"roots = [importlib.import_module(root) for root in {_DECLARED_ROOTS!r}]; "
                "[getattr(root, name) for root in roots for name in root.CALLER_EXPORTS]"
            )
            for target in targets
            if target not in _COLD_IMPORT_RESULTS
        }
        if scripts:
            with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as executor:
                futures = {
                    target: executor.submit(
                        subprocess.run,
                        [sys.executable, "-c", script],
                        cwd=ROOT / "backend",
                        capture_output=True,
                        text=True,
                        timeout=45,
                    )
                    for target, script in scripts.items()
                }
                for target, future in futures.items():
                    _COLD_IMPORT_RESULTS[target] = future.result()
    result = _COLD_IMPORT_RESULTS[first]
    assert result.returncode == 0, result.stdout + result.stderr


_MOVE_CASES = (
    ("app.services._register_listings", "plan_issue_listing"),
    ("app.services._reporting", "build_kri_register_rows"),
)
_MOVE_RESULTS: dict[tuple[str, str], subprocess.CompletedProcess[str]] = {}


def _run_reporting_move_case(base_dir: Path, package: str, exported: str) -> subprocess.CompletedProcess[str]:
    sandbox = base_dir / package.rsplit(".", 1)[-1] / "repo"
    journey = "tests/backend/pytest/test_reporting_boundary_http.py"
    overlay_move_sandbox(ROOT, sandbox, package, include_tests=True, copy_files=(journey,))
    move_implementation(sandbox, package, exported)
    assert load_surfaces(sandbox) == load_surfaces(ROOT)
    assert (sandbox / journey).read_bytes() == (ROOT / journey).read_bytes()
    environment = dict(
        os.environ,
        PYTHONPATH=str(sandbox / "backend") + os.pathsep + str(sandbox),
        TEST_DATABASE_URL="sqlite+aiosqlite:///:memory:",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "-q",
            "../" + journey,
            "-k",
            "csv_public_journey or export_denied_without_domain_authority",
        ],
        cwd=sandbox / "backend",
        env=environment,
        capture_output=True,
        text=True,
        timeout=90,
    )


@pytest.mark.parametrize("package,exported", _MOVE_CASES)
def test_real_internal_move_preserves_unchanged_public_csv_and_denial(
    tmp_path_factory, request, package, exported
):
    key = (package, exported)
    if key not in _MOVE_RESULTS:
        selected = [
            (item.callspec.params["package"], item.callspec.params["exported"])
            for item in request.session.items
            if getattr(item, "originalname", None)
            == "test_real_internal_move_preserves_unchanged_public_csv_and_denial"
            and hasattr(item, "callspec")
        ]
        cases = tuple(dict.fromkeys(selected)) if key in selected else (key,)
        pending = [case for case in cases if case not in _MOVE_RESULTS]
        if pending:
            base_dir = tmp_path_factory.mktemp("reporting_moves")
            with ThreadPoolExecutor(max_workers=min(len(pending), os.cpu_count() or 2)) as executor:
                futures = {
                    case: executor.submit(_run_reporting_move_case, base_dir, case[0], case[1])
                    for case in pending
                }
                for case, future in futures.items():
                    _MOVE_RESULTS[case] = future.result()
    result = _MOVE_RESULTS[key]
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout


@pytest.mark.parametrize("entity", ["risk", "control", "kri", "issue", "vendor"])
def test_declared_planner_wrapper_cannot_evade_implementation_ownership(
    monkeypatch, entity
):
    from app.services import _register_listings
    from tests.backend.pytest import test_architecture_deepening_read_models as locks

    name = "plan_" + entity + "_listing"
    original = getattr(_register_listings, name)

    def forwarder(*args, **kwargs):
        return original(*args, **kwargs)

    monkeypatch.setattr(_register_listings, name, forwarder)
    with pytest.raises(AssertionError):
        locks.test_declared_read_models_bind_one_canonical_implementation()
