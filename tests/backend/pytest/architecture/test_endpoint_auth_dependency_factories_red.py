from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam

from app.api.deps import get_current_user
from app.models.role import RoleType
from app.models.user import AccessScope

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
ENDPOINTS_ROOT = REPO_ROOT / "backend/app/api/v1/endpoints"
SHARED_AUTH_MODULE = REPO_ROOT / "backend/app/api/v1/endpoints/_auth_dependencies.py"


def _local_require_function_defs() -> dict[str, list[str]]:
    offenders: dict[str, list[str]] = {}
    for path in sorted(ENDPOINTS_ROOT.rglob("*.py")):
        if path == SHARED_AUTH_MODULE or "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        names = [
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("require_")
        ]
        if names:
            offenders[path.relative_to(REPO_ROOT).as_posix()] = sorted(names)
    return offenders


def _user_with_role(
    role: RoleType | None,
    *,
    access_scope: AccessScope = AccessScope.GLOBAL,
    is_active: bool = True,
):
    role_obj = None if role is None else SimpleNamespace(name=role, is_active=is_active)
    return SimpleNamespace(role=role_obj, access_scope=access_scope)


def test_endpoint_packages_do_not_define_local_require_factories() -> None:
    assert _local_require_function_defs() == {}


def test_shared_role_dependencies_preserve_platform_admin_policy() -> None:
    from app.api.v1.endpoints._auth_dependencies import require_platform_admin

    admin = _user_with_role(RoleType.ADMIN)
    assert require_platform_admin(admin) is admin

    with pytest.raises(HTTPException) as exc_info:
        require_platform_admin(_user_with_role(RoleType.CRO))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Admin access required"


def test_shared_role_dependencies_preserve_riskhub_cro_policy() -> None:
    from app.api.v1.endpoints._auth_dependencies import get_cro_user, require_cro

    cro = _user_with_role(RoleType.CRO)
    assert require_cro(cro) is cro
    assert get_cro_user(cro) is cro

    with pytest.raises(HTTPException) as exc_info:
        require_cro(_user_with_role(RoleType.RISK_MANAGER))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Risk Hub access requires CRO role"

    with pytest.raises(HTTPException) as non_global_exc:
        require_cro(_user_with_role(RoleType.CRO, access_scope=AccessScope.DEPARTMENT))
    assert non_global_exc.value.status_code == 403

    with pytest.raises(HTTPException) as inactive_role_exc:
        get_cro_user(_user_with_role(RoleType.CRO, is_active=False))
    assert inactive_role_exc.value.status_code == 403


@pytest.mark.parametrize("dependency_name", ["require_platform_admin", "get_cro_user"])
def test_shared_role_dependencies_keep_fastapi_current_user_dependency(dependency_name: str) -> None:
    from app.api.v1.endpoints import _auth_dependencies

    dependency = getattr(_auth_dependencies, dependency_name)
    signature = inspect.signature(dependency)
    current_user = signature.parameters["current_user"]

    assert isinstance(current_user.default, DependsParam)
    assert current_user.default.dependency is get_current_user


def test_governance_operator_dependency_resolves_current_user_first() -> None:
    from app.api.v1.endpoints._auth_dependencies import require_governance_operator

    current_user = inspect.signature(require_governance_operator).parameters["current_user"]
    assert isinstance(current_user.default, DependsParam)
    assert current_user.default.dependency is get_current_user


def test_vendor_report_dependency_checks_reports_read_before_role() -> None:
    """The role gate is chained after reports:read, preserving the 403 detail order."""
    from app.api.v1.endpoints._auth_dependencies import require_vendor_report_access

    current_user = inspect.signature(require_vendor_report_access).parameters["current_user"]
    assert isinstance(current_user.default, DependsParam)
    assert getattr(current_user.default.dependency, "required_capability", None) == ("reports", "read")
    assert getattr(require_vendor_report_access, "required_capability", None) == ("reports", "read")


@pytest.mark.parametrize(
    ("method", "path", "dependency_name"),
    [
        ("GET", "/orphaned-items/", "require_governance_operator"),
        ("POST", "/orphaned-items/scan", "require_governance_operator"),
        ("GET", "/orphaned-items/overview", "require_governance_operator"),
        ("GET", "/orphaned-items/stats", "require_governance_operator"),
        ("GET", "/orphaned-items/{orphan_id}", "require_governance_operator"),
        ("POST", "/orphaned-items/{orphan_id}/resolve", "require_governance_operator"),
        ("GET", "/vendor-reports/annual", "require_vendor_report_access"),
        ("GET", "/vendor-reports/dora-register", "require_vendor_report_access"),
    ],
)
def test_policy_routes_mount_shared_dependency(method: str, path: str, dependency_name: str) -> None:
    from app.api.v1.endpoints import _auth_dependencies
    from app.api.v1.router import api_router
    from tests.backend.pytest._route_inventory import find_api_route

    dependency = getattr(_auth_dependencies, dependency_name)
    route = find_api_route(api_router.routes, path=path, method=method)
    assert dependency in {item.call for item in route.dependant.dependencies}
