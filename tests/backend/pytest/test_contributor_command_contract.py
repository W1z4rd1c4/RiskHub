from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
FACADE = REPO_ROOT / "scripts/riskhub.sh"
CI_CONTRACT = REPO_ROOT / "docs/development/ci-gate-contract.json"
CONTRACT_DOC = REPO_ROOT / "docs/development/CONTRIBUTOR_COMMANDS.md"
VALIDATOR = REPO_ROOT / "scripts/tools/validate_contributor_command_contract.py"
STARTUP_SMOKE = REPO_ROOT / ".github/workflows/startup-smoke.yml"
STARTUP_SMOKE_PR = REPO_ROOT / ".github/workflows/startup-smoke-pr.yml"
RELEASE_WORKFLOW = REPO_ROOT / ".github/workflows/release.yml"
PYTHON_DEV_LOCK_REFRESH = (
    REPO_ROOT / ".github/workflows/python-dev-lock-refresh.yml"
)
FRONTEND_CONTAINER_GATE_CONTRACT = (
    REPO_ROOT / ".github/workflows/frontend-container-gate-contract.yml"
)


def _ci_contract() -> dict:
    return json.loads(CI_CONTRACT.read_text(encoding="utf-8"))


def _validator_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "riskhub_contributor_contract_validator",
        VALIDATOR,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git_blob_sha(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def test_contributor_command_contract():
    subprocess.run(
        [sys.executable, str(VALIDATOR)],
        cwd=REPO_ROOT,
        check=True,
    )


def test_contributor_command_help_lists_stable_surface():
    result = subprocess.run(
        [str(FACADE), "help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    for command in (
        "setup",
        "dev",
        "lint",
        "test",
        "e2e",
        "release-check",
        "clean",
    ):
        assert command in result.stdout

    assert "Repair and start local development services" in result.stdout
    assert "Run the default backend regression contract" in result.stdout
    assert "Stop local dev/Compose" in result.stdout
    assert "keep backend/venv" in result.stdout
    assert "remove local containers, volumes, dependencies" not in result.stdout


def test_human_ci_map_covers_every_machine_mapped_workflow_job():
    payload = _ci_contract()
    documentation = CONTRACT_DOC.read_text(encoding="utf-8")

    job_keys = [
        (check["workflow"], check["job_id"])
        for check in payload["checks"]
    ]
    assert len(job_keys) == len(set(job_keys))
    for check in payload["checks"]:
        workflow_name = Path(check["workflow"]).name
        assert f"| `{check['job_name']}` | `{workflow_name}` |" in documentation


def test_ci_contract_includes_release_publication_workflow_and_blob_identity():
    payload = _ci_contract()

    assert payload["schema_version"] == 3
    release_contract = payload["workflow_contracts"][
        ".github/workflows/release.yml"
    ]
    assert release_contract["git_blob_sha"] == _git_blob_sha(RELEASE_WORKFLOW)

    release_jobs = {
        check["job_id"]
        for check in payload["checks"]
        if check["workflow"] == ".github/workflows/release.yml"
    }
    assert release_jobs == {
        "workflow-pin-validation",
        "prepare",
        "release-parity-gate",
        "docker-images",
        "linux-bundle",
        "verify-linux-bundle",
        "create-release",
    }
    for check in payload["checks"]:
        assert check["owner"].strip()
        assert check["purpose"].strip()
        assert check["runtime_budget"].strip()
        assert check["triage"].strip()


def test_docker_onboarding_required_context_has_one_pr_provider():
    module = _validator_module()
    providers = module._required_context_providers()

    assert providers["Docker Onboarding Smoke"] == [
        "startup-smoke-pr.yml:docker-onboarding-smoke"
    ]
    assert "pull_request:" not in STARTUP_SMOKE.read_text(encoding="utf-8")
    assert "pull_request:" in STARTUP_SMOKE_PR.read_text(encoding="utf-8")


def test_ci_contract_records_exact_branch_path_tag_and_schedule_filters():
    events = _ci_contract()["workflow_contracts"]

    assert events[".github/workflows/startup-smoke-pr.yml"]["events"] == {
        "pull_request": {"branches": ["main", "develop", "feat/identity-group-*"]},
    }
    assert events[".github/workflows/startup-smoke.yml"]["events"] == {
        "push": {"branches": ["main", "develop"]},
        "schedule": {"crons": ["45 2 * * *"]},
        "workflow_dispatch": {"inputs": []},
    }

    maintenance_pr = events[
        ".github/workflows/maintenance-governance.yml"
    ]["events"]["pull_request"]
    assert maintenance_pr["branches"] == ["main", "develop", "feat/identity-group-*"]
    assert maintenance_pr["paths"] == [
        "AGENTS.md",
        ".planning/**",
        "docs/**",
        "scripts/check_docs_contract.py",
        "scripts/quality/**",
        "scripts/tools/**",
        "frontend/scripts/**",
        "backend/mypy.ini",
        "backend/ruff.toml",
        ".github/workflows/**",
    ]

    assert events[".github/workflows/release.yml"]["events"] == {
        "push": {"tags": ["v*"]},
        "workflow_dispatch": {"inputs": ["version"]},
    }


def test_ci_contract_governs_python_dev_lock_refresh_workflow():
    payload = _ci_contract()
    workflow_name = ".github/workflows/python-dev-lock-refresh.yml"

    assert payload["workflow_contracts"][workflow_name]["events"] == {
        "schedule": {"crons": ["17 6 1 * *"]},
        "workflow_dispatch": {"inputs": []},
    }

    checks = [
        check for check in payload["checks"] if check["workflow"] == workflow_name
    ]
    assert len(checks) == 1
    assert checks[0]["job_id"] == "refresh"
    assert checks[0]["job_if_equals"] == "github.ref == 'refs/heads/main'"
    assert checks[0]["timeout_minutes"] == 20
    assert checks[0]["required_on_protected_main"] is False
    assert checks[0]["continue_on_error"] is False
    assert "only when resolver output changes" in checks[0]["purpose"]
    assert "RISKHUB_AUTOMATION_PR_TOKEN" in checks[0]["triage"]

    workflow = PYTHON_DEV_LOCK_REFRESH.read_text(encoding="utf-8")
    assert "RISKHUB_AUTOMATION_PR_TOKEN" in workflow
    assert "Open lock refresh pull request" in workflow
    assert "changed=false" in workflow


def test_ci_contract_governs_frontend_container_gate_contract_workflow():
    module = _validator_module()
    payload = _ci_contract()
    workflow_name = ".github/workflows/frontend-container-gate-contract.yml"
    relevant_paths = [
        ".github/workflows/frontend-container-gate-contract.yml",
        ".github/workflows/security.yml",
        "scripts/security/frontend_trivy_status.py",
        "scripts/security/validate_frontend_container_gate.py",
        "tests/backend/pytest/test_frontend_container_security_contract.py",
    ]

    assert workflow_name in module.GOVERNED_WORKFLOWS
    assert payload["workflow_contracts"][workflow_name]["events"] == {
        "pull_request": {
            "branches": ["main", "develop", "feat/identity-group-*"],
            "paths": relevant_paths,
        },
        "push": {
            "branches": ["main", "develop"],
            "paths": relevant_paths,
        },
        "workflow_dispatch": {"inputs": []},
    }

    checks = [
        check for check in payload["checks"] if check["workflow"] == workflow_name
    ]
    assert len(checks) == 1
    check = checks[0]
    assert check["job_id"] == "injected-finding-contract"
    assert check["job_name"] == "Frontend Container Injected Finding Contract"
    assert check["owner"] == "Security/Supply Chain"
    assert check["runtime_budget"] == "1-5 min"
    assert check["required_on_protected_main"] is False
    assert check["continue_on_error"] is False
    assert "injected qualifying CRITICAL" in check["purpose"]
    assert "frontend-container-injected-finding-evidence" in check["triage"]

    workflow = FRONTEND_CONTAINER_GATE_CONTRACT.read_text(encoding="utf-8")
    assert "frontend-container-injected-finding-evidence" in workflow


def test_job_condition_normalization_is_exact_not_substring_based():
    module = _validator_module()
    expected = "github.event_name == 'pull_request'"

    assert module._normalize_expression(f"${{{{ {expected} }}}}") == expected
    assert module._normalize_expression(f"{expected} && false") != expected


def test_contributor_command_rejects_unknown_command():
    result = subprocess.run(
        [str(FACADE), "unknown-command"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "Unknown RiskHub command" in result.stderr


def test_hosted_full_suite_workflows_record_the_manual_dispatch_lane():
    payload = _ci_contract()
    for basename in ("lint.yml", "backend-postgres.yml", "security.yml"):
        events = payload["workflow_contracts"][f".github/workflows/{basename}"]["events"]
        assert events["workflow_dispatch"] == {"inputs": ["base_ref"]}
    checks = {(Path(c["workflow"]).name, c["job_id"]): c for c in payload["checks"]}
    assert checks[("backend-postgres.yml", "sqlite-tests")]["runtime_budget"] == "55-95 min"
    assert checks[("security.yml", "security-headers")]["job_if_equals"] == (
        "github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch'"
    )
    assert checks[("lint.yml", "pr-merge-result-build")]["job_if_equals"] == (
        "github.event_name == 'pull_request'"
    )


def test_identity_stack_gates_preserve_push_and_blocking_semantics():
    payload = _ci_contract()
    for basename in ("lint.yml", "backend-postgres.yml", "e2e.yml", "security.yml"):
        events = payload["workflow_contracts"][f".github/workflows/{basename}"]["events"]
        assert events["pull_request"]["branches"] == ["main", "develop", "feat/identity-group-*"]
        assert events["push"]["branches"] == ["main", "develop"]
    identity_checks = [
        check for check in payload["checks"]
        if Path(check["workflow"]).name.startswith("identity-")
    ]
    # Exact set, so a silently dropped or added identity gate fails here.
    assert sorted((Path(check["workflow"]).name, check["job_id"]) for check in identity_checks) == [
        ("identity-foundations.yml", "foundation-regression"),
        ("identity-foundations.yml", "source-evidence"),
        ("identity-local.yml", "frontend-contract"),
        ("identity-local.yml", "native-browser"),
        ("identity-local.yml", "native-regression"),
    ]
    for check in identity_checks:
        assert check["continue_on_error"] is False
        assert check["required_on_protected_main"] is False
        assert check["timeout_minutes"] > 0


def test_ci_contract_governs_frontend_nginx_response_workflow():
    module = _validator_module()
    payload = _ci_contract()
    workflow = ".github/workflows/frontend-nginx-security.yml"
    assert workflow in module.GOVERNED_WORKFLOWS
    check = next(check for check in payload["checks"] if check["workflow"] == workflow)
    assert check["job_id"] == "nginx-response-contract"
    assert check["job_name"] == "Frontend nginx Response Contract"
    assert check["continue_on_error"] is False
    assert check["required_on_protected_main"] is False
    assert check["timeout_minutes"] == 20
    paths = payload["workflow_contracts"][workflow]["events"]["pull_request"]["paths"]
    assert "frontend/nginx.conf" in paths
    assert "frontend/nginx/**" in paths
    assert "frontend/Dockerfile" in paths
    assert "scripts/security/verify_frontend_nginx.py" in paths


def test_ci_contract_governs_native_runtime_lock_candidate_workflow():
    module = _validator_module()
    payload = _ci_contract()
    workflow = ".github/workflows/python-runtime-lock.yml"
    relevant_paths = [
        "backend/requirements*.txt",
        "backend/locks/**",
        "backend/Dockerfile",
        "docker-compose.yml",
        "scripts/deploy/lib/docker.sh",
        "scripts/prod/**",
        "scripts/tools/runtime_dependency_lock.py",
        "scripts/tools/tests/test_runtime_dependency_lock.py",
        workflow,
    ]

    assert workflow in module.GOVERNED_WORKFLOWS
    assert payload["workflow_contracts"][workflow]["events"] == {
        "pull_request": {"paths": relevant_paths},
        "push": {"branches": ["main"], "paths": relevant_paths},
        "workflow_dispatch": {"inputs": []},
    }
    checks = [check for check in payload["checks"] if check["workflow"] == workflow]
    assert len(checks) == 2
    by_job = {check["job_id"]: check for check in checks}
    check = by_job["alpine-lock"]
    assert check["job_id"] == "alpine-lock"
    assert check["job_name"] == "Native Alpine runtime lock candidate"
    assert check["owner"] == "Backend/Supply Chain"
    assert check["runtime_budget"] == "5-30 min"
    assert check["continue_on_error"] is False
    assert check["required_on_protected_main"] is False
    assert check["timeout_minutes"] == 30
    assert "without activating production or publishing images" in check["purpose"]
    assert "runtime-lock-candidate" in check["triage"]
    assert "T4 remains open" in check["triage"]
    arm = by_job["arm-host-compatibility"]
    assert arm["job_name"] == "ARM host amd64 Docker compatibility"
    assert arm["continue_on_error"] is False
    assert arm["required_on_protected_main"] is False
    assert arm["timeout_minutes"] == 30
    workflow_data = module._load_workflow(REPO_ROOT / workflow)
    arm_job = workflow_data["jobs"]["arm-host-compatibility"]
    assert arm_job["runs-on"] == "ubuntu-24.04-arm"
    assert arm_job["needs"] == ["alpine-lock"]
    assert len(payload["required_on_protected_main"]) == 11
    assert set(payload["required_on_protected_main"]) == module.EXPECTED_REQUIRED_CHECKS


def test_runtime_lock_workflow_contract_rejects_omission_and_trigger_drift():
    module = _validator_module()
    workflow = ".github/workflows/python-runtime-lock.yml"
    omitted = _ci_contract()
    del omitted["workflow_contracts"][workflow]
    errors, _ = module._validate_workflow_contracts(omitted)
    assert f"CI contract omits workflows: {workflow}" in errors

    changed = _ci_contract()
    changed["workflow_contracts"][workflow]["events"]["push"]["branches"] = [
        "develop"
    ]
    errors, _ = module._validate_workflow_contracts(changed)
    assert any(f"{workflow} event filters differ from contract" in error for error in errors)


# The CI contract tests run in the required "Frontend + Repo Contracts" check, not only
# in the (non-required) backend suite, so a stale git_blob_sha or event filter fails a
# required check. They need no database.
REPO_CONTRACTS_REQUIRED_TESTS = (
    "../tests/backend/pytest/test_contributor_command_contract.py",
    "../tests/backend/pytest/test_dependabot_cooldown.py",
)


_REPO_CONTRACTS_PYTEST_PREFIX = "cd backend && $(BACKEND_PYTHON) -m pytest -q"
_REPO_CONTRACTS_TEST_FILE = re.compile(r"\.\./tests/backend/pytest/test_[a-z0-9_]+\.py")


def _repo_contracts_pytest_problems(makefile_text: str) -> list[str]:
    """Problems that would let the target pass without running every listed test.

    The pytest recipe line must be exactly the prefix followed by test files, so a
    selection option (`-k`, `--deselect`, ...), a shell operator (`|| true`, `;`, `|`)
    or any other token is refused, and no recipe line of the target may start with
    make's ignore-errors prefix `-`.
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


def test_required_repo_contracts_target_runs_the_ci_contract_tests():
    makefile = (REPO_ROOT / "scripts/Makefile").read_text(encoding="utf-8")
    assert _repo_contracts_pytest_problems(makefile) == []

    lint = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/lint.yml").read_text(encoding="utf-8")
    )
    job = lint["jobs"]["lint"]
    assert job["name"] in _ci_contract()["required_on_protected_main"]
    assert any(
        "make -f scripts/Makefile quality-repo-contracts" in str(step.get("run", ""))
        for step in job["steps"]
    )


_CONTRACT_TEST = "../tests/backend/pytest/test_contributor_command_contract.py"
_QRC_PYTEST = (
    _REPO_CONTRACTS_PYTEST_PREFIX + " ../tests/backend/pytest/test_repo_hygiene_contracts.py"
)
_COOLDOWN_TEST = "../tests/backend/pytest/test_dependabot_cooldown.py"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (f" {_CONTRACT_TEST}", ""),
        (f" {_COOLDOWN_TEST}", ""),
        (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST} || true"),
        (f"\t{_QRC_PYTEST}", f"\t-{_QRC_PYTEST}"),
        (f"\t{_QRC_PYTEST}", f"\t@-{_QRC_PYTEST}"),
        (_QRC_PYTEST, _QRC_PYTEST.replace(" -q ", " -q -k 'not stale' ")),
        (_QRC_PYTEST, _QRC_PYTEST.replace(" -q ", " -q -k'not stale' ")),
        (
            f" {_COOLDOWN_TEST}",
            f" {_COOLDOWN_TEST} --deselect"
            f" {_CONTRACT_TEST}::test_validator_rejects_a_stale_release_workflow_blob",
        ),
        (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST}; true"),
        (f" {_COOLDOWN_TEST}", f" {_COOLDOWN_TEST} | tee /dev/null"),
        (
            "\tpython3 scripts/security/validate_authz_capability_contract.py",
            "\t-python3 scripts/security/validate_authz_capability_contract.py",
        ),
    ],
    ids=[
        "contract-test-dropped",
        "cooldown-test-dropped",
        "or-true",
        "ignore-errors-prefix",
        "silent-ignore-errors-prefix",
        "keyword-filter",
        "attached-keyword-filter",
        "deselect",
        "command-separator",
        "pipe",
        "ignore-errors-on-validator",
    ],
)
def test_repo_contracts_target_check_rejects_seeded_bypasses(old, new):
    makefile = (REPO_ROOT / "scripts/Makefile").read_text(encoding="utf-8")
    assert makefile.count(old) == 1
    assert _repo_contracts_pytest_problems(makefile.replace(old, new)) != []


def test_validator_rejects_a_stale_release_workflow_blob():
    module = _validator_module()
    stale = _ci_contract()
    stale["workflow_contracts"][".github/workflows/release.yml"]["git_blob_sha"] = (
        "0" * 40
    )
    errors, _ = module._validate_workflow_contracts(stale)
    assert (
        ".github/workflows/release.yml Git blob differs from reviewed contract identity"
        in errors
    )
