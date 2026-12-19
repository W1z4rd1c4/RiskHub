from __future__ import annotations

import ast
from pathlib import Path

import pytest

from ._registry_policy import load_exception_registry

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
SERVICES_ROOT = REPO_ROOT / "backend/app/services"
CORE_ROOT = REPO_ROOT / "backend/app/core"
APPROVAL_HELPERS = CORE_ROOT / "approval_helpers.py"
ALLOWLIST = Path(__file__).with_name("_service_commit_boundary_allowlist.toml")


def _allowed_files() -> set[str]:
    data = load_exception_registry(ALLOWLIST, decision="ADR-002", entries_key="allow")
    files = [entry["file"] for entry in data["allow"]]
    assert len(files) == len(set(files)), f"{ALLOWLIST}: duplicate allowlist file entry"
    return set(files)


def _is_commit_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr == "commit"
    )


def _commit_lines(source: str) -> list[int]:
    return [node.lineno for node in ast.walk(ast.parse(source)) if _is_commit_call(node)]


def _scanned_paths() -> list[Path]:
    return [
        *sorted(SERVICES_ROOT.rglob("*.py")),
        *sorted(CORE_ROOT.rglob("*.py")),
    ]


def test_service_raw_commits_are_allowlisted_or_use_boundary() -> None:
    allowed = _allowed_files()
    offenders: list[str] = []
    observed_commit_files: set[str] = set()
    # Scan every backend/app/services and backend/app/core module so raw commits cannot hide in core helpers.
    for path in _scanned_paths():
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative == "backend/app/services/transaction_boundary.py":
            continue
        lines = _commit_lines(path.read_text())
        if lines:
            observed_commit_files.add(relative)
            if relative not in allowed:
                for line in lines:
                    offenders.append(f"{relative}:{line}")

    assert offenders == []
    stale = sorted(allowed - observed_commit_files)
    assert stale == [], f"Stale commit-boundary exemptions with 0 raw commits must be retired: {stale}"


def test_commit_ratchet_detects_seeded_core_escape(tmp_path, monkeypatch):
    core = tmp_path / "backend/app/core"
    core.mkdir(parents=True)
    helper = core / "approval_helpers.py"
    helper.write_text("async def intake(db):\n    await db.commit()\n")
    services = tmp_path / "backend/app/services"
    services.mkdir()
    empty_allowlist = tmp_path / "_allow.toml"
    empty_allowlist.write_text('schema_version = 1\nkind = "temporary_exceptions"\ndecision = "ADR-002"\nallow = []\n')
    monkeypatch.setitem(globals(), "REPO_ROOT", tmp_path)
    monkeypatch.setitem(globals(), "SERVICES_ROOT", services)
    monkeypatch.setitem(globals(), "CORE_ROOT", core)
    monkeypatch.setitem(globals(), "ALLOWLIST", empty_allowlist)
    with pytest.raises(AssertionError):
        test_service_raw_commits_are_allowlisted_or_use_boundary()


def test_commit_ratchet_detects_seeded_arbitrary_core_module_escape(tmp_path, monkeypatch):
    core = tmp_path / "backend/app/core"
    core.mkdir(parents=True)
    (core / "new_unlisted_core_helper.py").write_text("async def persist(db):\n    await db.commit()\n")
    services = tmp_path / "backend/app/services"
    services.mkdir()
    empty_allowlist = tmp_path / "_allow.toml"
    empty_allowlist.write_text('schema_version = 1\nkind = "temporary_exceptions"\ndecision = "ADR-002"\nallow = []\n')
    monkeypatch.setitem(globals(), "REPO_ROOT", tmp_path)
    monkeypatch.setitem(globals(), "SERVICES_ROOT", services)
    monkeypatch.setitem(globals(), "CORE_ROOT", core)
    monkeypatch.setitem(globals(), "ALLOWLIST", empty_allowlist)
    with pytest.raises(AssertionError):
        test_service_raw_commits_are_allowlisted_or_use_boundary()


def test_approval_core_helper_no_longer_owns_or_reexports_intake():
    source = APPROVAL_HELPERS.read_text()
    assert "create_approval_request_with_audit" not in source
    assert "app.services" not in source
    assert "build_approval_queued_response" in source
