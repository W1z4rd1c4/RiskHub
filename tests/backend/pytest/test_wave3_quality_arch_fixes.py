"""Regression suite for Wave 3 Track D audit findings (C-A8-01..10, C-A8-12..17)."""

from __future__ import annotations

import ast
import configparser
import importlib
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import security
from app.core.exceptions import ValidationError
from app.core.permissions import has_permission, is_platform_admin
from app.db.rbac_seed_contract import RBAC_ROLE_PERMISSIONS, RBAC_ROLES, expand_permission_keys
from app.models import GlobalConfig, RiskTypeConfig, Role, RolePermission, RoleType, User
from app.services import approval_execution_service
from app.services._governed_mutations._shared_helpers import (
    canonical_uuid4,
    has_independent_approver,
    is_positive_int,
    parse_positive_int,
    required_reason,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


# ---------------------------------------------------------------------------
# C-A8-01 / C-A8-15 / C-A8-17: Pytest config, SQLite template, fast Argon2id
# ---------------------------------------------------------------------------


def test_pytest_ini_disables_default_cov_and_postgresql_and_sets_loop_scope() -> None:
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / "backend/pytest.ini", encoding="utf-8")
    pytest_cfg = parser["pytest"]
    addopts = pytest_cfg["addopts"]

    assert "--cov=" not in addopts
    assert "-p no:postgresql" in addopts
    assert pytest_cfg["asyncio_default_fixture_loop_scope"] == "function"

    makefile_text = (REPO_ROOT / "scripts/Makefile").read_text(encoding="utf-8")
    assert "--cov=app" in makefile_text
    assert "--cov-fail-under=69" in makefile_text


@pytest.mark.asyncio
async def test_sqlite_template_clone_enforces_foreign_keys_and_fast_argon2(db_session: AsyncSession) -> None:
    bind = db_session.get_bind()
    if bind.dialect.name == "sqlite":
        fk_enabled = (await db_session.execute(text("PRAGMA foreign_keys"))).scalar_one()
        assert fk_enabled == 1

    encoded = security.get_password_hash("Wave3-Test-Password-123!")
    assert encoded.startswith("$argon2id$v=19$m=64,t=1,p=1$")
    assert security._bounded_password_hash(encoded)
    assert security.verify_password("Wave3-Test-Password-123!", encoded)
    assert not security.verify_password("wrong-password", encoded)


def test_ruff_toml_includes_backend_scripts() -> None:
    ruff_toml = (REPO_ROOT / "backend/ruff.toml").read_text(encoding="utf-8")
    assert '"scripts"' not in ruff_toml


# ---------------------------------------------------------------------------
# C-A8-02: Non-vacuous E2E approval & sensitive-field specs
# ---------------------------------------------------------------------------


def test_e2e_approval_specs_use_real_selectors_and_no_vacuous_patterns() -> None:
    specs = [
        REPO_ROOT / "tests/frontend/e2e/permissions/approvals-access.spec.ts",
        REPO_ROOT / "tests/frontend/e2e/approval-workflows/self-approval.spec.ts",
        REPO_ROOT / "tests/frontend/e2e/approval-workflows/tiered-approval.spec.ts",
        REPO_ROOT / "tests/frontend/e2e/sensitive-fields/null-clearing.spec.ts",
        REPO_ROOT / "tests/frontend/e2e/sensitive-fields/control-sensitive.spec.ts",
        REPO_ROOT / "tests/frontend/e2e/sensitive-fields/risk-sensitive.spec.ts",
        REPO_ROOT / "tests/frontend/e2e/sensitive-fields/priority-risk-edit.spec.ts",
    ]
    for path in specs:
        text_content = path.read_text(encoding="utf-8")
        assert ".text-emerald-400" not in text_content, f"Stale emerald class in {path.name}"
        assert ".text-rose-400" not in text_content, f"Stale rose class in {path.name}"
        assert 'tr, [class*="request"]' not in text_content, f"Broken table selector in {path.name}"
        assert "typeof hasCancel" not in text_content, f"Vacuous boolean typeof assertion in {path.name}"
        assert "toBe(-1)" not in text_content, f"Vacuous unseeded -1 assertion in {path.name}"


# ---------------------------------------------------------------------------
# C-A8-03: Postgres concurrency tests unskipped & TestProductionGuards real
# ---------------------------------------------------------------------------


def test_concurrency_suites_marked_postgres_without_unconditional_skip() -> None:
    for rel in (
        "tests/backend/pytest/test_concurrency_stress.py",
        "tests/backend/pytest/test_risks_concurrency.py",
    ):
        source = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "@pytest.mark.skip(" not in source
        assert "@pytest.mark.postgres" in source

    stress_tree = ast.parse((REPO_ROOT / "tests/backend/pytest/test_concurrency_stress.py").read_text(encoding="utf-8"))
    guards_cls = next(
        node for node in stress_tree.body if isinstance(node, ast.ClassDef) and node.name == "TestProductionGuards"
    )
    guard_tests = [node.name for node in guards_cls.body if isinstance(node, ast.FunctionDef)]
    assert len(guard_tests) >= 3


# ---------------------------------------------------------------------------
# C-A8-04 & C-A8-13: Fixture isolation, cache reset, role parity & collision
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_test_role_and_platform_admin_coexist_without_integrity_error(
    test_user: User,
    test_user_platform_admin: User,
) -> None:
    assert is_platform_admin(test_user_platform_admin)
    assert not is_platform_admin(test_user)
    assert has_permission(test_user, "risks", "read")
    assert not has_permission(test_user_platform_admin, "risks", "read")
    assert not has_permission(test_user_platform_admin, "activity_log", "read")


@pytest.mark.asyncio
async def test_platform_admin_and_seeded_contract_roles_match_rbac_seed_contract(
    db_session: AsyncSession,
    test_role_platform_admin: Role,
    seeded_role_risk_manager: Role,
    seeded_role_department_head: Role,
) -> None:
    async def _role_perm_keys(role_id: int) -> set[str]:
        row = (
            await db_session.execute(
                select(Role)
                .options(selectinload(Role.permissions).selectinload(RolePermission.permission))
                .where(Role.id == role_id)
            )
        ).scalar_one()
        return {
            f"{rp.permission.resource}:{rp.permission.action}"
            for rp in row.permissions
            if rp.permission is not None
        }

    assert await _role_perm_keys(test_role_platform_admin.id) == expand_permission_keys(RBAC_ROLE_PERMISSIONS["admin"])
    assert await _role_perm_keys(seeded_role_risk_manager.id) == expand_permission_keys(
        RBAC_ROLE_PERMISSIONS["risk_manager"]
    )
    assert await _role_perm_keys(seeded_role_department_head.id) == expand_permission_keys(
        RBAC_ROLE_PERMISSIONS["department_head"]
    )


def test_process_global_caches_cleared_by_helper() -> None:
    from app.api.v1.endpoints.dashboard.overview import DASHBOARD_OVERVIEW_CACHE
    from app.api.v1.endpoints.orphaned_items import ORPHAN_OVERVIEW_CACHE
    from app.api.v1.endpoints.users.summary import SHELL_SUMMARY_CACHE
    from app.services import sso_token_service
    from app.services._config import lookup as config_lookup
    from app.services._ict_register_lifecycle import dq_cache
    from tests.backend.pytest.conftest import _clear_process_global_caches

    DASHBOARD_OVERVIEW_CACHE.set(("probe",), {"ok": True})
    SHELL_SUMMARY_CACHE.set(("probe",), {"ok": True})
    ORPHAN_OVERVIEW_CACHE.set(("probe",), {"ok": True})
    config_lookup._config_cache["probe"] = ("value", 0.0)
    dq_cache._cache[(1, 0, "v", "c")] = dq_cache._CacheEntry(expires_at=999999999.0, result=None)  # type: ignore[arg-type]
    sso_token_service._verifier_cache[("t", "c", "u", 0, (), "")] = object()  # type: ignore[assignment]

    _clear_process_global_caches()

    assert DASHBOARD_OVERVIEW_CACHE.get(("probe",)) is None
    assert SHELL_SUMMARY_CACHE.get(("probe",)) is None
    assert ORPHAN_OVERVIEW_CACHE.get(("probe",)) is None
    assert "probe" not in config_lookup._config_cache
    assert dq_cache._cache == {}
    assert sso_token_service._verifier_cache == {}


@pytest.mark.asyncio
async def test_standalone_client_fixture_preserves_outer_dependency_overrides(
    db_session: AsyncSession,
    client_factory,
    test_user: User,
) -> None:
    from app.db.session import get_db
    from app.main import app
    from tests.backend.pytest import conftest

    def sentinel_dep() -> str:
        return "outer"

    def sentinel_override() -> str:
        return "preserved"

    app.dependency_overrides[sentinel_dep] = sentinel_override
    try:
        # 1. Verify real client_factory setup & teardown preserves pre-existing override.
        async with client_factory(current_user=test_user) as ac:
            assert ac is not None
            assert app.dependency_overrides.get(sentinel_dep) is sentinel_override
            assert get_db in app.dependency_overrides
        assert app.dependency_overrides.get(sentinel_dep) is sentinel_override
        assert get_db not in app.dependency_overrides

        # 2. Verify real standalone `client` fixture generator setup & teardown preserves override.
        client_gen = conftest.client.__wrapped__(db_session)
        ac_client = await anext(client_gen)
        try:
            assert ac_client is not None
            assert app.dependency_overrides.get(sentinel_dep) is sentinel_override
            assert get_db in app.dependency_overrides
        finally:
            with pytest.raises(StopAsyncIteration):
                await anext(client_gen)
        assert app.dependency_overrides.get(sentinel_dep) is sentinel_override
        assert get_db not in app.dependency_overrides

        # 3. Verify real standalone `auth_client` fixture generator setup & teardown preserves override.
        auth_gen = conftest.auth_client.__wrapped__(db_session, test_user)
        ac_auth = await anext(auth_gen)
        try:
            assert ac_auth is not None
            assert app.dependency_overrides.get(sentinel_dep) is sentinel_override
            assert get_db in app.dependency_overrides
        finally:
            with pytest.raises(StopAsyncIteration):
                await anext(auth_gen)
        assert app.dependency_overrides.get(sentinel_dep) is sentinel_override
        assert get_db not in app.dependency_overrides
    finally:
        app.dependency_overrides.pop(sentinel_dep, None)


# ---------------------------------------------------------------------------
# C-A8-05: Frontend deadcode non-zero exit & eslint no-explicit-any error
# ---------------------------------------------------------------------------


def test_frontend_cleanup_deadcode_fails_closed_on_unreachable_module(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True)
    (src_dir / "main.tsx").write_text("export const boot = 1;\n", encoding="utf-8")
    (src_dir / "orphanModule.ts").write_text("export const unused = 42;\n", encoding="utf-8")
    out_dir = tmp_path / "out"

    script = REPO_ROOT / "frontend/scripts/cleanup/find-unreachable-modules.mjs"
    result = subprocess.run(
        ["node", str(script), "--output-dir", str(out_dir)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "orphanModule.ts" in result.stderr


def test_frontend_eslint_enforces_no_explicit_any_as_error() -> None:
    eslint_cfg = (REPO_ROOT / "frontend/eslint.config.js").read_text(encoding="utf-8")
    assert '"@typescript-eslint/no-explicit-any": "error"' in eslint_cfg
    assert '"@typescript-eslint/no-explicit-any": "warn"' not in eslint_cfg


# ---------------------------------------------------------------------------
# C-A8-06: Dead backend modules removed
# ---------------------------------------------------------------------------


def test_dead_backend_modules_and_legacy_get_current_user_removed() -> None:
    for rel in (
        "backend/app/core/query_filters.py",
        "backend/app/api/v1/endpoints/approvals/_delete_authorization.py",
        "backend/app/services/_deadline_execution/lifecycle.py",
        "backend/app/services/_issue_workflow/lifecycle.py",
    ):
        assert not (REPO_ROOT / rel).exists(), f"Dead module should have been removed: {rel}"

    assert not hasattr(security, "get_current_user")


# ---------------------------------------------------------------------------
# C-A8-07 & C-A8-08: Architecture ratchets
# ---------------------------------------------------------------------------


def test_commit_allowlist_and_undeclared_package_ratchets_are_active() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import (
        load_undeclared_package_ratchets,
        undeclared_leaf_import_violations,
    )
    from tests.backend.pytest.architecture._registry_policy import load_exception_registry

    allowlist = load_exception_registry(
        REPO_ROOT / "tests/backend/pytest/architecture/_service_commit_boundary_allowlist.toml",
        decision="ADR-002",
        entries_key="allow",
    )
    files = {entry["file"] for entry in allowlist["allow"]}
    assert "backend/app/services/ad_deprovision_service.py" not in files
    assert "backend/app/core/scheduler_jobs.py" not in files
    assert "backend/app/core/scheduler_ownership.py" in files
    assert "backend/app/core/scheduler_tracking.py" in files

    ratchets = load_undeclared_package_ratchets()
    assert len(ratchets) == 11
    assert undeclared_leaf_import_violations(REPO_ROOT, ratchets) == []


# ---------------------------------------------------------------------------
# C-A8-09: Deduplicated _governed_mutations helpers
# ---------------------------------------------------------------------------


def test_governed_mutations_shared_helpers_behavior_and_uniqueness() -> None:
    valid_uuid = "12345678-1234-4123-8123-123456789abc"
    assert canonical_uuid4(valid_uuid)
    assert not canonical_uuid4(valid_uuid.upper())
    assert not canonical_uuid4("not-a-uuid")
    assert not canonical_uuid4(123)

    assert is_positive_int(7)
    assert not is_positive_int(0)
    assert not is_positive_int(-1)
    assert not is_positive_int(True)
    assert parse_positive_int(7) == 7
    assert parse_positive_int(True) is None
    assert parse_positive_int(0) is None

    assert required_reason("  Audit justification  ") == "Audit justification"
    with pytest.raises(ValidationError) as exc_info:
        required_reason("   ")
    assert exc_info.value.code == "governed_mutation_reason_required"
    assert exc_info.value.status_code == 422

    pkg_root = REPO_ROOT / "backend/app/services/_governed_mutations"
    duplicate_defs: list[str] = []
    for path in sorted(pkg_root.glob("*.py")):
        if path.name == "_shared_helpers.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {
                "_canonical_uuid4",
                "_positive_int",
                "_is_positive_int",
                "_has_independent_approver",
                "_required_reason",
            }:
                duplicate_defs.append(f"{path.name}:{node.name}")
    assert duplicate_defs == []


@pytest.mark.asyncio
async def test_has_independent_approver_excludes_requester(
    db_session: AsyncSession,
    test_user_cro: User,
    test_user_risk_manager: User,
) -> None:
    assert await has_independent_approver(
        db_session,
        requester_id=test_user_risk_manager.id,
        roles=["cro", "risk_manager"],
    )
    assert not await has_independent_approver(
        db_session,
        requester_id=test_user_cro.id,
        roles=["cro"],
    )


# ---------------------------------------------------------------------------
# C-A8-10: Table-driven governed dispatch in approval_execution_service
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_execution_dispatch_table_and_no_dead_identity_fallback(
    db_session: AsyncSession,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (REPO_ROOT / "backend/app/services/approval_execution_service.py").read_text(encoding="utf-8")
    assert "governed_mutation_identity_invalid" not in source

    import app.services._governed_mutations as gm

    sentinel = object()
    called: list[tuple[str, int]] = []

    async def fake_approve(db, *, approval_id: int, current_user: User, resolution_notes: str):
        called.append(("approve", approval_id))
        return sentinel

    monkeypatch.setattr(gm, "governed_proposal_dispatch_kind", AsyncMock(return_value="fixed_vendor"))
    monkeypatch.setattr(gm, "approve_vendor_mutation", fake_approve)

    result = await approval_execution_service._dispatch_governed_mutation(
        db_session,
        approval_id=42,
        current_user=test_user_cro,
        action="approve",
        resolution_notes="ok",
    )
    assert result is sentinel
    assert called == [("approve", 42)]

    monkeypatch.setattr(gm, "governed_proposal_dispatch_kind", AsyncMock(return_value="unsupported"))
    with pytest.raises(ValidationError) as exc_info:
        await approval_execution_service._dispatch_governed_mutation(
            db_session,
            approval_id=42,
            current_user=test_user_cro,
            action="cancel",
        )
    assert exc_info.value.code == "governed_mutation_unsupported"

    monkeypatch.setattr(gm, "governed_proposal_dispatch_kind", AsyncMock(return_value="legacy"))
    assert (
        await approval_execution_service._dispatch_governed_mutation(
            db_session,
            approval_id=42,
            current_user=test_user_cro,
            action="reject",
            resolution_notes="no",
        )
        is None
    )


# ---------------------------------------------------------------------------
# C-A8-12 / C-A8-14 / C-A8-16: seed_all, RoleType, docs, workflow pin recorder
# ---------------------------------------------------------------------------


def test_seed_all_imports_cleanly_without_broken_seed_risks_or_test_domain() -> None:
    module = importlib.import_module("scripts.seed_all")
    assert callable(module.seed_all)
    source = (REPO_ROOT / "backend/scripts/seed_all.py").read_text(encoding="utf-8")
    assert "seed_database" in source
    assert "seed_demo" not in source
    assert "seed_risks" not in source
    assert "@riskhub.test" not in source


@pytest.mark.asyncio
async def test_seed_all_invokes_canonical_seed_database_and_populates_roles_and_risk_types(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db import seed as app_seed
    from scripts.seed_all import seed_all

    @asynccontextmanager
    async def _test_session_context(_settings):
        yield db_session

    monkeypatch.delenv("SEED_E2E_DATA", raising=False)
    monkeypatch.setattr(app_seed, "session_context", _test_session_context)

    await seed_all()

    role_names = set((await db_session.execute(select(Role.name))).scalars().all())
    expected_role_names = {str(role["name"]) for role in RBAC_ROLES}
    assert len(expected_role_names) == 13
    assert expected_role_names <= role_names

    risk_type_codes = set((await db_session.execute(select(RiskTypeConfig.code))).scalars().all())
    assert {"operational", "strategic"} <= risk_type_codes

    ict_param_keys = set(
        (await db_session.execute(select(GlobalConfig.key).where(GlobalConfig.category == "ict_register_parameters")))
        .scalars()
        .all()
    )
    assert ict_param_keys


def test_dead_role_type_privileged_roles_removed_and_docs_reconciled() -> None:
    assert not hasattr(RoleType, "privileged_roles")

    bl_doc = (REPO_ROOT / "docs/BUSINESS_LOGIC.md").read_text(encoding="utf-8")
    assert "`threats:write`" in bl_doc
    assert "`ict_committee:read`" in bl_doc
    assert "| CISO |" in bl_doc
    assert "| CEO / CFO / COO |" in bl_doc

    testing_doc = (REPO_ROOT / "docs/TESTING.md").read_text(encoding="utf-8")
    assert "not part of the protected PR path" not in testing_doc
    assert "Backend Quality" in testing_doc


def test_workflow_pin_validator_uses_realpath_sys_executable() -> None:
    source = (REPO_ROOT / "tests/backend/pytest/test_workflow_pin_validator.py").read_text(encoding="utf-8")
    assert "os.path.realpath(sys.executable)" in source
    assert "shutil.which('python3')" not in source
