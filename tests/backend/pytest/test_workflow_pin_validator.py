from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_PATH = REPO_ROOT / "scripts" / "security" / "validate_workflow_pins.py"
CI_HEALTH_PATH = REPO_ROOT / "scripts" / "security" / "ci_health.py"
SECURITY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "security.yml"
GRYPE_IGNORE = REPO_ROOT / "backend" / "security" / "grype-ignore.yaml"
RUNTIME_REQUIREMENTS = REPO_ROOT / "backend" / "requirements-runtime.txt"
PIP_AUDIT_ALLOWLIST = REPO_ROOT / "backend" / "security" / "pip-audit-allowlist.txt"
BACKEND_DOCKERFILE = REPO_ROOT / "backend" / "Dockerfile"
GITLEAKS_CONFIG = REPO_ROOT / ".gitleaks.toml"
GITLEAKS_IGNORE = REPO_ROOT / ".gitleaksignore"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
SECURITY_README = REPO_ROOT / "docs" / "security" / "README.md"
DORA_VERIFICATION_RECORD = (
    REPO_ROOT
    / "docs"
    / "dora-ict-register"
    / "FRONTEND-UX-MANUAL-AT-VERIFICATION-2026-07-12.md"
)
RELEASE_PARITY_PR_WORKFLOW = (
    REPO_ROOT / ".github" / "workflows" / "release-parity-pr.yml"
)
MAINTENANCE_GOVERNANCE_WORKFLOW = (
    REPO_ROOT / ".github" / "workflows" / "maintenance-governance.yml"
)
LINT_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "lint.yml"
BACKEND_POSTGRES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "backend-postgres.yml"
E2E_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "e2e.yml"
PLAYWRIGHT_CONFIG = REPO_ROOT / "frontend" / "playwright.config.ts"
STARTUP_SMOKE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "startup-smoke.yml"
STARTUP_SMOKE_PR_WORKFLOW = (
    REPO_ROOT / ".github" / "workflows" / "startup-smoke-pr.yml"
)
STARTUP_SMOKE_ACTION = (
    REPO_ROOT / ".github" / "actions" / "docker-onboarding-smoke" / "action.yml"
)
LOCAL_PROD_AUDIT = (
    REPO_ROOT / "scripts" / "security" / "run_prod_readiness_audit_local.sh"
)
PROD_READINESS_PHASES = (
    REPO_ROOT / "scripts" / "security" / "prod_readiness_audit" / "phases.py"
)
PUBLIC_LEAK_AUDIT = REPO_ROOT / "scripts" / "security" / "run_public_repo_leak_audit.sh"
MAKEFILE = REPO_ROOT / "scripts" / "Makefile"

# Review the corresponding history before changing this digest. The rationale for
# each group of exact, commit-specific entries lives alongside it in .gitleaksignore.
GITLEAKS_HISTORY_SHA256 = "630059fa03dc00aae8e6d1c35fdbb18c19bbe33d2806e625d6bc28a758aa3a01"


def _load_validator_module():
    spec = importlib.util.spec_from_file_location(
        "validate_workflow_pins", VALIDATOR_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_ci_health_module():
    spec = importlib.util.spec_from_file_location("ci_health", CI_HEALTH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_validator_rejects_unpinned_action_ref(tmp_path: Path) -> None:
    workflow = tmp_path / "lint.yml"
    workflow.write_text(
        "\n".join(
            [
                "jobs:",
                "  lint:",
                "    steps:",
                "      - uses: actions/checkout@v4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    validator = _load_validator_module()
    errors = validator.validate_workflow(workflow)

    assert any("full commit SHA" in error for error in errors)


def test_validator_rejects_unpinned_service_image(tmp_path: Path) -> None:
    workflow = tmp_path / "e2e.yml"
    workflow.write_text(
        "\n".join(
            [
                "jobs:",
                "  e2e:",
                "    services:",
                "      postgres:",
                "        image: postgres:15",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    validator = _load_validator_module()
    errors = validator.validate_workflow(workflow)

    assert any("service image" in error for error in errors)


def test_validator_rejects_mutable_scanner_docker_run_refs(tmp_path: Path) -> None:
    workflow = tmp_path / "security.yml"
    workflow.write_text(
        "\n".join(
            [
                "jobs:",
                "  scan:",
                "    steps:",
                "      - run: docker run --rm aquasec/trivy:0.57.1 image riskhub-backend:scan",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    validator = _load_validator_module()
    errors = validator.validate_workflow(workflow)

    assert any(
        "scanner image" in error and "aquasec/trivy:0.57.1" in error for error in errors
    )


def test_validator_accepts_digest_pinned_scanner_docker_run_refs(
    tmp_path: Path,
) -> None:
    workflow = tmp_path / "security.yml"
    workflow.write_text(
        "\n".join(
            [
                "jobs:",
                "  scan:",
                "    steps:",
                "      - run: docker run --rm aquasec/trivy:0.57.1@sha256:"
                + ("a" * 64)
                + " image riskhub-backend:scan",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    validator = _load_validator_module()
    errors = validator.validate_workflow(workflow)

    assert not errors


CHECKOUT = "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5"


def _errors_for(tmp_path: Path, name: str, text: str) -> list[str]:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return _load_validator_module().validate_workflow(path)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (
            "ci.yml",
            "on: pull_request\njobs:\n  build:\n    steps:\n"
            f"      - uses: {CHECKOUT}\n        with:\n"
            "          allow-unsafe-pr-checkout: true\n",
        ),
        (
            "action.yml",
            "runs:\n  using: composite\n  steps:\n"
            f"    - uses: {CHECKOUT}\n      with:\n"
            "        allow-unsafe-pr-checkout: false\n",
        ),
    ],
    ids=["workflow", "composite-action"],
)
def test_validator_rejects_allow_unsafe_pr_checkout(
    tmp_path: Path, name: str, text: str
) -> None:
    errors = _errors_for(tmp_path, name, text)

    assert any("allow-unsafe-pr-checkout" in error for error in errors), errors


PR_HEAD_CHECKOUT_STEPS = (
    "jobs:\n  build:\n    steps:\n"
    f"      - uses: {CHECKOUT}\n        with:\n"
    "          ref: ${{ github.event.pull_request.head.sha }}\n"
)


@pytest.mark.parametrize(
    "trigger",
    [
        "on:\n  pull_request_target:\n    types: [opened]\n",
        "on: pull_request_target\n",
        "on: [push, pull_request_target]\n",
        "'on':\n  - push\n  - pull_request_target\n",
        "on:\n  workflow_run:\n    workflows: [CI]\n",
    ],
    ids=["mapping", "scalar", "flow-list", "block-list", "workflow-run"],
)
@pytest.mark.parametrize(
    "head_ref",
    [
        "${{ github.event.pull_request.head.sha }}",
        "${{ github.head_ref }}",
        "${{ github.event.workflow_run.head_sha }}",
        "refs/pull/${{ github.event.number }}/merge",
    ],
    ids=["pr-head-sha", "head-ref", "workflow-run-head-sha", "refs-pull"],
)
def test_validator_rejects_privileged_trigger_checking_out_pr_head(
    tmp_path: Path, trigger: str, head_ref: str
) -> None:
    steps = PR_HEAD_CHECKOUT_STEPS.replace(
        "${{ github.event.pull_request.head.sha }}", head_ref
    )
    errors = _errors_for(tmp_path, "privileged.yml", trigger + steps)

    assert any("untrusted pull-request head" in error for error in errors), errors


@pytest.mark.parametrize(
    "text",
    [
        # pull_request runs without base-repository secrets for forks.
        "on: pull_request\n" + PR_HEAD_CHECKOUT_STEPS,
        # A privileged trigger that checks out the base ref is allowed.
        "on:\n  pull_request_target:\njobs:\n  label:\n    steps:\n"
        f"      - uses: {CHECKOUT}\n",
        # Comments do not configure anything.
        "on: pull_request  # not pull_request_target\njobs:\n  build:\n"
        f"    steps:\n      - uses: {CHECKOUT}  # allow-unsafe-pr-checkout: no\n",
        # A run-script assignment is not a trigger.
        "on: push\njobs:\n  lock:\n    steps:\n"
        '      - run: echo "workflow_run=${GITHUB_RUN_ID}" >> "$GITHUB_OUTPUT"\n'
        "      - run: echo ${{ github.head_ref }}\n",
    ],
    ids=["pull-request-head", "target-base-checkout", "comments", "run-script"],
)
def test_validator_accepts_safe_pr_checkouts(tmp_path: Path, text: str) -> None:
    assert _errors_for(tmp_path, "safe.yml", text) == []


@pytest.mark.parametrize(
    "with_block",
    [
        '        with:\n          "allow-unsafe-pr-checkout": true\n',
        "        with: { allow-unsafe-pr-checkout: true }\n",
        "        with:\n          Allow-Unsafe-PR-Checkout: true\n",
        "        env:\n          INPUT_ALLOW-UNSAFE-PR-CHECKOUT: 'true'\n",
    ],
    ids=["quoted-key", "flow-mapping", "input-name-case", "input-env"],
)
def test_validator_rejects_every_spelling_of_allow_unsafe_pr_checkout(
    tmp_path: Path, with_block: str
) -> None:
    text = (
        "on: pull_request\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
        f"    steps:\n      - uses: {CHECKOUT}\n" + with_block
    )

    errors = _errors_for(tmp_path, "ci.yml", text)

    assert any("allow-unsafe-pr-checkout" in error for error in errors), errors


@pytest.mark.parametrize(
    "trigger",
    [
        "on: [\n  push,\n  pull_request_target,\n]\n",
        "on: {pull_request_target: {types: [opened]}}\n",
        '"on":\n  pull_request_target:\n',
        "on:\n  issue_comment:\n    types: [created]\n",
        "on: issues\n",
        "on: [discussion_comment]\n",
    ],
    ids=[
        "multi-line-flow-list",
        "flow-mapping",
        "quoted-on",
        "issue-comment",
        "issues",
        "discussion-comment",
    ],
)
def test_validator_finds_privileged_triggers_in_any_yaml_form(
    tmp_path: Path, trigger: str
) -> None:
    errors = _errors_for(tmp_path, "privileged.yml", trigger + PR_HEAD_CHECKOUT_STEPS)

    assert any("untrusted pull-request head" in error for error in errors), errors


@pytest.mark.parametrize(
    "untrusted_step",
    [
        f"      - uses: {CHECKOUT}\n        with:\n"
        "          ref: ${{ github.event.pull_request.merge_commit_sha }}\n",
        "      - run: gh pr checkout ${{ github.event.pull_request.number }}\n",
        "      - run: gh pr checkout ${{ github.event.issue.number }}\n",
        "      - run: git fetch origin pull/${{ github.event.issue.number }}/head\n",
        f"      - uses: {CHECKOUT}\n        with:\n"
        "          ref: ${{ github.event['pull_request']['head']['sha'] }}\n",
        f"      - uses: {CHECKOUT}\n        with:\n"
        "          ref: ${{ github.Event.Pull_Request.Head.SHA }}\n",
        f"      - uses: {CHECKOUT}\n        with:\n"
        "          ref: refs/pull/${{ github.event.issue.number }}/head\n",
        "      - name: Checkout\n        uses: actions/github-script@"
        + "a" * 40
        + "\n        env:\n          SHA: ${{ github.event.pull_request.head.sha }}\n",
    ],
    ids=[
        "merge-commit-sha",
        "gh-pr-checkout",
        "gh-pr-checkout-issue",
        "git-fetch-pull-head",
        "bracket-notation",
        "context-case",
        "refs-pull-head",
        "env-indirection",
    ],
)
@pytest.mark.parametrize(
    "trigger",
    ["on: pull_request_target\n", "on:\n  issue_comment:\n"],
    ids=["pull-request-target", "issue-comment"],
)
def test_validator_rejects_every_untrusted_pr_ref_under_privileged_triggers(
    tmp_path: Path, trigger: str, untrusted_step: str
) -> None:
    text = trigger + "jobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n"
    errors = _errors_for(tmp_path, "privileged.yml", text + untrusted_step)

    assert any("untrusted pull-request head" in error for error in errors), errors


def test_validator_accepts_issue_comment_workflow_that_stays_on_the_base_ref(
    tmp_path: Path,
) -> None:
    # Asking whether the comment is on a pull request does not check it out.
    text = (
        "on:\n  issue_comment:\n    types: [created]\njobs:\n  triage:\n"
        "    if: ${{ github.event.issue.pull_request }}\n"
        f"    runs-on: ubuntu-latest\n    steps:\n      - uses: {CHECKOUT}\n"
        "      - run: gh pr comment ${{ github.event.issue.number }} --body ok\n"
    )

    assert _errors_for(tmp_path, "triage.yml", text) == []


@pytest.mark.parametrize(
    "step",
    [
        "      - name: Checkout\n        uses: actions/checkout@v4\n",
        "      - {name: Checkout, uses: actions/checkout@v4}\n",
    ],
    ids=["uses-after-name", "flow-step"],
)
def test_validator_pins_uses_wherever_the_key_appears(tmp_path: Path, step: str) -> None:
    text = "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n"

    errors = _errors_for(tmp_path, "ci.yml", text + step)

    assert any("full commit SHA" in error for error in errors), errors


def test_validator_rejects_unpinned_job_container_and_reusable_workflow(
    tmp_path: Path,
) -> None:
    text = (
        "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
        "    container: node:24\n    steps:\n      - run: true\n"
        "  reuse:\n    uses: octo/repo/.github/workflows/ci.yml@main\n"
    )

    errors = _errors_for(tmp_path, "ci.yml", text)

    assert any("node:24" in error for error in errors), errors
    assert any("ci.yml@main" in error for error in errors), errors


def test_validator_rejects_unparseable_workflow_yaml(tmp_path: Path) -> None:
    errors = _errors_for(tmp_path, "broken.yml", "on: [push\njobs: {\n")

    assert any("cannot be parsed" in error for error in errors), errors


def test_repository_workflows_and_actions_pass_the_validator(monkeypatch) -> None:
    monkeypatch.chdir(REPO_ROOT)

    assert _load_validator_module().main([]) == 0


def test_validator_scans_python_shell_makefile_and_workflow_scanner_refs(
    tmp_path: Path,
) -> None:
    files = {
        "security.yml": "run: docker run --rm aquasec/trivy:0.57.1 image riskhub-backend:scan\n",
        "phases.py": '"docker run --rm zricethezav/gitleaks:v8.18.2 detect"\n',
        "audit.sh": 'GITLEAKS_IMAGE="${GITLEAKS_IMAGE:-gitleaks/gitleaks:v8.18.2}"\n',
        "Makefile": "\tdocker run --rm koalaman/shellcheck:stable -x scripts/deploy.sh\n",
    }
    validator = _load_validator_module()

    errors: list[str] = []
    for filename, content in files.items():
        path = tmp_path / filename
        path.write_text(content, encoding="utf-8")
        errors.extend(validator.validate_workflow(path))

    for image in (
        "aquasec/trivy:0.57.1",
        "zricethezav/gitleaks:v8.18.2",
        "gitleaks/gitleaks:v8.18.2",
        "koalaman/shellcheck:stable",
    ):
        assert any(image in error for error in errors), image


def test_validator_scans_all_workflows_and_local_actions_by_default(
    tmp_path: Path, monkeypatch
) -> None:
    workflows_dir = tmp_path / ".github" / "workflows"
    workflows_dir.mkdir(parents=True)
    (workflows_dir / "good.yml").write_text(
        "jobs:\n  lint:\n    steps:\n      - uses: actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5\n",
        encoding="utf-8",
    )
    actions_dir = tmp_path / ".github" / "actions" / "local-contract"
    actions_dir.mkdir(parents=True)
    (actions_dir / "action.yml").write_text(
        "runs:\n  using: composite\n  steps:\n    - uses: actions/setup-python@v5\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    validator = _load_validator_module()

    assert validator.main([]) == 1


def test_security_and_release_workflows_invoke_directory_wide_validator() -> None:
    for workflow_path in (SECURITY_WORKFLOW, RELEASE_WORKFLOW):
        text = workflow_path.read_text(encoding="utf-8")
        assert "python3 scripts/security/validate_workflow_pins.py" in text
        assert ".github/workflows/security.yml" not in text
        assert ".github/workflows/release.yml" not in text


def test_release_evidence_docs_match_workflow_retention() -> None:
    workflow = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    security_readme = SECURITY_README.read_text(encoding="utf-8")
    dora_record = DORA_VERIFICATION_RECORD.read_text(encoding="utf-8")

    upload_step = workflow.split("- name: Upload parity artifacts", maxsplit=1)[1]
    retention_match = re.search(r"retention-days:\s*(\d+)", upload_step)
    assert retention_match is not None
    retention_days = retention_match.group(1)

    assert (
        f"retained by the release workflow for {retention_days} days" in security_readme
    )
    assert not re.search(
        r"immutable\s+`tests/results/release-parity-audit-<run-id>/`\s+evidence artifacts",
        security_readme,
    )
    assert re.search(
        r"do not make the generated\s+artifact bytes permanently retrievable",
        dora_record,
    )


def test_dora_legacy_automated_evidence_is_historical_non_acceptance_context() -> None:
    dora_record = DORA_VERIFICATION_RECORD.read_text(encoding="utf-8")

    assert "Historical context only - not current acceptance evidence" in dora_record
    assert "## 1. Historical automated evidence (non-acceptance context)" in dora_record
    assert "924442ac..HEAD" not in dora_record


# Reviewed SBOM scanner identities (#305): the official Docker Hub index digests of
# the upstream release tags, whose OCI revision labels match the tagged commits.
REVIEWED_SYFT_IMAGE = (
    "anchore/syft:v1.57.2@sha256:e97e20b6e6d1699c60296b66ab337941724f9bd06ac279d893eda89601fc4b2a"
)
REVIEWED_GRYPE_IMAGE = (
    "anchore/grype:v0.122.1@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c"
)
_SBOM_SCANNER_REF_RE = re.compile(r"anchore/(?:syft|grype)[^\s\"']*")


def _sbom_scanner_drift(text: str, expected: dict[str, int]) -> list[str]:
    """Scanner refs in `text` that are not the reviewed ones, or reviewed refs whose
    occurrence count differs from `expected` (one entry per Syft/Grype invocation)."""
    found = _SBOM_SCANNER_REF_RE.findall(text)
    drift = sorted({ref for ref in found if ref not in expected})
    drift += [
        f"{ref} x{found.count(ref)} (expected x{count})"
        for ref, count in expected.items()
        if found.count(ref) != count
    ]
    return drift


def test_local_prod_readiness_audit_pins_syft_and_grype_images() -> None:
    package_text = LOCAL_PROD_AUDIT.read_text(encoding="utf-8") + (
        REPO_ROOT / "scripts" / "security" / "prod_readiness_audit" / "phases.py"
    ).read_text(encoding="utf-8")

    assert "anchore/syft:latest" not in package_text
    assert "anchore/grype:latest" not in package_text
    assert _sbom_scanner_drift(
        package_text, {REVIEWED_SYFT_IMAGE: 1, REVIEWED_GRYPE_IMAGE: 1}
    ) == []


def test_security_workflow_runs_only_the_reviewed_sbom_scanners() -> None:
    # Backend and DB-task lanes each run Syft once and Grype once.
    text = SECURITY_WORKFLOW.read_text(encoding="utf-8")
    assert _sbom_scanner_drift(text, {REVIEWED_SYFT_IMAGE: 2, REVIEWED_GRYPE_IMAGE: 2}) == []


@pytest.mark.parametrize(
    "mutation",
    [
        lambda text: text.replace(REVIEWED_SYFT_IMAGE, "anchore/syft:v1.42.3@sha256:" + "5" * 64, 1),
        lambda text: text.replace(REVIEWED_GRYPE_IMAGE, "anchore/grype:latest", 1),
        lambda text: text.replace(REVIEWED_GRYPE_IMAGE.split("@")[0] + "@", "anchore/grype:v0.122.2@", 1),
        lambda text: text + '\n  run: docker run --rm "anchore/syft:v1.57.2" image\n',
    ],
    ids=["old-syft-in-one-lane", "floating-grype", "retagged-grype", "extra-unpinned-syft"],
)
def test_sbom_scanner_drift_check_rejects_seeded_mutations(mutation) -> None:
    text = mutation(SECURITY_WORKFLOW.read_text(encoding="utf-8"))
    assert _sbom_scanner_drift(text, {REVIEWED_SYFT_IMAGE: 2, REVIEWED_GRYPE_IMAGE: 2}) != []


# Each Grype lane prints every match, at every severity, as a table in the job log and
# has Grype write the JSON report that the gate reads and the artifact keeps (#305).
# A redirect, pipe, `&` or `;` in or after the Grype command could hide the table or
# send it into that JSON file, so the check rejects all four. `--show-suppressed` keeps
# matches suppressed by backend/security/grype-ignore.yaml in the table.
GRYPE_LANE_REPORTS = {
    "container-security": ("Run Grype on Backend SBOM", "/repo/grype-backend.json"),
    "dbtasks-container-security": (
        "Generate and Scan Backend DB Tasks SBOM",
        "/repo/grype-dbtasks.json",
    ),
}


def _grype_lane_report_problems(workflow_text: str) -> list[str]:
    jobs = yaml.safe_load(workflow_text)["jobs"]
    problems: list[str] = []
    for job_id, (step_name, report) in GRYPE_LANE_REPORTS.items():
        runs = [
            str(step.get("run", ""))
            for step in jobs[job_id]["steps"]
            if step.get("name") == step_name
        ]
        if len(runs) != 1 or runs[0].count("anchore/grype:") != 1:
            problems.append(f"{job_id}: expected one {step_name!r} step running Grype once")
            continue
        before_image, after_image = runs[0].split("anchore/grype:", 1)
        if "docker run" not in before_image:
            problems.append(f"{job_id}: Grype does not run through docker run")
            continue
        # The Grype command: its own `docker run` up to the end of the step.
        command = "docker run" + before_image.rsplit("docker run", 1)[1] + after_image
        tokens = command.replace("\\\n", " ").split()
        outputs = sorted(
            tokens[index + 1]
            for index, token in enumerate(tokens[:-1])
            if token in {"-o", "--output"}
        )
        if outputs != sorted(["table", f"json={report}"]):
            problems.append(f"{job_id}: Grype outputs are {outputs}")
        shell_operators = [token for token in tokens if set(token) & set(">|&;")]
        if shell_operators:
            problems.append(f"{job_id}: Grype output passes through {shell_operators}")
        if any(token.startswith("--file") for token in tokens):
            problems.append(f"{job_id}: Grype writes its default report with --file")
        # Without it the table omits matches that grype-ignore.yaml suppresses.
        if tokens.count("--show-suppressed") != 1:
            problems.append(f"{job_id}: the Grype table does not show suppressed matches")
    return problems


def test_grype_lanes_log_every_match_and_write_the_json_report() -> None:
    assert _grype_lane_report_problems(SECURITY_WORKFLOW.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("-o table -o json=/repo/grype-backend.json", "-o json > grype-backend.json"),
        (
            "-o table -o json=/repo/grype-dbtasks.json",
            "-o table -o json=/repo/grype-dbtasks.json > grype-dbtasks.json",
        ),
        ("-o table -o json=/repo/grype-dbtasks.json", "-o json=/repo/grype-dbtasks.json"),
        ("-o table -o json=/repo/grype-backend.json", "-o table -o json=/tmp/grype-backend.json"),
        ("-o table -o json=/repo/grype-backend.json", "-o table --file grype-backend.json"),
        (
            "-o table -o json=/repo/grype-dbtasks.json",
            "-o table -o json=/repo/grype-dbtasks.json &>/dev/null",
        ),
        (
            "-o table -o json=/repo/grype-dbtasks.json",
            "-o table -o json=/repo/grype-dbtasks.json | tail -n 0",
        ),
        (
            "-o table -o json=/repo/grype-backend.json",
            "-o table -o json=/repo/grype-backend.json; true",
        ),
        (
            "-w /repo \\\n            anchore/grype:v0.122.1",
            "-w /repo >/dev/null \\\n            anchore/grype:v0.122.1",
        ),
        ("--show-suppressed -o table -o json=/repo/grype-backend.json", "-o table -o json=/repo/grype-backend.json"),
        ("--fail-on high --show-suppressed -o table", "--fail-on high -o table"),
    ],
    ids=[
        "stdout-json",
        "table-redirected",
        "no-table",
        "report-elsewhere",
        "file-flag",
        "all-output-discarded",
        "table-piped-away",
        "command-separator",
        "redirect-before-image",
        "backend-hides-suppressed",
        "dbtasks-hides-suppressed",
    ],
)
def test_grype_lane_report_check_rejects_seeded_mutations(old: str, new: str) -> None:
    text = SECURITY_WORKFLOW.read_text(encoding="utf-8")
    assert old in text
    assert _grype_lane_report_problems(text.replace(old, new, 1)) != []


def test_scanner_docker_run_refs_are_digest_pinned_in_security_adapters() -> None:
    validator = _load_validator_module()
    errors: list[str] = []
    for path in (SECURITY_WORKFLOW, PROD_READINESS_PHASES, PUBLIC_LEAK_AUDIT, MAKEFILE):
        errors.extend(validator.validate_workflow(path))

    assert not [error for error in errors if "scanner image" in error]


def test_lint_workflow_runs_blocking_frontend_vitest_job() -> None:
    text = LINT_WORKFLOW.read_text(encoding="utf-8")
    workflow = _load_workflow_yaml(LINT_WORKFLOW)

    assert "frontend-unit-tests:" in text
    assert "Run frontend Vitest coverage gate" in text
    assert "npm run test:coverage" in text
    assert "needs: [frontend-unit-tests]" in text
    assert "docs-topology-consistency" not in text

    lint_job = workflow["jobs"]["lint"]
    assert lint_job.get("needs") == ["frontend-unit-tests"]
    assert lint_job.get("if") == "${{ !cancelled() || needs.frontend-unit-tests.result != 'success' }}"
    first_step = lint_job["steps"][0]
    assert first_step.get("name") == "Require Frontend Unit Tests"
    assert first_step.get("if") == "${{ always() && needs.frontend-unit-tests.result != 'success' }}"
    assert "exit 1" in str(first_step.get("run", ""))
    assert "needs" not in workflow["jobs"]["pr-merge-result-build"]


def test_pr_workflow_keeps_exact_head_checks_and_a_merge_result_build() -> None:
    text = LINT_WORKFLOW.read_text(encoding="utf-8")

    assert "ref: ${{ github.event.pull_request.head.sha || github.sha }}" in text
    assert "pr-merge-result-build:" in text
    merge_job_start = text.index("  pr-merge-result-build:")
    merge_job_end = text.index("\n  backend-quality:", merge_job_start)
    merge_job = text[merge_job_start:merge_job_end]
    assert "if: github.event_name == 'pull_request'" in merge_job
    assert "ref: ${{ github.sha }}" in merge_job
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in merge_job
    assert "npm ci" in merge_job
    assert "npm run build" in merge_job


def test_lint_workflow_restores_blocking_backend_quality_gate() -> None:
    text = LINT_WORKFLOW.read_text(encoding="utf-8")

    assert "backend-quality:" in text
    assert "Backend Ruff gate" in text
    assert "Backend mypy gate" in text
    assert "Backend suppression budget gate" in text
    assert "Production contract docs gate" in text
    assert "Repo artifact + script syntax contracts" in text
    assert "python3 scripts/security/validate_production_contract_docs.py" in text
    assert "python3 scripts/security/validate_deprecated_imports.py" in text
    for forbidden in (
        "Frontend debt budget",
        "Frontend cleanup audit contract",
        "Validate ratchet status documentation contract",
        "Compute Ruff ratchet class counts",
        "Backend Ruff changed-file ratchet",
        "Backend mypy (changed backend/app files)",
    ):
        assert forbidden not in text


def test_lint_workflow_installs_repo_contract_python_dependencies_before_contract_gate() -> (
    None
):
    text = LINT_WORKFLOW.read_text(encoding="utf-8")

    install_step = "Install repo contract Python dependencies"
    contract_step = "Repo artifact + script syntax contracts"
    assert install_step in text
    assert "python -m pip install -r backend/requirements-dev.txt" in text
    assert text.index(install_step) < text.index(contract_step)


def test_lint_workflow_fetches_full_history_for_checkout() -> None:
    text = LINT_WORKFLOW.read_text(encoding="utf-8")

    pattern = re.compile(
        r"  lint:\n"
        r"(?:.*\n)*?"
        r"    steps:\n"
        r"(?:.*\n)*?"
        r"      - uses: actions/checkout@[^\n]+\n"
        r"        with:\n"
        r"          fetch-depth: 0\n",
        re.MULTILINE,
    )

    assert pattern.search(text), "lint job checkout must fetch full history"


HOSTED_DISPATCH_WORKFLOWS = (LINT_WORKFLOW, BACKEND_POSTGRES_WORKFLOW, SECURITY_WORKFLOW)
DISPATCH_TRIGGER = {
    "inputs": {
        "base_ref": {
            "description": "Base branch for diff-scoped checks",
            "required": False,
            "default": "main",
            "type": "string",
        }
    }
}
# Jobs of the hosted workflows that do not run on every event, with their exact reason.
EVENT_GATED_JOBS = {
    ("lint.yml", "pr-merge-result-build"): "github.event_name == 'pull_request'",
    ("security.yml", "redis-resilience-integration"): "github.event_name == 'schedule'",
    ("security.yml", "security-headers"): (
        "github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch'"
    ),
}
# Required aggregator jobs that run on every event and still execute when a `needs:`
# dependency fails or is cancelled, so the required check fails instead of concluding
# skipped on protected main.
NON_SKIPPING_GATE_JOBS = {
    ("lint.yml", "lint"): (
        "${{ !cancelled() || needs.frontend-unit-tests.result != 'success' }}"
    ),
}
NON_SKIPPING_GATE_STEPS = {
    (
        "lint.yml",
        "lint",
        "Require Frontend Unit Tests",
    ): "${{ always() && needs.frontend-unit-tests.result != 'success' }}",
}
# Contexts whose values a dispatcher or pull-request author controls (review S6).
# Steps of the hosted workflows whose `if:` depends on the event, with their exact
# condition. Empty: under dispatch every step of a running job runs.
EVENT_GATED_STEPS: dict[tuple[str, str, object], str] = {}
UNTRUSTED_CONTEXT_RE = re.compile(
    r"(?<![\w.])(?:inputs\b|github(?:\.(?:event|head_ref|base_ref)\b|(?![\w.])))"
)
_EXPRESSION_BRACKET_PROPERTY_RE = re.compile(r"\[\s*'([^']*)'\s*\]")


def _load_workflow_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _workflow_triggers(workflow: dict) -> dict:
    # PyYAML (YAML 1.1) reads the bare `on` key as boolean True.
    return workflow.get("on", workflow.get(True))


def _expressions(text: str) -> list[str]:
    """Every `${{ ... }}` body, up to the closing `}}` outside a '...' string literal."""
    bodies = []
    start = text.find("${{")
    while start != -1:
        index, in_string = start + 3, False
        while index < len(text):
            if in_string:
                if text[index] == "'":
                    if text[index + 1 : index + 2] == "'":
                        index += 2
                        continue
                    in_string = False
            elif text[index] == "'":
                in_string = True
            elif text.startswith("}}", index):
                break
            index += 1
        bodies.append(text[start + 3 : index])
        start = text.find("${{", index + 2)
    return bodies


def _normalize_expression(body: str) -> str:
    """Contexts and properties are case-insensitive; `a['b']` is `a.b`."""
    return re.sub(r"\s+", "", _EXPRESSION_BRACKET_PROPERTY_RE.sub(r".\1", body)).casefold()


def _references_untrusted(value: str, tainted_env: set[str]) -> bool:
    for body in map(_normalize_expression, _expressions(value)):
        if UNTRUSTED_CONTEXT_RE.search(body):
            return True
        for match in re.finditer(r"(?<![\w.])env(?:\.(\w+))?(?![\w])", body):
            name = match.group(1)
            if (name is None and tainted_env) or (name is not None and name in tainted_env):
                return True
    return False


def _untrusted_interpolations(text: str) -> list[str]:
    """`run:` and `with: script:` values that interpolate untrusted data via `${{ }}`.

    Parsed with the node composer the pin validator uses, so every mapping is seen
    (anchors included). Env names set from untrusted data, at any level and through
    relays, are untrusted too: only a shell read such as `"$NAME"` is safe.
    """
    validator = _load_validator_module()
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    mappings = [node for node in validator._walk(root) if isinstance(node, yaml.MappingNode)]

    def entries(node: yaml.MappingNode, key: str) -> list[tuple[yaml.Node, yaml.Node]]:
        return [
            (k, v)
            for k, v in node.value
            if isinstance(k, yaml.ScalarNode) and k.value.casefold() == key
        ]

    env_values = [
        (k.value.casefold(), v.value)
        for node in mappings
        for _, env in entries(node, "env")
        if isinstance(env, yaml.MappingNode)
        for k, v in env.value
        if isinstance(k, yaml.ScalarNode) and isinstance(v, yaml.ScalarNode)
    ]
    tainted: set[str] = set()
    while True:
        grown = {name for name, value in env_values if _references_untrusted(value, tainted)}
        if grown <= tainted:
            break
        tainted |= grown

    sinks = [value for node in mappings for _, value in entries(node, "run")]
    sinks += [
        value
        for node in mappings
        for _, with_ in entries(node, "with")
        if isinstance(with_, yaml.MappingNode)
        for _, value in entries(with_, "script")
    ]
    return sorted(
        f"line {value.start_mark.line + 1}"
        for value in sinks
        if isinstance(value, yaml.ScalarNode) and _references_untrusted(value.value, tainted)
    )


def test_hosted_workflows_offer_one_manual_dispatch_interface() -> None:
    for path in HOSTED_DISPATCH_WORKFLOWS:
        triggers = _workflow_triggers(_load_workflow_yaml(path))
        assert triggers["workflow_dispatch"] == DISPATCH_TRIGGER, path.name
        assert set(triggers) >= {"push", "pull_request", "workflow_dispatch"}, path.name


def _is_event_dependent_condition(condition: object) -> bool:
    """Any `github` or `inputs` reference can make a step skip under one event."""
    text = str(condition)
    body = _normalize_expression(text.replace("${{", "").replace("}}", ""))
    return re.search(r"(?<![\w.])(?:github|inputs)\b", body) is not None


def _dispatch_gate_violations(name: str, workflow: dict) -> list[str]:
    """Jobs and steps whose `if:` departs from the reviewed event gates (review S7)."""
    violations = []
    for job_id, job in workflow["jobs"].items():
        expected_job_if = EVENT_GATED_JOBS.get(
            (name, job_id), NON_SKIPPING_GATE_JOBS.get((name, job_id))
        )
        if job.get("if") != expected_job_if:
            violations.append(f"{name}:{job_id}: if: {job.get('if')!r}")
        seen_step_names: set[object] = set()
        for index, step in enumerate(job.get("steps", [])):
            step_name = step.get("name", index)
            seen_step_names.add(step_name)
            step_key = (name, job_id, step_name)
            reviewed = EVENT_GATED_STEPS.get(
                step_key, NON_SKIPPING_GATE_STEPS.get(step_key)
            )
            condition = step.get("if")
            if condition != reviewed and (
                reviewed is not None or _is_event_dependent_condition(condition)
            ):
                violations.append(f"{name}:{job_id}[{index}]: if: {condition!r}")
        for gate_workflow, gate_job, gate_step in NON_SKIPPING_GATE_STEPS:
            if (gate_workflow, gate_job) == (name, job_id) and gate_step not in seen_step_names:
                violations.append(f"{name}:{job_id}: missing gate step {gate_step!r}")
    return violations


def test_hosted_workflow_jobs_run_on_dispatch_unless_reviewed_event_gated() -> None:
    for path in HOSTED_DISPATCH_WORKFLOWS:
        assert _dispatch_gate_violations(path.name, _load_workflow_yaml(path)) == []


def test_dispatch_gate_check_rejects_plain_not_cancelled_and_missing_always_on_lint_gate() -> (
    None
):
    plain_not_cancelled = _load_workflow_yaml(LINT_WORKFLOW)
    plain_not_cancelled["jobs"]["lint"]["if"] = "${{ !cancelled() }}"
    assert _dispatch_gate_violations("lint.yml", plain_not_cancelled) == [
        "lint.yml:lint: if: '${{ !cancelled() }}'"
    ]

    missing_always = _load_workflow_yaml(LINT_WORKFLOW)
    missing_always["jobs"]["lint"]["steps"][0]["if"] = (
        "needs.frontend-unit-tests.result != 'success'"
    )
    assert _dispatch_gate_violations("lint.yml", missing_always) == [
        "lint.yml:lint[0]: if: \"needs.frontend-unit-tests.result != 'success'\""
    ]


def _lint_workflow_with_typecheck_condition(condition: str) -> dict:
    workflow = _load_workflow_yaml(LINT_WORKFLOW)
    steps = workflow["jobs"]["lint"]["steps"]
    step = next(step for step in steps if step.get("name") == "Frontend typecheck")
    step["if"] = condition
    return workflow


@pytest.mark.parametrize(
    "condition",
    [
        "github.event_name != 'workflow_dispatch'",
        "${{ github.event_name == 'pull_request' || github.event_name == 'push' }}",
        "${{ GitHub.Event_Name != 'workflow_dispatch' }}",
        "github.event.pull_request",
        "github['event_name'] == 'push'",
        "inputs.base_ref == ''",
        "github.head_ref != ''",
    ],
)
def test_dispatch_gate_check_rejects_seeded_event_dependent_step_conditions(
    condition: str,
) -> None:
    # A step that silently skips under dispatch breaks "every job runs" (review S7).
    workflow = _lint_workflow_with_typecheck_condition(condition)
    assert _dispatch_gate_violations("lint.yml", workflow) != []


@pytest.mark.parametrize(
    "condition",
    ["always()", "${{ !cancelled() && steps.frontend-install.outcome == 'success' }}"],
)
def test_dispatch_gate_check_accepts_event_independent_step_conditions(condition: str) -> None:
    workflow = _lint_workflow_with_typecheck_condition(condition)
    assert _dispatch_gate_violations("lint.yml", workflow) == []


def _env_only_violations(github_root: Path, monkeypatch) -> dict[str, list[str]]:
    """Untrusted `${{ }}` sinks in every workflow and local action under `github_root`.

    The file set is the pin validator's own default discovery (`*.yml`/`*.yaml`
    workflows and `**/action.yml`/`action.yaml` local actions), so the env-only
    rule cannot cover fewer files than the pin rule.
    """
    monkeypatch.chdir(github_root)
    validator = _load_validator_module()
    violations = {}
    for path in validator._default_paths():
        if path.suffix not in validator._YAML_SUFFIXES:
            continue  # Python, shell and Makefile scanner-ref sources hold no workflow YAML.
        found = _untrusted_interpolations(path.read_text(encoding="utf-8"))
        if found:
            violations[path.as_posix()] = found
    return violations


def test_every_workflow_and_local_action_passes_untrusted_data_only_through_env(
    monkeypatch,
) -> None:
    assert _env_only_violations(REPO_ROOT, monkeypatch) == {}


def test_env_only_scope_covers_every_workflow_file_in_the_repository(monkeypatch) -> None:
    # A workflow outside the discovered set would escape the env-only rule.
    monkeypatch.chdir(REPO_ROOT)
    discovered = {path.as_posix() for path in _load_validator_module()._default_paths()}
    workflow_files = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in (REPO_ROOT / ".github" / "workflows").iterdir()
        if path.is_file()
    }
    assert workflow_files <= discovered
    assert len(workflow_files) > len(HOSTED_DISPATCH_WORKFLOWS)


def test_env_only_scope_reports_seeded_offenders_in_any_workflow_or_action(
    tmp_path: Path, monkeypatch
) -> None:
    offender = '      - run: echo "${{ github.event.before }}"\n'
    seeded = {
        ".github/workflows/e2e.yml": _one_job(offender),
        ".github/workflows/other.yaml": _one_job(offender),
        ".github/actions/smoke/action.yml": (
            "runs:\n  using: composite\n  steps:\n"
            '    - run: echo "${{ inputs.mode }}"\n      shell: bash\n'
        ),
        ".github/actions/nested/deep/action.yaml": (
            "runs:\n  using: composite\n  steps:\n"
            '    - run: echo "${{ github.base_ref }}"\n      shell: bash\n'
        ),
        ".github/workflows/clean.yml": _one_job('      - run: echo "$GITHUB_SHA"\n'),
    }
    for name, text in seeded.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")

    assert sorted(_env_only_violations(tmp_path, monkeypatch)) == sorted(
        name for name in seeded if not name.endswith("clean.yml")
    )


def test_untrusted_run_interpolation_check_rejects_seeded_violations() -> None:
    seeded = (
        "jobs:\n  lint:\n    steps:\n"
        '      - run: git fetch origin "${{ inputs.base_ref }}"\n'
        '      - run: echo "${{ github.event.pull_request.title }}"\n'
        '      - run: echo "${{github.head_ref}}"\n'
        '      - run: echo "$BASE"\n'
        "        env:\n          BASE: ${{ inputs.base_ref }}\n"
        '      - run: test "$(git rev-parse HEAD)" = "${{ github.sha }}"\n'
    )
    assert _untrusted_interpolations(seeded) == ["line 4", "line 5", "line 6"]


def test_frontend_repo_contracts_job_runs_the_i18n_gate_as_a_blocking_step() -> None:
    job = _load_workflow_yaml(LINT_WORKFLOW)["jobs"]["lint"]
    assert job["name"] == "Frontend + Repo Contracts"
    assert "continue-on-error" not in job
    steps = [step for step in job["steps"] if "npm run i18n:test" in str(step.get("run", ""))]
    assert len(steps) == 1
    step = steps[0]
    assert "if" not in step
    assert "continue-on-error" not in step
    assert step.get("working-directory") == "frontend"
    assert step["run"].startswith("set -euo pipefail\n")


def _one_job(steps: str, *, job_env: str = "", workflow_env: str = "") -> str:
    return (
        "on: workflow_dispatch\n"
        + workflow_env
        + "jobs:\n  lint:\n    runs-on: ubuntu-latest\n"
        + job_env
        + "    steps:\n"
        + steps
    )


GITHUB_SCRIPT = "actions/github-script@60a0d83039c74a4aee543508d2ffcb1c3799cdea"

# Each form reaches a shell or script through `${{ }}` and must be flagged (review S6).
UNTRUSTED_INTERPOLATION_FORMS = {
    "format() call": "      - run: echo \"${{ format('{0}', inputs.base_ref) }}\"\n",
    "bracket property": "      - run: echo \"${{ inputs['base_ref'] }}\"\n",
    "mixed case context": "      - run: echo \"${{ Inputs.base_ref }}\"\n",
    "bracket github.event": "      - run: echo \"${{ github['event'].pull_request.title }}\"\n",
    "spaced bracket": "      - run: echo \"${{ github[ 'event' ][ 'before' ] }}\"\n",
    "upper-case head_ref": "      - run: echo \"${{ GITHUB.HEAD_REF }}\"\n",
    "whole github context": "      - run: echo '${{ toJSON(github) }}'\n",
    "whole inputs context": "      - run: echo '${{ toJSON(inputs) }}'\n",
    "string holding braces": "      - run: echo \"${{ format('}}{0}', inputs.base_ref) }}\"\n",
    "multi-line expression": "      - run: |\n          echo \"${{\n            inputs.base_ref\n          }}\"\n",
    "event inputs": "      - run: echo \"${{ github.event.inputs.base_ref }}\"\n",
    "step env relay": (
        "      - env:\n          BASE: ${{ inputs.base_ref }}\n"
        "        run: git fetch origin \"${{ env.BASE }}\"\n"
    ),
    "github-script": (
        f"      - uses: {GITHUB_SCRIPT}\n"
        "        with:\n          script: core.info('${{ github.event.pull_request.title }}')\n"
    ),
    "github-script key case": (
        f"      - uses: {GITHUB_SCRIPT}\n"
        "        with:\n          Script: core.info('${{ inputs.base_ref }}')\n"
    ),
}


@pytest.mark.parametrize("form", sorted(UNTRUSTED_INTERPOLATION_FORMS))
def test_untrusted_interpolation_check_rejects_every_expression_form(form: str) -> None:
    assert _untrusted_interpolations(_one_job(UNTRUSTED_INTERPOLATION_FORMS[form])) != []


@pytest.mark.parametrize(
    ("job_env", "workflow_env"),
    [
        ("    env:\n      BASE: ${{ github.head_ref }}\n", ""),
        ("", "env:\n  BASE: ${{ inputs.base_ref }}\n"),
        # A relay of a relay is still untrusted.
        ("    env:\n      RELAY: ${{ env.ORIGIN }}\n", "env:\n  ORIGIN: ${{ inputs.base_ref }}\n"),
    ],
    ids=["job-env", "workflow-env", "relay-of-relay"],
)
def test_untrusted_interpolation_check_follows_job_and_workflow_env_relays(
    job_env: str, workflow_env: str
) -> None:
    name = "RELAY" if "RELAY" in job_env else "BASE"
    steps = f'      - run: echo "${{{{ env.{name} }}}}"\n'
    text = _one_job(steps, job_env=job_env, workflow_env=workflow_env)
    assert _untrusted_interpolations(text) != []


def test_untrusted_interpolation_check_accepts_trusted_values_and_env_reads() -> None:
    steps = (
        '      - run: test "$(git rev-parse HEAD)" = "${{ github.sha }}"\n'
        '      - run: echo "${{ github.event_name }} ${{ steps.meta.outputs.inputs }}"\n'
        "      - env:\n          BASE: ${{ inputs.base_ref }}\n"
        '        run: echo "$BASE"\n'
        "      - env:\n          SHA: ${{ github.sha }}\n"
        '        run: echo "${{ env.SHA }}"\n'
        "      - uses: actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5\n"
        "        with:\n          ref: ${{ github.event.pull_request.head.sha || github.sha }}\n"
    )
    assert _untrusted_interpolations(_one_job(steps)) == []


def _repo_contract_step() -> dict:
    job = _load_workflow_yaml(LINT_WORKFLOW)["jobs"]["lint"]
    return next(
        step
        for step in job["steps"]
        if step.get("name") == "Repo artifact + script syntax contracts"
    )


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Contract Test",
            "-c",
            "user.email=contract-test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _init_checkout_with_origin(tmp_path: Path, base_ref: str, base_at: str | None) -> None:
    """A checkout two commits deep whose `origin` serves `base_ref` at `base_at`.

    `base_at` is "parent" (HEAD~1, a real base), "head" (HEAD itself), "descendant"
    (a child of HEAD, so HEAD is already merged) or None (branch absent).
    """
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "base")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "head")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(tmp_path, "remote", "add", "origin", str(origin))
    commits = {
        "parent": _git(tmp_path, "rev-parse", "HEAD~1"),
        "head": _git(tmp_path, "rev-parse", "HEAD"),
        "descendant": _git(
            tmp_path, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "merged later"
        ),
    }
    if base_at is not None and base_ref:
        # Names git refuses simply stay absent on the remote.
        _git(tmp_path, "push", "-q", str(origin), f"{commits[base_at]}:refs/heads/{base_ref}")


def _run_repo_contract_step(
    tmp_path: Path, env: dict[str, str], *, base_at: str | None = "parent"
) -> tuple[int, str]:
    """Run the step's shell in a real checkout with `make` stubbed and `git fetch` recorded."""
    real_git = shutil.which("git")
    assert real_git is not None
    _init_checkout_with_origin(tmp_path, env.get("DISPATCH_BASE_REF", ""), base_at)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "record.txt"
    stubs = {
        "make": f'#!/bin/sh\necho "make base=$AUTHZ_CONTRACT_BASE_REF $*" >> "{record}"\n',
        "git": (
            "#!/bin/sh\n"
            f'if [ "$1" = fetch ]; then echo "git $*" >> "{record}"; fi\n'
            f'exec "{real_git}" "$@"\n'
        ),
    }
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(body, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    step = _repo_contract_step()
    declared = set(step["env"])
    assert declared == {"PR_BASE_REF", "PUSH_BEFORE_SHA", "DISPATCH_BASE_REF"}
    completed = subprocess.run(
        ["bash", "-c", step["run"]],
        cwd=tmp_path,
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            **{name: "" for name in declared},
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    output = record.read_text(encoding="utf-8") if record.exists() else ""
    return completed.returncode, output


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        (
            {"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_REF": "develop"},
            "make base=origin/develop",
        ),
        (
            {"GITHUB_EVENT_NAME": "push", "PUSH_BEFORE_SHA": "a" * 40},
            f"make base={'a' * 40}",
        ),
        (
            {"GITHUB_EVENT_NAME": "push", "PUSH_BEFORE_SHA": "0" * 40},
            "make base=HEAD",
        ),
        (
            {"GITHUB_EVENT_NAME": "workflow_dispatch", "DISPATCH_BASE_REF": "main"},
            "git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main\n"
            "make base=origin/main",
        ),
        (
            {
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "DISPATCH_BASE_REF": "feat/identity-group-7",
            },
            "git fetch --no-tags origin "
            "+refs/heads/feat/identity-group-7:refs/remotes/origin/feat/identity-group-7\n"
            "make base=origin/feat/identity-group-7",
        ),
    ],
)
def test_repo_contract_step_selects_the_diff_base_per_event(
    tmp_path: Path, env: dict[str, str], expected: str
) -> None:
    returncode, output = _run_repo_contract_step(tmp_path, env)
    assert returncode == 0
    assert output.splitlines()[:-1] == expected.splitlines()[:-1]
    assert output.splitlines()[-1].startswith(expected.splitlines()[-1] + " ")


@pytest.mark.parametrize(
    "base_ref",
    [
        "main; touch pwned",
        "main..evil",
        "refs/../x",
        "-oops",
        "main lock",
        "",
        "@{-1}",
        "HEAD",
        # Shell payloads that `git check-ref-format --branch` accepts (review S4).
        "x`id>pwned`",
        "$(id>pwned)",
        "a;id>pwned",
        "main\nid>pwned",
        "feat/identity-group-1`id>pwned`",
        # Well-formed names that are not a pull-request base branch of lint.yml.
        "release/1.0",
        "mainline",
        "claude/some-feature",
    ],
)
def test_repo_contract_step_rejects_a_malformed_dispatch_base_ref(
    tmp_path: Path, base_ref: str
) -> None:
    returncode, output = _run_repo_contract_step(
        tmp_path,
        {"GITHUB_EVENT_NAME": "workflow_dispatch", "DISPATCH_BASE_REF": base_ref},
    )
    assert returncode != 0
    assert output == ""
    assert not (tmp_path / "pwned").exists()


def test_repo_contract_step_accepts_every_pull_request_base_branch(tmp_path: Path) -> None:
    triggers = _workflow_triggers(_load_workflow_yaml(LINT_WORKFLOW))
    for pattern in triggers["pull_request"]["branches"]:
        base_ref = pattern.replace("*", "7")
        workdir = tmp_path / re.sub(r"\W", "_", base_ref)
        workdir.mkdir()
        returncode, output = _run_repo_contract_step(
            workdir, {"GITHUB_EVENT_NAME": "workflow_dispatch", "DISPATCH_BASE_REF": base_ref}
        )
        assert returncode == 0, base_ref
        assert output.splitlines()[-1].startswith(f"make base=origin/{base_ref} "), base_ref


@pytest.mark.parametrize("base_at", ["head", "descendant"])
def test_repo_contract_step_rejects_a_dispatch_base_that_already_contains_head(
    tmp_path: Path, base_at: str
) -> None:
    # Diffing HEAD against itself (or a branch that already merged it) passes vacuously (S5).
    returncode, output = _run_repo_contract_step(
        tmp_path,
        {"GITHUB_EVENT_NAME": "workflow_dispatch", "DISPATCH_BASE_REF": "main"},
        base_at=base_at,
    )
    assert returncode != 0
    assert "make " not in output


def test_repo_contract_step_fails_when_the_dispatch_base_cannot_be_fetched(
    tmp_path: Path,
) -> None:
    returncode, output = _run_repo_contract_step(
        tmp_path,
        {"GITHUB_EVENT_NAME": "workflow_dispatch", "DISPATCH_BASE_REF": "develop"},
        base_at=None,
    )
    assert returncode != 0
    assert "make " not in output


QUALITY_REPO_CONTRACT_PAYLOADS = [
    "x`touch pwned`",
    "$(touch pwned)",
    "a;touch pwned",
    'a"; touch pwned; "',
    "main\ntouch pwned",
    "$$(touch pwned)",
    "${HOME}",
]


def _run_make_target(
    tmp_path: Path, target: str, *, env: dict[str, str], args: tuple[str, ...] = ()
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run a real scripts/Makefile recipe with every tool it calls recorded."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "argv.jsonl"
    recorder = bin_dir / "record-argv"
    recorder.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(record)!r}, 'a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + '\\n')\n",
        encoding="utf-8",
    )
    recorder.chmod(recorder.stat().st_mode | stat.S_IXUSR)
    for name in ("python3", "bash"):
        (bin_dir / name).symlink_to(recorder)
    (tmp_path / "backend").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "compose.sh").symlink_to(recorder)
    completed = subprocess.run(
        ["make", "--no-print-directory", "-f", str(MAKEFILE), target, *args],
        cwd=tmp_path,
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "BACKEND_PYTHON": str(recorder),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    calls = [
        json.loads(line)
        for line in (record.read_text(encoding="utf-8").splitlines() if record.exists() else [])
    ]
    return completed, calls


def _authz_contract_base_refs(calls: list[list[str]]) -> list[str]:
    refs = []
    for argv in calls:
        if "scripts/security/validate_authz_capability_contract.py" not in argv:
            continue
        for index, arg in enumerate(argv):
            if arg == "--base-ref":
                refs.append(argv[index + 1])
            elif arg.startswith("--base-ref="):
                refs.append(arg.removeprefix("--base-ref="))
    return refs


def test_quality_repo_contracts_passes_the_default_base_ref_to_the_authz_validator(
    tmp_path: Path,
) -> None:
    completed, calls = _run_make_target(tmp_path, "quality-repo-contracts", env={})
    assert completed.returncode == 0, completed.stderr
    assert _authz_contract_base_refs(calls) == ["HEAD"]


@pytest.mark.parametrize("payload", QUALITY_REPO_CONTRACT_PAYLOADS)
def test_quality_repo_contracts_never_executes_a_hostile_env_base_ref(
    tmp_path: Path, payload: str
) -> None:
    # The Lint workflow hands the dispatch base to make through the environment (review S4).
    completed, calls = _run_make_target(
        tmp_path, "quality-repo-contracts", env={"AUTHZ_CONTRACT_BASE_REF": payload}
    )
    assert not (tmp_path / "pwned").exists()
    assert completed.returncode == 0, completed.stderr
    assert _authz_contract_base_refs(calls) == [payload]


@pytest.mark.parametrize(
    "payload", [p for p in QUALITY_REPO_CONTRACT_PAYLOADS if "$" not in p]
)
def test_quality_repo_contracts_never_executes_a_hostile_command_line_base_ref(
    tmp_path: Path, payload: str
) -> None:
    # A `$` on make's own command line is make syntax by design; shell syntax must stay data.
    completed, calls = _run_make_target(
        tmp_path, "quality-repo-contracts", env={}, args=(f"AUTHZ_CONTRACT_BASE_REF={payload}",)
    )
    assert not (tmp_path / "pwned").exists()
    assert completed.returncode == 0, completed.stderr
    assert _authz_contract_base_refs(calls) == [payload]


@pytest.mark.parametrize("payload", QUALITY_REPO_CONTRACT_PAYLOADS)
def test_docker_lan_passes_a_hostile_ip_to_compose_as_one_literal_argument(
    tmp_path: Path, payload: str
) -> None:
    completed, calls = _run_make_target(tmp_path, "docker-lan", env={"IP": payload})
    assert not (tmp_path / "pwned").exists()
    assert completed.returncode == 0, completed.stderr
    assert calls == [["compose.sh", "up", "--lan", payload]]


def test_maintenance_workflow_keeps_backend_job_informational_only() -> None:
    text = MAINTENANCE_GOVERNANCE_WORKFLOW.read_text(encoding="utf-8")

    assert "backend-maintenance-informational:" in text
    assert "Backend Maintenance (Informational)" in text
    assert "continue-on-error: true" in text


def test_release_parity_contract_workflow_is_manual_only_and_keeps_contract_validators() -> (
    None
):
    text = RELEASE_PARITY_PR_WORKFLOW.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in text
    assert "pull_request:" not in text
    assert "continue-on-error" not in text
    for snippet in (
        "python3 scripts/check_docs_contract.py",
        "python3 scripts/security/validate_production_contract_docs.py",
        "python3 scripts/security/validate_workflow_pins.py",
        "python3 scripts/security/validate_repo_hardening.py",
        "python3 scripts/security/validate_deprecated_imports.py",
    ):
        assert snippet in text


def test_backend_postgres_workflow_uses_named_postgres_ci_contract() -> None:
    text = BACKEND_POSTGRES_WORKFLOW.read_text(encoding="utf-8")

    assert "make -f scripts/Makefile test-postgres-ci" in text
    assert "pytest -m postgres -q" not in text


def test_e2e_workflow_uses_canonical_health_route_and_no_fixed_sleep() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")
    start_backend = text[
        text.index("      - name: Start backend") : text.index(
            "      - name: Run E2E tests"
        )
    ]

    assert "sleep 10" not in text
    assert "http://localhost:8000/api/v1/readyz" in text
    assert "http://localhost:8000/health" not in text
    assert "E2E_SQLALCHEMY_ECHO: 'false'" in start_backend
    assert "ENABLE_SCHEDULER: 'true'" in start_backend
    assert "SCHEDULER_JOB_PROFILE: outbox_only" in start_backend
    assert "CORS_ORIGINS: '[\"http://localhost:5173\"]'" in start_backend


def test_e2e_workflow_has_manual_dispatch_and_no_path_ignore() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in text
    assert "paths-ignore:" not in text
    assert "paths_ignore:" not in text


def test_e2e_workflow_classifies_scope_before_expensive_playwright_steps() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")

    assert "id: e2e-scope" in text
    assert "run-e2e=false" in text
    assert "run-e2e=true" in text
    for path_pattern in (
        "backend/*",
        "frontend/*",
        "tests/frontend/e2e/*",
        "tests/frontend/contracts/*",
        "backend/scripts/seed_e2e_*",
        "scripts/install.sh",
        "scripts/dev.sh",
        "scripts/compose.sh",
        "scripts/Makefile",
        "docker-compose.yml",
        ".github/workflows/e2e.yml",
    ):
        assert path_pattern in text
    assert "needs.e2e-scope.outputs.run-e2e == 'true'" in text
    assert "needs.e2e-scope.outputs.run-e2e != 'true'" in text


def _run_e2e_scope_step(tmp_path: Path, changed: str, env: dict[str, str]) -> tuple[int, str]:
    """Run the E2E scope classifier's shell in a real two-commit checkout.

    HEAD changes only `changed`; `refs/remotes/origin/main` points at HEAD~1, and
    `{parent}` in an env value becomes HEAD~1's id. Returns the exit code and the
    step's `$GITHUB_OUTPUT`.
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "base")
    (tmp_path / changed).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / changed).write_text("changed\n", encoding="utf-8")
    _git(tmp_path, "add", changed)
    _git(tmp_path, "commit", "-q", "-m", "head")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    parent = _git(tmp_path, "rev-parse", "HEAD~1")
    assert parent
    step = next(
        step
        for step in _load_workflow_yaml(E2E_WORKFLOW)["jobs"]["e2e-scope"]["steps"]
        if step.get("id") == "e2e-scope"
    )
    # Event fields arrive only through the declared env (review: no `${{ }}` in run).
    declared = set(step["env"])
    assert declared == {"PR_BASE_REF", "PUSH_BEFORE_SHA"}
    output = tmp_path / "github-output.txt"
    completed = subprocess.run(
        ["bash", "-c", step["run"]],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "GITHUB_OUTPUT": str(output),
            **{name: "" for name in declared},
            **{name: value.replace("{parent}", parent) for name, value in env.items()},
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode, output.read_text(encoding="utf-8") if output.exists() else ""


@pytest.mark.parametrize(
    ("changed", "env", "expected"),
    [
        ("docs/notes.md", {"GITHUB_EVENT_NAME": "push", "PUSH_BEFORE_SHA": "{parent}"}, "false"),
        ("frontend/a.ts", {"GITHUB_EVENT_NAME": "push", "PUSH_BEFORE_SHA": "{parent}"}, "true"),
        ("docs/notes.md", {"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_REF": "main"}, "false"),
        ("backend/x.py", {"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_REF": "main"}, "true"),
        ("docs/notes.md", {"GITHUB_EVENT_NAME": "push", "PUSH_BEFORE_SHA": "0" * 40}, "true"),
        ("docs/notes.md", {"GITHUB_EVENT_NAME": "workflow_dispatch"}, "true"),
        # An unresolvable base fails closed to the full suite.
        ("docs/notes.md", {"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_REF": "absent"}, "true"),
    ],
    ids=["push-docs", "push-frontend", "pr-docs", "pr-backend", "new-branch", "dispatch", "pr-no-base"],
)
def test_e2e_scope_step_reads_event_fields_from_env(
    tmp_path: Path, changed: str, env: dict[str, str], expected: str
) -> None:
    returncode, output = _run_e2e_scope_step(tmp_path, changed, env)
    assert returncode == 0
    assert output == f"run-e2e={expected}\n"


@pytest.mark.parametrize(
    "before", ["--output={target}", "-x", "--cached"], ids=["output", "short", "cached"]
)
def test_e2e_scope_step_treats_option_shaped_push_base_as_data(
    tmp_path: Path, before: str
) -> None:
    # Bypass attempt: an option-shaped `before` must neither reach git as an
    # option (writing a file) nor narrow the scope; it fails closed to a full run.
    target = tmp_path / "written-by-git"
    returncode, output = _run_e2e_scope_step(
        tmp_path / "checkout",
        "docs/notes.md",
        {"GITHUB_EVENT_NAME": "push", "PUSH_BEFORE_SHA": before.format(target=target)},
    )
    assert returncode == 0
    assert output == "run-e2e=true\n"
    assert not target.exists()


def test_e2e_workflow_shards_serial_playwright_runs_behind_one_required_check() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")

    scope_job = text[text.index("  e2e-scope:") : text.index("  e2e-shards:")]
    shard_job = text[text.index("  e2e-shards:") : text.index("  e2e-tests:")]
    required_job = text[
        text.index("  e2e-tests:") : text.index("  production-profile-smoke:")
    ]

    assert "outputs:" in scope_job
    assert "run-e2e: ${{ steps.e2e-scope.outputs.run-e2e }}" in scope_job
    assert "needs: e2e-scope" in shard_job
    assert "matrix:" in shard_job
    assert "shard: [1, 2, 3, 4]" in shard_job
    assert "--workers=1" in shard_job
    assert "E2E_SHARD: ${{ matrix.shard }}" in shard_job
    assert '--shard="$E2E_SHARD/4"' in shard_job
    assert "if: always()" in shard_job
    assert "playwright-report-shard-${{ matrix.shard }}" in shard_job
    assert "test-artifacts-shard-${{ matrix.shard }}" in shard_job
    assert "name: Playwright E2E Tests" in required_job
    assert "needs: [e2e-scope, e2e-shards]" in required_job
    assert "if: always()" in required_job
    assert "needs.e2e-shards.result" in required_job


def test_e2e_workflow_caches_playwright_browsers_and_uses_shell_only_chromium() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")

    assert "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in text
    assert "path: ~/.cache/ms-playwright" in text
    assert (
        "key: playwright-${{ runner.os }}-${{ hashFiles('frontend/package-lock.json') }}"
        in text
    )
    assert "PLAYWRIGHT_BROWSERS_PATH: ~/.cache/ms-playwright" not in text
    assert "npx playwright install ffmpeg" in text
    assert "npx playwright install --with-deps --only-shell chromium" in text
    assert "npx playwright install --with-deps chromium" not in text


def test_e2e_workflow_prefers_system_chrome_with_bounded_browser_fallback() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")
    install_step = text[
        text.index("      - name: Install Playwright browsers") : text.index(
            "      - name: Start backend"
        )
    ]

    assert "id: system-chrome" in text
    assert "command -v google-chrome" in text
    assert "command -v google-chrome-stable" in text
    assert "steps.system-chrome.outputs.available != 'true'" in install_step
    assert "timeout-minutes: 8" in install_step
    run_step = text[
        text.index("      - name: Run E2E tests") : text.index(
            "      - name: Upload test results"
        )
    ]
    assert "npm run e2e:a11y:collect" in run_step
    assert "--project=ci" in run_step
    assert "--project=chromium" not in run_step
    assert "SYSTEM_CHROME_AVAILABLE: ${{ steps.system-chrome.outputs.available }}" in run_step
    assert 'if [ "$SYSTEM_CHROME_AVAILABLE" != "true" ]; then' in run_step
    assert "unset PLAYWRIGHT_CHROMIUM_CHANNEL" in run_step
    assert "PLAYWRIGHT_CHROMIUM_CHANNEL: chrome" in text
    required_job = text[
        text.index("  e2e-tests:") : text.index("  production-profile-smoke:")
    ]
    assert "validate-playwright-a11y-results.mjs" in required_job


def test_playwright_ci_project_allows_workflow_selected_chromium_channel() -> None:
    text = PLAYWRIGHT_CONFIG.read_text(encoding="utf-8")

    assert "PLAYWRIGHT_CHROMIUM_CHANNEL" in text
    assert "process.env.PLAYWRIGHT_CHROMIUM_CHANNEL" in text
    assert "process.platform === 'darwin'" not in text


def test_e2e_workflow_allows_full_suite_runtime_headroom() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")
    playwright_job = text[
        text.index("  e2e-shards:") : text.index("  e2e-tests:")
    ]

    assert "timeout-minutes: 60" in playwright_job
    assert "timeout-minutes: 45" not in playwright_job


def test_e2e_workflow_defines_production_profile_smoke_lane() -> None:
    text = E2E_WORKFLOW.read_text(encoding="utf-8")

    assert "production-profile-smoke:" in text
    for snippet in (
        "DEBUG: 'false'",
        "MOCK_AUTH_ENABLED: 'false'",
        "AUTH_MODE: microsoft_sso",
        "DIRECTORY_PROVIDER: graph",
        "ENTRA_JIT_PROVISIONING_ENABLED: 'false'",
        "AUTH_SSO_ALLOW_EMAIL_LINK: 'false'",
        "REFRESH_TOKEN_MIGRATION_GRACE: 'false'",
        "ACCESS_TOKEN_EXPIRE_MINUTES: '30'",
        "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES: '15'",
        "REDIS_URL: redis://localhost:6379/0",
        "image: redis:7@sha256:",
        'assert set(payload) == {"status", "ready", "database", "redis", '
        '"scheduler_role", "scheduler_status", "external_directory"}',
        'assert payload["redis"] == "connected"',
        'assert payload["external_directory"] == "unchecked"',
    ):
        assert snippet in text


def test_security_workflow_runs_container_scan_in_pull_requests() -> None:
    text = SECURITY_WORKFLOW.read_text(encoding="utf-8")

    assert "pull_request:" in text
    assert "container-security:" in text
    assert (
        "if: github.event_name == 'push' || github.event_name == 'schedule'" not in text
    )


def test_grype_workflow_enforces_policy_expiry_before_scanning(tmp_path: Path) -> None:
    import subprocess
    import sys
    from datetime import UTC, datetime, timedelta

    import yaml

    workflow = yaml.safe_load(SECURITY_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["container-security"]["steps"]
    names = [step.get("name") for step in steps]
    check = steps[names.index("Validate Grype policy and expiry")]
    assert names.index("Validate Grype policy and expiry") < names.index("Run Grype on Backend SBOM")
    assert not check.get("continue-on-error") and "if" not in check
    command = next(line.split() for line in check["run"].splitlines() if "--policy" in line)
    expired = tmp_path / "expired.yaml"
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    # Exercise expiration even when the real policy has no active exceptions.
    # The documented example supplies a complete narrow suppression fixture.
    example = GRYPE_IGNORE.read_text(encoding="utf-8").split("# Example:\n", maxsplit=1)[1]
    example = example.split("\n\nignore:", maxsplit=1)[0]
    text = "\n".join(line.removeprefix("# ") for line in example.splitlines())
    text = re.sub(r"expires-on: \d{4}-\d{2}-\d{2}", f"expires-on: {yesterday}", text)
    expired.write_text(text)
    command[0] = sys.executable
    command[-1] = str(expired)
    result = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True)
    assert result.returncode != 0 and "expired" in result.stderr.lower()


def test_backend_dockerfile_pins_python_alpine_base_digest() -> None:
    text = BACKEND_DOCKERFILE.read_text(encoding="utf-8")
    digests = set(re.findall(r"FROM python:3\.13\.18-alpine3\.24@sha256:([0-9a-f]{64})", text))

    assert digests == {
        "9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e"
    }
    digest = digests.pop()
    assert text.count(f"FROM python:3.13.18-alpine3.24@sha256:{digest}") == 2
    assert re.findall(r"^FROM scratch AS (\S+)", text, re.MULTILINE) == ["runtime", "dbtasks"]
    assert not re.search(
        r"FROM python:[^\s@]+\s", text
    ), "unpinned base image stage found"


def test_security_workflow_audits_runtime_python_requirements() -> None:
    text = SECURITY_WORKFLOW.read_text(encoding="utf-8")

    assert "requirements-runtime.txt" in text
    assert "../scripts/security/ci_health.py run-python-audit --workdir ." in text
    assert "pip-audit -r requirements-runtime.txt" not in text


# Reviewed FastAPI pin (#224): MAL-2026-4750 named only the 0.136.3 release, whose
# `standard` extra added `fastar`. Moving this pin needs a fresh upstream review.
REVIEWED_FASTAPI_PIN = "fastapi==0.168.0"


def test_backend_runtime_fastapi_pin_avoids_mal_2026_4750() -> None:
    runtime_lines = [
        raw_line.split("#", 1)[0].strip()
        for raw_line in RUNTIME_REQUIREMENTS.read_text(encoding="utf-8").splitlines()
    ]
    active_runtime_lines = [line for line in runtime_lines if line]
    allowlist_text = PIP_AUDIT_ALLOWLIST.read_text(encoding="utf-8")

    fastapi_lines = [
        line for line in active_runtime_lines if re.match(r"fastapi\b", line, re.I)
    ]
    assert fastapi_lines == [REVIEWED_FASTAPI_PIN]
    assert "fastapi==0.136.3" not in active_runtime_lines
    assert "MAL-2026-4750" not in allowlist_text

    manifests = sorted((REPO_ROOT / "backend").glob("requirements*.txt"))
    manifests += sorted((REPO_ROOT / "backend" / "locks").glob("*/*.lock"))
    assert any(path.suffix == ".lock" for path in manifests)
    for manifest_path in manifests:
        manifest_text = manifest_path.read_text(encoding="utf-8").lower()
        assert "fastapi[standard]" not in manifest_text
        assert "fastar" not in manifest_text
        assert "fastapi==0.136.3" not in manifest_text


def test_ci_health_python_audit_manifest_interface_covers_runtime_requirements() -> (
    None
):
    module = _load_ci_health_module()

    manifests = module.python_audit_manifests()

    assert [manifest.path.as_posix() for manifest in manifests] == [
        "backend/requirements.txt",
        "backend/requirements-runtime.txt",
        "backend/requirements-dev-constraints.txt",
        "backend/locks/cpython313-alpine324-x86_64/requirements-runtime.lock",
        "backend/locks/cpython313-alpine324-x86_64/requirements-dbtasks.lock",
        "backend/locks/cpython313-alpine324-x86_64/requirements-pip.lock",
    ]
    assert [manifest.report_name for manifest in manifests] == [
        "pip-audit-report.json",
        "pip-audit-runtime-report.json",
        "pip-audit-dev-lock-report.json",
        "pip-audit-runtime-lock-report.json",
        "pip-audit-dbtasks-lock-report.json",
        "pip-audit-pip-lock-report.json",
    ]


@pytest.mark.parametrize(
    "failed_manifest",
    [None, "requirements.txt", "requirements-dev-constraints.txt", "requirements-runtime.lock"],
)
def test_python_audit_collects_every_report_and_preserves_failures(
    tmp_path: Path, monkeypatch, failed_manifest: str | None
) -> None:
    import json
    import subprocess

    module = _load_ci_health_module()
    audited = []

    def run_audit(args, *, cwd, check):
        assert not check
        manifest = Path(args[args.index("-r") + 1]).name
        audited.append(manifest)
        if manifest == "requirements-dev-constraints.txt" or manifest.endswith(".lock"):
            assert "--no-deps" in args and "--disable-pip" in args
        result = int(manifest == failed_manifest)
        if "--output" in args:
            Path(args[args.index("--output") + 1]).write_text(
                json.dumps({"dependencies": [], "returncode": result})
            )
        return subprocess.CompletedProcess(args, result)

    monkeypatch.setattr(module.process, "run", run_audit)
    assert module.run_python_audit(tmp_path) == int(failed_manifest is not None)
    assert len(audited) == 12
    for manifest in module.python_audit_manifests():
        report = json.loads((tmp_path / manifest.report_name).read_text())
        assert report["returncode"] == int(manifest.path.name == failed_manifest)


def test_security_workflow_gitleaks_parse_gate_invokes_shell_once() -> None:
    text = SECURITY_WORKFLOW.read_text(encoding="utf-8")

    assert "--entrypoint /bin/sh" in text
    assert "\\\n            -lc 'mkdir -p /tmp/gitleaks-empty" in text
    assert "\\\n            sh -lc 'mkdir -p /tmp/gitleaks-empty" not in text


def test_gitleaks_approved_ignores_are_exact_fingerprints() -> None:
    ignored_fingerprints = [
        raw_line.strip()
        for raw_line in GITLEAKS_IGNORE.read_text(encoding="utf-8").splitlines()
        if raw_line.strip() and not raw_line.lstrip().startswith("#")
    ]
    # A fingerprint without a commit would mask future values on the same line.
    assert len(ignored_fingerprints) == len(set(ignored_fingerprints))
    for fingerprint in ignored_fingerprints:
        assert re.fullmatch(
            r"[0-9a-f]{40}:[^:\n]+:(generic-api-key|private-key):[1-9][0-9]*",
            fingerprint,
        )
    reviewed = "\n".join(sorted(ignored_fingerprints)).encode()
    assert hashlib.sha256(reviewed).hexdigest() == GITLEAKS_HISTORY_SHA256


def test_security_workflow_keeps_scheduled_full_history_gitleaks_scan() -> None:
    text = SECURITY_WORKFLOW.read_text(encoding="utf-8")
    secrets_job = text[text.index("secrets-detection:") :]

    assert "schedule:" in text
    assert "fetch-depth: 0" in secrets_job
    assert "uses: gitleaks/gitleaks-action@" in secrets_job
    assert "GITLEAKS_CONFIG: .gitleaks.toml" in secrets_job
    assert "--log-opts=-1" not in secrets_job


def test_security_workflow_scans_the_actual_dbtasks_target() -> None:
    import yaml

    workflow = yaml.safe_load(SECURITY_WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["dbtasks-container-security"]
    assert not job.get("continue-on-error", False)
    steps = {step.get("name"): step for step in job["steps"] if step.get("name")}
    assert "--target dbtasks -t riskhub-dbtasks:scan" in steps[
        "Build Backend DB Tasks Image"
    ]["run"]
    trivy = steps["Run Trivy on Backend DB Tasks"]
    assert not trivy.get("continue-on-error", False)
    assert trivy["with"]["image-ref"] == "riskhub-dbtasks:scan"
    assert trivy["with"]["severity"] == "CRITICAL,HIGH"
    assert trivy["with"]["exit-code"] == "1"
    grype = steps["Generate and Scan Backend DB Tasks SBOM"]
    assert not grype.get("continue-on-error", False)
    # The inventory and fix evidence must use the exact image inspected by Trivy.
    assert "image_id=$(docker image inspect --format '{{.Id}}' riskhub-dbtasks:scan)" in grype["run"]
    assert 'docker image tag "$image_id" "riskhub-cpython:${image_id#sha256:}"' in grype["run"]
    assert '"riskhub-cpython:${image_id#sha256:}" -o json > sbom-dbtasks.json' in grype["run"]
    assert 'cpython_vex.py "$image_id" sbom-dbtasks.json cpython-dbtasks.vex.json' in grype["run"]
    assert "--vex /repo/cpython-dbtasks.vex.json" in grype["run"]
    assert "sbom:/repo/sbom-dbtasks.json" in grype["run"]
    assert "--fail-on high" in grype["run"]
    assert steps["Upload DB Tasks Container Security Reports"]["with"][
        "if-no-files-found"
    ] == "error"


def test_security_workflow_trivy_scans_share_one_explicit_scanner_version() -> None:
    import yaml

    workflow = yaml.safe_load(SECURITY_WORKFLOW.read_text(encoding="utf-8"))
    trivy_steps = [
        step
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("aquasecurity/trivy-action@")
    ]

    assert len(trivy_steps) == 3
    assert len({step["uses"] for step in trivy_steps}) == 1
    versions = {step.get("with", {}).get("version") for step in trivy_steps}
    assert len(versions) == 1
    (version,) = versions
    # The action default lags upstream fixes; scan with an explicit release.
    assert isinstance(version, str)
    assert re.fullmatch(r"v\d+\.\d+\.\d+", version)


def test_gitleaks_uses_the_default_rules_without_current_tree_exemptions() -> None:
    config = tomllib.loads(GITLEAKS_CONFIG.read_text(encoding="utf-8"))
    config.pop("title", None)
    assert config == {"extend": {"useDefault": True}}


def test_public_leak_audit_uses_readiness_scanner_pin() -> None:
    readiness = PROD_READINESS_PHASES.read_text(encoding="utf-8")
    audit = PUBLIC_LEAK_AUDIT.read_text(encoding="utf-8")
    image = re.search(r'^GITLEAKS_IMAGE = "([^"]+)"', readiness, re.MULTILINE)
    assert image is not None
    assert "${GITLEAKS_IMAGE:-" + image.group(1) + "}" in audit
    assert image.group(1) in SECURITY_WORKFLOW.read_text(encoding="utf-8")
    assert "--source . --no-git" in audit


def test_maintenance_governance_workflow_owns_docs_and_maintenance_only_gates() -> None:
    text = MAINTENANCE_GOVERNANCE_WORKFLOW.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in text
    assert "docs-topology-consistency" in text
    assert "validate_lint_ratchet_docs.py" in text
    assert "python3 scripts/tools/suppression_budget.py" in text
    assert "npm run quality:debt -- --report-json" in text
    assert "npm run cleanup:deadcode" in text
    assert "mypy --config-file mypy.ini app" in text


def test_startup_smoke_workflow_asserts_health_schema_headers_and_docs_exposure() -> (
    None
):
    scheduled_text = STARTUP_SMOKE_WORKFLOW.read_text(encoding="utf-8")
    pr_text = STARTUP_SMOKE_PR_WORKFLOW.read_text(encoding="utf-8")
    action_text = STARTUP_SMOKE_ACTION.read_text(encoding="utf-8")

    assert "pull_request:" not in scheduled_text
    assert "workflow_dispatch:" in scheduled_text
    assert "schedule:" in scheduled_text
    assert "ref: ${{ github.sha }}" in scheduled_text
    assert "name: Docker Onboarding Smoke (Scheduled)" in scheduled_text

    assert "pull_request:" in pr_text
    assert 'branches: [main, develop, "feat/identity-group-*"]' in pr_text
    assert "ref: ${{ github.event.pull_request.head.sha }}" in pr_text
    assert "name: Docker Onboarding Smoke\n" in pr_text

    for text, artifact_name in (
        (scheduled_text, "startup-smoke"),
        (pr_text, "startup-smoke-pr"),
    ):
        assert "uses: ./.github/actions/docker-onboarding-smoke" in text
        assert f"artifact-name: {artifact_name}" in text

    for snippet in (
        'assert set(readyz) == {"ready", "database", "redis", '
        '"scheduler_role", "scheduler_status", "external_directory"}',
        'assert set(health) == {"status", "ready", "database", "redis", '
        '"scheduler_role", "scheduler_status", "external_directory"}',
        'assert readyz["external_directory"] == "unchecked"',
        'assert health["external_directory"] == "unchecked"',
        "grep -qi '^x-frame-options: DENY'",
        "grep -qi '^content-security-policy:'",
        "grep -q '<script type=\"module\"'",
        "grep -q 'Swagger UI'",
    ):
        assert snippet in action_text
