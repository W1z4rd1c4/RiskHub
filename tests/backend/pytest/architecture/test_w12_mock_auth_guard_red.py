from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
SECURITY = REPO_ROOT / "backend/app/core/security.py"
DEPS = REPO_ROOT / "backend/app/api/deps.py"


def test_mock_auth_branch_is_guarded_by_two_conjuncts() -> None:
    security_tree = ast.parse(SECURITY.read_text())
    security_defs = {
        node.name
        for node in ast.walk(security_tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "get_current_user" not in security_defs, (
        "Legacy app.core.security.get_current_user must stay retired; auth lives in app.api.deps"
    )

    deps_tree = ast.parse(DEPS.read_text())
    for node in ast.walk(deps_tree):
        if isinstance(node, ast.If):
            test_expr = ast.unparse(node.test)
            if (
                "x_mock_user_id" in test_expr
                and "mock_auth_enabled" in test_expr
                and "debug" in test_expr
                and " and " in test_expr
            ):
                return
    raise AssertionError(
        "mock-auth branch in app.api.deps must be gated by x_mock_user_id, mock_auth_enabled, AND debug"
    )
