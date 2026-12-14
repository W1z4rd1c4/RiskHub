"""The pre-commit hooks run the same tool versions and thresholds as the repository gates.

The ruff-pre-commit ``rev`` is checked against the dev lock's Ruff pin by
``test_dependency_baseline_docs.py``; this module checks the Ruff hook command
and every other hook.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PRE_COMMIT_CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
DEV_CONSTRAINTS = REPO_ROOT / "backend/requirements-dev-constraints.txt"
# The Gitleaks hook rev must equal the tag of the pinned Gitleaks image the prod-readiness
# audit scans with (GITLEAKS_IMAGE, p4_gitleaks_scan). The Security workflow's
# gitleaks-action chooses its own scanner version, which this repository does not pin.
GITLEAKS_PIN_SOURCE = REPO_ROOT / "scripts/security/prod_readiness_audit/phases.py"
LINT_WORKFLOW = REPO_ROOT / ".github/workflows/lint.yml"
CI_RUFF_COMMAND = "ruff check --config ruff.toml app ../tests/backend/pytest scripts"

RUFF_REPO = "https://github.com/astral-sh/ruff-pre-commit"
BANDIT_REPO = "https://github.com/PyCQA/bandit"
GITLEAKS_REPO = "https://github.com/gitleaks/gitleaks"


def _pin(constraints: str, package: str) -> str:
    match = re.search(rf"^{re.escape(package)}==([^\s;]+)", constraints, re.MULTILINE)
    assert match is not None, f"{package} has no exact pin in the dev constraints"
    return match.group(1)


def _gitleaks_pin(source: str) -> str:
    match = re.search(r'GITLEAKS_IMAGE = "zricethezav/gitleaks:v([0-9.]+)@sha256:', source)
    assert match is not None, "the Gitleaks image pin is missing"
    return match.group(1)


def _alignment_errors(config_text: str, constraints: str, gitleaks_source: str) -> list[str]:
    repos = {repo["repo"]: repo for repo in yaml.safe_load(config_text)["repos"]}
    errors: list[str] = []
    for hook in repos.get(RUFF_REPO, {}).get("hooks", []):
        if f"cd backend && exec {CI_RUFF_COMMAND} " not in hook.get("entry", "") or hook.get("pass_filenames", True):
            errors.append(f"ruff hook {hook.get('name', hook['id'])!r} does not run the Backend Quality command")
    expected_revs = {
        BANDIT_REPO: _pin(constraints, "bandit"),
        GITLEAKS_REPO: f"v{_gitleaks_pin(gitleaks_source)}",
    }
    for url, expected in expected_revs.items():
        actual = repos.get(url, {}).get("rev")
        if actual != expected:
            errors.append(f"{url} rev {actual!r} != {expected!r}")
    hook_ids = {hook["id"] for repo in repos.values() for hook in repo["hooks"]}
    for contradicting in ("black", "trailing-whitespace", "end-of-file-fixer"):
        if contradicting in hook_ids:
            errors.append(f"hook {contradicting!r} contradicts the repository tooling")
    bandit_args = [arg for hook in repos.get(BANDIT_REPO, {}).get("hooks", []) for arg in hook.get("args", [])]
    if "--severity-level" not in bandit_args or bandit_args[bandit_args.index("--severity-level") + 1] != "high":
        errors.append("bandit hook does not gate on high severity like the Security workflow")
    return errors


def _backend_commands(workflow_text: str) -> list[str]:
    """Commands that a workflow step runs from backend/ (working-directory or a `cd backend` line)."""
    commands: list[str] = []
    for job in (yaml.safe_load(workflow_text).get("jobs") or {}).values():
        job_cwd = ((job.get("defaults") or {}).get("run") or {}).get("working-directory")
        for step in job.get("steps") or []:
            cwd = step.get("working-directory", job_cwd)
            for line in str(step.get("run", "")).splitlines():
                line = line.strip()
                if line.startswith("cd "):
                    cwd = line[3:].strip()
                elif line and cwd == "backend":
                    # A " | tee" pipe keeps the exit status under pipefail; "||" would
                    # swallow it, so such a line is kept whole and never matches.
                    commands.append(line if "||" in line else line.split(" | ", 1)[0].strip())
    return commands


def _repository_inputs() -> tuple[str, str, str]:
    return (
        PRE_COMMIT_CONFIG.read_text(encoding="utf-8"),
        DEV_CONSTRAINTS.read_text(encoding="utf-8"),
        GITLEAKS_PIN_SOURCE.read_text(encoding="utf-8"),
    )


def test_pre_commit_hooks_match_repository_tool_pins_and_thresholds():
    assert _alignment_errors(*_repository_inputs()) == []
    # The ruff hooks run CI_RUFF_COMMAND from backend/; Backend Quality must run the same.
    assert CI_RUFF_COMMAND in _backend_commands(LINT_WORKFLOW.read_text(encoding="utf-8"))


WORKFLOW_SAMPLE = """
jobs:
  backend-quality:
    steps:
      - name: Backend Ruff gate
        run: |
          set -euo pipefail
          cd backend
          ruff check --config ruff.toml app ../tests/backend/pytest scripts | tee ../lint.log
"""
WORKING_DIRECTORY_SAMPLE = WORKFLOW_SAMPLE.replace("          cd backend\n", "").replace(
    "        run: |", "        working-directory: backend\n        run: |"
)


@pytest.mark.parametrize(
    ("workflow", "found"),
    [
        (WORKFLOW_SAMPLE, True),
        (WORKING_DIRECTORY_SAMPLE, True),
        (WORKFLOW_SAMPLE.replace("          cd backend\n", ""), False),
        (WORKFLOW_SAMPLE.replace("cd backend", "cd frontend"), False),
        (WORKFLOW_SAMPLE.replace("app ../tests/backend/pytest scripts", "app"), False),
        (WORKFLOW_SAMPLE.replace(" | tee ../lint.log", " || true"), False),
        (WORKFLOW_SAMPLE.replace(" | tee ../lint.log", " | tee ../lint.log || true"), False),
    ],
)
def test_backend_ruff_command_is_found_only_when_run_from_backend(workflow: str, found: bool):
    assert (CI_RUFF_COMMAND in _backend_commands(workflow)) is found


@pytest.mark.parametrize(
    ("old", "new", "expected_error"),
    [
        ("rev: 1.9.4", "rev: 1.7.8", BANDIT_REPO),
        ("rev: v8.24.3", "rev: v8.18.2", GITLEAKS_REPO),
        ('"--severity-level", "high"', '"--severity-level", "low"', "high severity"),
        (
            "  # Python linting",
            "  - repo: https://github.com/psf/black\n    rev: 24.4.2\n    hooks:\n      - id: black\n\n"
            "  # Python linting",
            "'black'",
        ),
        (
            "app ../tests/backend/pytest scripts \"$@\"' --\n        args: [--fix]",
            "app \"$@\"' --\n        args: [--fix]",
            "manual",
        ),
        ("\"$@\"' --\n        pass_filenames: false\n", "\"$@\"' --\n", "'ruff-check'"),
        ("      - id: check-yaml", "      - id: trailing-whitespace\n      - id: check-yaml", "'trailing-whitespace'"),
    ],
)
def test_seeded_pre_commit_drift_is_reported(old: str, new: str, expected_error: str):
    config_text, constraints, gitleaks_source = _repository_inputs()
    assert config_text.count(old) == 1, old
    errors = _alignment_errors(config_text.replace(old, new), constraints, gitleaks_source)
    assert any(expected_error in error for error in errors), errors


def test_seeded_tool_pin_bump_without_pre_commit_bump_is_reported():
    config_text, constraints, gitleaks_source = _repository_inputs()
    bandit_pin = _pin(constraints, "bandit")
    bumped = constraints.replace(f"bandit=={bandit_pin}", "bandit==99.0.0")
    assert any(BANDIT_REPO in error for error in _alignment_errors(config_text, bumped, gitleaks_source))
