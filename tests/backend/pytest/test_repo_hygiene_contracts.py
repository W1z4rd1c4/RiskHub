"""Repository hygiene contracts for git-visible source and config files."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]


def _run_git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _describe_result(result: subprocess.CompletedProcess[str]) -> str:
    return f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"


def _tracked_files() -> list[str]:
    tracked = _run_git("ls-files")
    assert tracked.returncode == 0, _describe_result(tracked)
    return [line for line in tracked.stdout.splitlines() if line.strip() and (REPO_ROOT / line).exists()]


def _tracked_ignored_paths() -> list[str]:
    tracked = _run_git("ls-files", "-ci", "--exclude-standard")
    assert tracked.returncode == 0, _describe_result(tracked)
    return [line for line in tracked.stdout.splitlines() if line.strip() and (REPO_ROOT / line).exists()]


@pytest.mark.parametrize(
    "rel_path",
    [
        "scripts/deploy/lib/render.py",
        "scripts/prod/lib/common.sh",
        "frontend/src/lib/utils.ts",
        "backend/requirements-runtime.txt",
        "backend/security/pip-audit-allowlist.txt",
        "frontend/scripts/i18n/allowlist.json",
        "docs/reference/readme_coverage.json",
        "docs/quality/baseline/e402-app.txt",
    ],
)
def test_repo_owned_paths_are_not_ignored_and_are_tracked(rel_path: str) -> None:
    assert (REPO_ROOT / rel_path).exists(), rel_path

    ignored = _run_git("check-ignore", "-v", "--", rel_path)
    assert ignored.returncode == 1, _describe_result(ignored)

    tracked = _run_git("ls-files", "--error-unmatch", "--", rel_path)
    assert tracked.returncode == 0, _describe_result(tracked)


@pytest.mark.parametrize(
    "rel_path",
    [
        "backend/bandit-report.json",
        "tests/results/quality/frontend/cleanup-audit/unreachable.json",
        "scripts/runtime-artifacts/README.md",
    ],
)
def test_generated_local_outputs_remain_ignored(rel_path: str) -> None:
    ignored = _run_git("check-ignore", "-v", "--", rel_path)
    assert ignored.returncode == 0, _describe_result(ignored)


def test_frontend_repo_root_generated_wrappers_are_not_tracked() -> None:
    tracked = _tracked_files()
    forbidden_prefixes = (
        "frontend/cleanup-audit/",
        "frontend/i18n-audit/",
        "frontend/quality-audit/",
    )

    leaked = [path for path in tracked if path.startswith(forbidden_prefixes) or path.startswith("frontend/ts-trace-")]
    assert leaked == [], f"unexpected tracked generated wrapper paths: {leaked}"


def test_repository_has_no_tracked_retired_artifact_surfaces() -> None:
    tracked = _tracked_files()
    forbidden_exact = {
        "docs/reference/file_list.txt",
        "scripts/tools/generate_pdf.py",
        "scripts/tools/generate_pdf.js",
        "frontend/generate_pdf.js",
    }
    forbidden_prefixes = ("frontend/public/docs/",)

    leaked = [
        path
        for path in tracked
        if path in forbidden_exact or (path.startswith(forbidden_prefixes) and path != "frontend/public/docs/README.md")
    ]
    assert leaked == [], f"unexpected tracked retired artifact paths: {leaked}"


def test_repository_has_no_tracked_ignored_paths() -> None:
    assert _tracked_ignored_paths() == []


def test_repository_has_no_tracked_dependency_tree_paths() -> None:
    tracked_dependency_paths = [
        rel_path for rel_path in _tracked_files() if "node_modules/" in rel_path or rel_path.endswith("/node_modules")
    ]
    assert tracked_dependency_paths == []


def test_repository_has_no_tracked_symlinked_dependency_trees() -> None:
    bad_symlinks: list[str] = []

    for rel_path in _tracked_files():
        abs_path = REPO_ROOT / rel_path
        if not abs_path.is_symlink():
            continue

        resolved = Path(os.path.realpath(abs_path))
        if "node_modules" in resolved.parts:
            if resolved.is_relative_to(REPO_ROOT):
                resolved_text = resolved.relative_to(REPO_ROOT).as_posix()
            else:
                resolved_text = str(resolved)
            bad_symlinks.append(f"{rel_path} -> {resolved_text}")

    assert bad_symlinks == []


def test_frontend_readme_is_not_the_stock_vite_template() -> None:
    text = (REPO_ROOT / "frontend" / "README.md").read_text(encoding="utf-8")

    assert "# RiskHub Frontend" in text
    assert "This template provides a minimal setup to get React working in Vite" not in text


@pytest.mark.parametrize(
    ("rel_path", "placeholder"),
    [
        ("backend/README.md", "Folder for `backend` implementation assets."),
        ("tests/README.md", "Folder for `tests` implementation assets."),
    ],
)
def test_top_level_readmes_are_curated(rel_path: str, placeholder: str) -> None:
    text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")

    assert "RiskHub" in text
    assert placeholder not in text


# The required "Frontend + Repo Contracts" check runs `make -f scripts/Makefile
# quality-repo-contracts`. These test files must run there, whole and with failures
# reported, so a stale ci-gate-contract git_blob_sha, a shortened Dependabot cooldown, a
# workflow that interpolates untrusted data into a shell, or a Grype lane that hides
# its matches fails a required check. They need no database. This guard lives in one
# of those files, so the target itself reports a file dropped from it; dropping this
# file is still caught when the backend suite runs it.
REPO_CONTRACTS_REQUIRED_TESTS = (
    "../tests/backend/pytest/test_repo_hygiene_contracts.py",
    "../tests/backend/pytest/test_additive_evidence_docs_validator.py",
    "../tests/backend/pytest/test_contributor_command_contract.py",
    "../tests/backend/pytest/test_dependabot_cooldown.py",
    "../tests/backend/pytest/test_workflow_pin_validator.py",
)
_REPO_CONTRACTS_PYTEST_PREFIX = "cd backend && $(BACKEND_PYTHON) -m pytest -q"
_REPO_CONTRACTS_TEST_FILE = re.compile(r"\.\./tests/backend/pytest/test_[a-z0-9_]+\.py")


def _repo_contracts_pytest_problems(makefile_text: str) -> list[str]:
    """Problems that would let the target pass without running every listed test.

    The pytest recipe line must be exactly the prefix followed by whole test files,
    so a selection option (`-k`, `--deselect`, a `::` node id), a shell operator
    (`|| true`, `;`, `|`) or any other token is refused, and no recipe line of the
    target may start with make's ignore-errors prefix `-`.
    """
    target = re.search(
        r"^quality-repo-contracts:\n((?:\t.*\n)+)", makefile_text, re.MULTILINE
    )
    if target is None:
        return ["scripts/Makefile has no quality-repo-contracts target"]
    lines = [line[1:] for line in target.group(1).splitlines()]
    problems = [
        f"recipe line ignores errors: {line!r}"
        for line in lines
        if "-" in line[: len(line) - len(line.lstrip("@+-"))]
    ]
    pytest_lines = [line.lstrip("@+-") for line in lines if "pytest" in line]
    if len(pytest_lines) != 1:
        return [*problems, f"expected one pytest recipe line, found {len(pytest_lines)}"]
    (pytest_line,) = pytest_lines
    if not pytest_line.startswith(_REPO_CONTRACTS_PYTEST_PREFIX + " "):
        return [*problems, f"pytest recipe line has another form: {pytest_line!r}"]
    tokens = pytest_line[len(_REPO_CONTRACTS_PYTEST_PREFIX) :].split()
    extra = [token for token in tokens if not _REPO_CONTRACTS_TEST_FILE.fullmatch(token)]
    if extra:
        problems.append(f"pytest recipe line has more than test files: {extra}")
    for required in REPO_CONTRACTS_REQUIRED_TESTS:
        if tokens.count(required) != 1:
            problems.append(f"{required} runs {tokens.count(required)} times, not once")
    return problems


def test_required_repo_contracts_target_runs_the_ci_contract_tests() -> None:
    makefile = (REPO_ROOT / "scripts" / "Makefile").read_text(encoding="utf-8")
    assert _repo_contracts_pytest_problems(makefile) == []

    lint = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "lint.yml").read_text(encoding="utf-8")
    )
    job = lint["jobs"]["lint"]
    ci_contract = json.loads(
        (REPO_ROOT / "docs" / "development" / "ci-gate-contract.json").read_text(
            encoding="utf-8"
        )
    )
    assert job["name"] in ci_contract["required_on_protected_main"]
    assert any(
        "make -f scripts/Makefile quality-repo-contracts" in str(step.get("run", ""))
        for step in job["steps"]
    )


_QRC_PYTEST = (
    _REPO_CONTRACTS_PYTEST_PREFIX + " ../tests/backend/pytest/test_repo_hygiene_contracts.py"
)
_COOLDOWN_TEST = "../tests/backend/pytest/test_dependabot_cooldown.py"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (f"-q {REPO_CONTRACTS_REQUIRED_TESTS[0]}", "-q"),
        *[(f" {required}", "") for required in REPO_CONTRACTS_REQUIRED_TESTS[1:]],
        (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST} || true"),
        (f"\t{_QRC_PYTEST}", f"\t-{_QRC_PYTEST}"),
        (f"\t{_QRC_PYTEST}", f"\t@-{_QRC_PYTEST}"),
        (_QRC_PYTEST, _QRC_PYTEST.replace(" -q ", " -q -k 'not stale' ")),
        (_QRC_PYTEST, _QRC_PYTEST.replace(" -q ", " -q -k'not stale' ")),
        (
            f" {_COOLDOWN_TEST}",
            f" {_COOLDOWN_TEST} --deselect"
            " ../tests/backend/pytest/test_contributor_command_contract.py"
            "::test_validator_rejects_a_stale_release_workflow_blob",
        ),
        (
            " ../tests/backend/pytest/test_workflow_pin_validator.py",
            " ../tests/backend/pytest/test_workflow_pin_validator.py"
            "::test_grype_lanes_log_every_match_and_write_the_json_report",
        ),
        (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST}; true"),
        (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST} | tee /dev/null"),
        (
            "\tpython3 scripts/security/validate_authz_capability_contract.py",
            "\t-python3 scripts/security/validate_authz_capability_contract.py",
        ),
    ],
    ids=[
        *[f"dropped-{Path(required).stem}" for required in REPO_CONTRACTS_REQUIRED_TESTS],
        "or-true",
        "ignore-errors-prefix",
        "silent-ignore-errors-prefix",
        "keyword-filter",
        "attached-keyword-filter",
        "deselect",
        "narrowed-to-one-node",
        "command-separator",
        "pipe",
        "ignore-errors-on-validator",
    ],
)
def test_repo_contracts_target_check_rejects_seeded_bypasses(old: str, new: str) -> None:
    makefile = (REPO_ROOT / "scripts" / "Makefile").read_text(encoding="utf-8")
    assert makefile.count(old) == 1
    assert _repo_contracts_pytest_problems(makefile.replace(old, new)) != []
