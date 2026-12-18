"""Repository hygiene contracts for git-visible source and config files."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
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
REPO_CONTRACTS_TARGET = "quality-repo-contracts"
REPO_CONTRACTS_REQUIRED_TESTS = (
    "../tests/backend/pytest/test_repo_hygiene_contracts.py",
    "../tests/backend/pytest/test_additive_evidence_docs_validator.py",
    "../tests/backend/pytest/test_contributor_command_contract.py",
    "../tests/backend/pytest/test_dependabot_cooldown.py",
    "../tests/backend/pytest/test_workflow_pin_validator.py",
    "../tests/backend/pytest/test_frontend_container_security_contract.py",
    "../tests/backend/pytest/test_tooling_security.py",
)
EXPECTED_REPO_CONTRACTS_RECIPE = (
    "bash -n scripts/install.sh scripts/compose.sh scripts/dev.sh scripts/deploy.sh",
    "python3 -m py_compile backend/scripts/migrate_controls.py backend/scripts/migrate_kris.py"
    " backend/scripts/migrate_risks.py backend/scripts/seed_users.py backend/scripts/seed_demo.py",
    'python3 scripts/security/validate_authz_capability_contract.py --base-ref="$$AUTHZ_CONTRACT_BASE_REF"',
    'python3 scripts/quality/validate_additive_evidence_docs.py --base-ref="$$AUTHZ_CONTRACT_BASE_REF"',
    "cd backend && $(BACKEND_PYTHON) -m pytest -q " + " ".join(REPO_CONTRACTS_REQUIRED_TESTS),
)
# Special targets that change how a failing recipe line is reported.
_ERROR_MASKING_SPECIAL_TARGETS = (".IGNORE", ".ONESHELL", ".POSIX")
# Variables whose value must be the Makefile's own `NAME ?= ...` default.
_DEFAULTED_VARIABLES = ("AUTHZ_CONTRACT_BASE_REF", "BACKEND_PYTHON")
_BUILTIN_DEFAULTS = {"SHELL": "/bin/sh", ".SHELLFLAGS": "-c"}
_MAKE_ENVIRONMENT_VARIABLES = ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "BACKEND_PYTHON")


def _make_database(makefile: Path) -> subprocess.CompletedProcess[str]:
    """GNU make's own view of the target: `-p` prints the database, `-q` runs nothing.

    The environment is clean (as in CI, where no make variable is set), so what is
    printed comes from the Makefile alone.
    """
    make = shutil.which("make")
    assert make is not None, "GNU make is required to read the effective recipe"
    return subprocess.run(
        [make, "-f", str(makefile), "-pq", REPO_CONTRACTS_TARGET],
        cwd=REPO_ROOT,
        env={"PATH": os.environ["PATH"], "LC_ALL": "C"},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _database_variables(section: str) -> dict[str, tuple[str, str]]:
    """Map each variable to (origin comment, value) from the `# Variables` section."""
    variables: dict[str, tuple[str, str]] = {}
    origin = ""
    for line in section.splitlines():
        if line.startswith("# "):
            origin = line
            continue
        match = re.fullmatch(r"(\S+) :?= ?(.*)", line)
        if match is not None:
            variables[match.group(1)] = (origin, match.group(2))
    return variables


def _repo_contracts_target_problems(makefile: Path) -> list[str]:
    """Everything in make's effective view that lets the target pass on a failure."""
    result = _make_database(makefile)
    problems: list[str] = []
    if result.returncode not in (0, 1) or result.stderr.strip():
        problems.append(f"make -pq exited {result.returncode}: {result.stderr.strip()}")
    database = result.stdout
    if "\n# Files\n" not in database or "\n# Variables\n" not in database:
        return [*problems, "make printed no database"]
    variables_section = database.split("\n# Variables\n", 1)[1].split("\n# Files\n", 1)[0]
    files_section = database.split("\n# Files\n", 1)[1].split("\n# VPATH Search Paths", 1)[0]
    if "# No pattern-specific variable values." not in variables_section:
        problems.append("pattern-specific variables are defined")

    makefile_lines = makefile.read_text(encoding="utf-8").splitlines()
    variables = _database_variables(variables_section)
    flags = variables.get("MAKEFLAGS", ("", ""))[1].split(" -- ", 1)[0].split()
    letters = flags[0] if flags and not flags[0].startswith("-") else ""
    if set(letters) & {"i", "k"} or set(flags) & {"-i", "-k", "--ignore-errors", "--keep-going"}:
        problems.append(f"MAKEFLAGS ignores errors or keeps going: {flags}")
    for name, value in _BUILTIN_DEFAULTS.items():
        if variables.get(name) != ("# default", value):
            problems.append(f"{name} is not make's default {value!r}: {variables.get(name)}")
    for name in _DEFAULTED_VARIABLES:
        origin, value = variables.get(name, ("", ""))
        defined_at = re.fullmatch(r"# makefile \(from '(.+)', line (\d+)\)", origin)
        if defined_at is None or Path(defined_at.group(1)) != makefile:
            problems.append(f"{name} is not defined by the Makefile itself: {origin!r}")
            continue
        if makefile_lines[int(defined_at.group(2)) - 1] != f"{name} ?= {value}":
            problems.append(f"{name} is not the Makefile's `{name} ?= ...` default")

    for line in files_section.splitlines():
        if line.split(":", 1)[0] in _ERROR_MASKING_SPECIAL_TARGETS and ":" in line:
            problems.append(f"special target changes error handling: {line!r}")
    target_lines = [
        line
        for line in files_section.splitlines()
        if line.split(":", 1)[0] == REPO_CONTRACTS_TARGET and ":" in line
    ]
    rules = [line for line in target_lines if line == f"{REPO_CONTRACTS_TARGET}:"]
    others = [
        line
        for line in target_lines
        if line != f"{REPO_CONTRACTS_TARGET}:"
        and not re.fullmatch(rf"{REPO_CONTRACTS_TARGET}: \.SHELLSTATUS := \d+", line)
    ]
    if len(rules) != 1 or others:
        problems.append(f"expected one plain rule and no target-specific values: {target_lines}")
        return problems
    entry = files_section.split(f"\n{REPO_CONTRACTS_TARGET}:\n", 1)[1].split("\n\n", 1)[0]
    if "#  Phony target (prerequisite of .PHONY)." not in entry:
        problems.append(f"{REPO_CONTRACTS_TARGET} is not phony, so a file of that name skips it")
    recipe = tuple(line[1:] for line in entry.splitlines() if line.startswith("\t"))
    if recipe != EXPECTED_REPO_CONTRACTS_RECIPE:
        problems.append(f"effective recipe differs: {recipe}")
    return problems


LINT_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "lint.yml"
REPO_CONTRACT_STEP_NAME = "Repo artifact + script syntax contracts"
REQUIRE_FRONTEND_UNIT_TESTS_STEP_NAME = "Require Frontend Unit Tests"
EXPECTED_LINT_JOB_IF = (
    "${{ !cancelled() || needs.frontend-unit-tests.result != 'success' }}"
)
EXPECTED_REQUIRE_FRONTEND_UNIT_TESTS_STEP_IF = (
    "${{ always() && needs.frontend-unit-tests.result != 'success' }}"
)
# The lint step that runs the target, pinned by the SHA-256 of its exact run text the
# way the Grype steps are, so `|| true`, a trap, a dropped `set -e` or any other rewrite
# fails. Recompute it when the step changes on purpose.
EXPECTED_REPO_CONTRACT_STEP_RUN_SHA256 = (
    "8a51ade676debf2716e6782dfdd297e423110c37634451fa5a76be024df9d4aa"
)
REPO_CONTRACT_STEP_ENV = {"PR_BASE_REF", "PUSH_BEFORE_SHA", "DISPATCH_BASE_REF"}


def _lint_repo_contract_step_problems(lint_text: str) -> list[str]:
    """Everything in lint.yml that lets the required step pass when the target fails."""
    workflow = yaml.safe_load(lint_text)
    job = workflow["jobs"]["lint"]
    problems: list[str] = []
    ci_contract = json.loads(
        (REPO_ROOT / "docs" / "development" / "ci-gate-contract.json").read_text(
            encoding="utf-8"
        )
    )
    if job.get("name") not in ci_contract["required_on_protected_main"]:
        problems.append(f"lint job {job.get('name')!r} is not a required check")
    for scope_name, scope in (("workflow", workflow), ("lint job", job)):
        if "defaults" in scope:
            problems.append(f"{scope_name} sets run defaults")
        if set(scope.get("env") or {}) & set(_MAKE_ENVIRONMENT_VARIABLES):
            problems.append(f"{scope_name} env sets a make variable: {scope.get('env')}")
    if "continue-on-error" in job:
        problems.append("lint job sets continue-on-error")
    job_if = job.get("if")
    if job_if is not None and job_if != EXPECTED_LINT_JOB_IF:
        problems.append(f"lint job sets unsafe if: {job_if!r}")
    if job.get("needs") and job_if != EXPECTED_LINT_JOB_IF:
        problems.append(f"lint job with needs must set if: {EXPECTED_LINT_JOB_IF}")
    require_steps = [
        step
        for step in job["steps"]
        if step.get("name") == REQUIRE_FRONTEND_UNIT_TESTS_STEP_NAME
    ]
    if len(require_steps) != 1:
        problems.append(
            f"expected one {REQUIRE_FRONTEND_UNIT_TESTS_STEP_NAME!r} step, "
            f"found {len(require_steps)}"
        )
    else:
        (require_step,) = require_steps
        if "continue-on-error" in require_step:
            problems.append(
                f"{REQUIRE_FRONTEND_UNIT_TESTS_STEP_NAME!r} step sets continue-on-error"
            )
        if require_step.get("if") != EXPECTED_REQUIRE_FRONTEND_UNIT_TESTS_STEP_IF:
            problems.append(
                f"{REQUIRE_FRONTEND_UNIT_TESTS_STEP_NAME!r} step sets unsafe if: "
                f"{require_step.get('if')!r}"
            )
    steps = [step for step in job["steps"] if step.get("name") == REPO_CONTRACT_STEP_NAME]
    if len(steps) != 1:
        return [*problems, f"expected one {REPO_CONTRACT_STEP_NAME!r} step, found {len(steps)}"]
    (step,) = steps
    if set(step) != {"name", "env", "run"}:
        problems.append(f"step keys must be exactly env, name, run: {sorted(step)}")
    if set(step.get("env") or {}) != REPO_CONTRACT_STEP_ENV:
        problems.append(f"step env must be exactly {sorted(REPO_CONTRACT_STEP_ENV)}")
    run = str(step.get("run", ""))
    if hashlib.sha256(run.encode("utf-8")).hexdigest() != EXPECTED_REPO_CONTRACT_STEP_RUN_SHA256:
        problems.append("step run text differs from the reviewed text")
    return problems


def test_required_repo_contracts_target_runs_the_ci_contract_tests() -> None:
    assert _repo_contracts_target_problems(REPO_ROOT / "scripts" / "Makefile") == []
    assert _lint_repo_contract_step_problems(LINT_WORKFLOW.read_text(encoding="utf-8")) == []
    run = next(
        str(step["run"])
        for step in yaml.safe_load(LINT_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["lint"]["steps"]
        if step.get("name") == REPO_CONTRACT_STEP_NAME
    )
    # What the pinned text does: fail on any error, then run the target as the last command.
    assert run.startswith("set -euo pipefail\n")
    assert run.endswith(
        'AUTHZ_CONTRACT_BASE_REF="$AUTHZ_CONTRACT_BASE_REF" make -f scripts/Makefile'
        " quality-repo-contracts | tee lint-repo-contracts.log\n"
    )


_STEP_RUN_HEAD = "        run: |\n          set -euo pipefail\n          AUTHZ_CONTRACT_BASE_REF=HEAD\n"
_STEP_HEADER = f"      - name: {REPO_CONTRACT_STEP_NAME}\n"
_REQUIRE_STEP_HEADER = f"      - name: {REQUIRE_FRONTEND_UNIT_TESTS_STEP_NAME}\n"
_LINT_WORKFLOW_SEEDS = {
    "or-true": (
        "quality-repo-contracts | tee lint-repo-contracts.log",
        "quality-repo-contracts || true | tee lint-repo-contracts.log",
    ),
    "step-continue-on-error": (_STEP_HEADER, _STEP_HEADER + "        continue-on-error: true\n"),
    "step-if": (_STEP_HEADER, _STEP_HEADER + "        if: ${{ false }}\n"),
    "job-continue-on-error": (
        "    name: Frontend + Repo Contracts\n",
        "    name: Frontend + Repo Contracts\n    continue-on-error: true\n",
    ),
    "job-if-skip": (
        f"    if: {EXPECTED_LINT_JOB_IF}\n",
        "    if: ${{ false }}\n",
    ),
    "job-if-plain-not-cancelled": (
        f"    if: {EXPECTED_LINT_JOB_IF}\n",
        "    if: ${{ !cancelled() }}\n",
    ),
    "job-if-dropped-with-needs": (
        f"    if: {EXPECTED_LINT_JOB_IF}\n",
        "",
    ),
    "require-frontend-step-if-missing-always": (
        f"        if: {EXPECTED_REQUIRE_FRONTEND_UNIT_TESTS_STEP_IF}\n",
        "        if: needs.frontend-unit-tests.result != 'success'\n",
    ),
    "require-frontend-step-if-dropped": (
        f"        if: {EXPECTED_REQUIRE_FRONTEND_UNIT_TESTS_STEP_IF}\n",
        "",
    ),
    "require-frontend-step-continue-on-error": (
        _REQUIRE_STEP_HEADER,
        _REQUIRE_STEP_HEADER + "        continue-on-error: true\n",
    ),
    "job-shell-default": (
        "    name: Frontend + Repo Contracts\n",
        "    name: Frontend + Repo Contracts\n    defaults:\n      run:\n        shell: bash {0}\n",
    ),
    "exit-trap": (_STEP_RUN_HEAD, _STEP_RUN_HEAD.replace("pipefail\n", "pipefail\n          trap 'exit 0' EXIT\n")),
    "no-errexit": (_STEP_RUN_HEAD, _STEP_RUN_HEAD.replace("set -euo pipefail", "set -uo pipefail")),
    "step-makeflags": (
        "          DISPATCH_BASE_REF: ${{ inputs.base_ref || 'main' }}\n",
        "          DISPATCH_BASE_REF: ${{ inputs.base_ref || 'main' }}\n          MAKEFLAGS: -i\n",
    ),
}


@pytest.mark.parametrize("seed", sorted(_LINT_WORKFLOW_SEEDS))
def test_lint_repo_contract_step_check_rejects_seeded_bypasses(seed: str) -> None:
    old, new = _LINT_WORKFLOW_SEEDS[seed]
    lint_text = LINT_WORKFLOW.read_text(encoding="utf-8")
    assert lint_text.count(old) == 1, old
    assert _lint_repo_contract_step_problems(lint_text.replace(old, new)) != []


_QRC_PYTEST = (
    "\tcd backend && $(BACKEND_PYTHON) -m pytest -q ../tests/backend/pytest/test_repo_hygiene_contracts.py"
)
_COOLDOWN_TEST = "../tests/backend/pytest/test_dependabot_cooldown.py"
_REPO_CONTRACTS_SEEDS: dict[str, tuple[str, str] | str] = {
    # Appended Makefile text: GNU make constructs that made the target exit 0 on a
    # seeded failure while the first rule's text still looked right.
    "second-rule": "\nquality-repo-contracts:\n\ttrue\n",
    "ignore-special": "\n.IGNORE: quality-repo-contracts\n",
    "makeflags-ignore-errors": "\nMAKEFLAGS += -i\n",
    "makeflags-keep-going": "\nMAKEFLAGS += --keep-going\n",
    "target-specific-python": "\nquality-repo-contracts: BACKEND_PYTHON = true\n",
    "pattern-specific-python": "\nquality-%: BACKEND_PYTHON = true\n",
    "override-python": "\noverride BACKEND_PYTHON = true\n",
    "fixed-authz-base": "\nAUTHZ_CONTRACT_BASE_REF = HEAD\n",
    "oneshell": "\n.ONESHELL:\n",
    "posix": "\n.POSIX:\n",
    "shell-true": "\nSHELL := /bin/true\n",
    "shellflags": "\n.SHELLFLAGS := -c true\n",
    "extra-prerequisite": "\nquality-repo-contracts: help\n",
    # Replacements in the Makefile text.
    "not-phony": (" quality-repo-contracts readme-coverage", " readme-coverage"),
    "or-true": (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST} || true"),
    "ignore-errors-prefix": (_QRC_PYTEST, _QRC_PYTEST.replace("\tcd", "\t-cd", 1)),
    "silent-ignore-errors-prefix": (_QRC_PYTEST, _QRC_PYTEST.replace("\tcd", "\t@-cd", 1)),
    "keyword-filter": (_QRC_PYTEST, _QRC_PYTEST.replace(" -q ", " -q -k 'not stale' ")),
    "deselect": (
        f" {_COOLDOWN_TEST}",
        f" {_COOLDOWN_TEST} --deselect ../tests/backend/pytest/test_contributor_command_contract.py"
        "::test_validator_rejects_a_stale_release_workflow_blob",
    ),
    "narrowed-to-one-node": (
        " ../tests/backend/pytest/test_workflow_pin_validator.py",
        " ../tests/backend/pytest/test_workflow_pin_validator.py"
        "::test_grype_lanes_log_every_match_and_write_the_json_report",
    ),
    "command-separator": (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST}; true"),
    "pipe": (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST} | tee /dev/null"),
    "ignore-errors-on-validator": (
        "\tpython3 scripts/security/validate_authz_capability_contract.py",
        "\t-python3 scripts/security/validate_authz_capability_contract.py",
    ),
    "dropped-hygiene-guard": (f"-q {REPO_CONTRACTS_REQUIRED_TESTS[0]}", "-q"),
    **{
        f"dropped-{Path(required).stem}": (f" {required}", "")
        for required in REPO_CONTRACTS_REQUIRED_TESTS[1:]
    },
}


@pytest.mark.parametrize("seed", sorted(_REPO_CONTRACTS_SEEDS))
def test_repo_contracts_target_check_rejects_seeded_bypasses(tmp_path: Path, seed: str) -> None:
    makefile_text = (REPO_ROOT / "scripts" / "Makefile").read_text(encoding="utf-8")
    mutation = _REPO_CONTRACTS_SEEDS[seed]
    if isinstance(mutation, str):
        mutated = makefile_text + mutation
    else:
        old, new = mutation
        assert makefile_text.count(old) == 1, old
        mutated = makefile_text.replace(old, new)
    makefile = tmp_path / "Makefile"
    makefile.write_text(mutated, encoding="utf-8")
    assert _repo_contracts_target_problems(makefile) != []
