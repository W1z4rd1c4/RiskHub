from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.backend.pytest._app_targets import app_module

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]

ADMIN_DOCS_ENDPOINT = REPO_ROOT / "backend/app/api/v1/endpoints/admin/docs.py"
AUDIT_TRAIL_ENDPOINT = REPO_ROOT / "backend/app/api/v1/endpoints/reports/audit_trail_excel.py"
SUMMARY_ENDPOINT = REPO_ROOT / "backend/app/api/v1/endpoints/reports/summary_excel.py"


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def test_admin_docs_endpoint_delegates_document_assembly_to_service() -> None:
    source = ADMIN_DOCS_ENDPOINT.read_text()
    modules = _imported_modules(ADMIN_DOCS_ENDPOINT)

    assert "app.services._documentation_service" in modules
    assert "glob(" not in source
    assert "open(" not in source
    assert "_parse_frontmatter" not in source
    assert "_extract_tags_from_metadata" not in source


@pytest.mark.parametrize("endpoint", [AUDIT_TRAIL_ENDPOINT, SUMMARY_ENDPOINT])
def test_report_excel_endpoints_delegate_report_assembly_to_service(endpoint: Path) -> None:
    source = endpoint.read_text()
    modules = _imported_modules(endpoint)


    from app.services import _reporting
    from tests.backend.pytest.architecture._private_api_boundary import load_surfaces, violations

    caller = ".".join(endpoint.relative_to(REPO_ROOT / "backend").with_suffix("").parts)
    adapter = app_module(caller)
    operation = "build_audit_trail_export" if endpoint == AUDIT_TRAIL_ENDPOINT else "build_summary_export"
    assert getattr(adapter, operation) is getattr(_reporting, operation)
    assert "app.services._reporting" in modules
    assert violations(source, caller, load_surfaces(REPO_ROOT)) == []
    for forbidden in (
        "select(",
        "selectinload",
        "db.execute",
        "generate_tabular_csv",
        "control_visibility_clause",
        "risk_visibility_clause",
        "visible_risk_ids",
    ):
        assert forbidden not in source
