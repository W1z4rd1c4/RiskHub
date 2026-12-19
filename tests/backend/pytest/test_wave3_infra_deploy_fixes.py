"""Regression tests covering Wave 3 CI/CD, container, deployment, and ops audit fixes (F-1..F-29)."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
import yaml

from app.core.client_ip import ClientIPResolver

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy.sh"
RENDERER = REPO_ROOT / "scripts" / "deploy" / "lib" / "render.py"
LINUX_LIB = REPO_ROOT / "scripts" / "deploy" / "lib" / "linux.sh"
PROD_DIR = REPO_ROOT / "scripts" / "prod"
DB_PROBE = PROD_DIR / "lib" / "db_probe.py"
WATCHDOG_SCRIPT = REPO_ROOT / "scripts" / "run_playwright_with_watchdog.sh"
DEV_SCRIPT = REPO_ROOT / "scripts" / "dev.sh"
BUILD_BUNDLE_SCRIPT = REPO_ROOT / "scripts" / "release" / "build_linux_bundle.sh"


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _write_deploy_fixtures(root: Path, **config_overrides: str) -> tuple[Path, Path]:
    config_path = root / "riskhub.env"
    secret_dir = root / "secrets"
    secret_dir.mkdir(parents=True, exist_ok=True)
    secret_dir.chmod(0o750)
    values = {
        "PUBLIC_URL": "https://riskhub.example.com",
        "ENTRA_TENANT_ID": "00000000-0000-0000-0000-000000000000",
        "ENTRA_CLIENT_ID": "11111111-1111-1111-1111-111111111111",
        "BOOTSTRAP_ADMIN_EMAIL": "admin@example.com",
        "BOOTSTRAP_CRO_EMAIL": "cro@example.com",
        "API_WORKERS": "4",
        "FRONTEND_BIND_PORT": "18081",
    }
    values.update(config_overrides)
    config_path.write_text(
        "\n".join(f"{k}={v}" for k, v in values.items()) + "\n",
        encoding="utf-8",
    )
    secrets = {
        "database_url": "postgresql+asyncpg://riskhub:secret@postgres.example.com:5432/riskhub\n",
        "secret_key": "0123456789abcdef0123456789abcdef\n",
        "redis_password": "redis-secret-value\n",
        "entra_client_secret": "entra-client-secret\n",
    }
    for name, content in secrets.items():
        path = secret_dir / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o440)
    return config_path, secret_dir


def _parse_env(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, value = stripped.split("=", 1)
        parsed[key] = value
    return parsed


# ---------------------------------------------------------------------------
# F-1: release.yml permissions, parity gate alignment, identity_restore.py, needs
# ---------------------------------------------------------------------------


def test_f1_release_workflow_permissions_parity_gate_and_bundle_inventory() -> None:
    workflow = _load_yaml(WORKFLOWS_DIR / "release.yml")
    assert workflow["permissions"] == {"contents": "read"}

    jobs = workflow["jobs"]
    assert jobs["docker-images"]["permissions"] == {
        "contents": "read",
        "packages": "write",
    }
    assert jobs["create-release"]["permissions"] == {"contents": "write"}
    assert "release-parity-gate" in jobs["create-release"]["needs"]

    parity_steps = jobs["release-parity-gate"]["steps"]
    step_names = [step.get("name") for step in parity_steps]
    assert "Install matching Playwright Chromium" in step_names
    assert "Bind audit database to the disposable Docker bridge" in step_names
    assert "Prepare process-only fixture group shell" in step_names

    audit_step = next(step for step in parity_steps if step.get("name") == "Run full release parity audit")
    assert audit_step.get("shell") == "riskhub-audit-shell {0}"

    upload_step = next(step for step in parity_steps if step.get("name") == "Upload parity artifacts")
    upload_paths = upload_step["with"]["path"].splitlines()
    for excluded in ("!**/tmp/**", "!**/secrets/**", "!**/*.env"):
        assert excluded in upload_paths
    assert upload_step["with"]["if-no-files-found"] == "error"

    verify_step = next(
        step
        for step in jobs["verify-linux-bundle"]["steps"]
        if step.get("name") == "Verify bundle contents and offline installability"
    )
    assert '"identity_restore.py"' in verify_step["run"]
    assert "requirements-constraints.txt" in verify_step["run"]


# ---------------------------------------------------------------------------
# F-2: security.yml least-privilege permissions & Redis Trivy scan
# ---------------------------------------------------------------------------


def test_f2_security_workflow_scopes_security_events_and_scans_redis() -> None:
    workflow = _load_yaml(WORKFLOWS_DIR / "security.yml")
    assert workflow["permissions"] == {"contents": "read"}

    jobs = workflow["jobs"]
    assert jobs["container-security"]["permissions"] == {
        "contents": "read",
        "security-events": "write",
    }
    for job_id, job in jobs.items():
        if job_id != "container-security":
            assert "security-events" not in (job.get("permissions") or {}), job_id

    dbtasks_step_list = jobs["dbtasks-container-security"]["steps"]
    dbtasks_step_names = [step.get("name") for step in dbtasks_step_list]
    dbtasks_steps = {step.get("name"): step for step in dbtasks_step_list if step.get("name")}
    assert "Set up Docker Buildx" in dbtasks_steps
    assert dbtasks_step_names.index("Set up Docker Buildx") < dbtasks_step_names.index("Build Backend DB Tasks Image")
    assert dbtasks_step_names.index("Set up Docker Buildx") < dbtasks_step_names.index("Build Redis Image")
    assert "docker buildx create" in dbtasks_steps["Set up Docker Buildx"]["run"]
    assert "Build Redis Image" in dbtasks_steps
    assert dbtasks_steps["Build Redis Image"].get("if") == "${{ !cancelled() }}"
    assert "docker/redis/Dockerfile" in dbtasks_steps["Build Redis Image"]["run"]
    assert "Run Trivy on Redis" in dbtasks_steps
    redis_scan = dbtasks_steps["Run Trivy on Redis"]
    assert redis_scan.get("if") == "${{ !cancelled() }}"
    assert redis_scan["uses"].startswith("aquasecurity/trivy-action@")
    assert redis_scan["with"]["version"] == "v0.77.0"
    assert redis_scan["with"]["image-ref"] == "riskhub-redis:scan"
    assert redis_scan["with"]["format"] == "sarif"
    assert redis_scan["with"]["output"] == "trivy-redis.sarif"
    assert redis_scan["with"]["scanners"] == "vuln"
    assert redis_scan["with"]["severity"] == "CRITICAL,HIGH"
    assert redis_scan["with"]["limit-severities-for-sarif"] is True
    assert redis_scan["with"]["exit-code"] == "1"
    assert "trivy-redis.sarif" in dbtasks_steps["Verify DB Tasks Security Evidence Files"]["run"]
    assert "trivy-redis.sarif" in dbtasks_steps["Upload DB Tasks Container Security Reports"]["with"]["path"]


# ---------------------------------------------------------------------------
# F-3: e2e.yml permissions & concurrency
# ---------------------------------------------------------------------------


def test_f3_e2e_workflow_declares_read_only_permissions_and_concurrency() -> None:
    workflow = _load_yaml(WORKFLOWS_DIR / "e2e.yml")
    assert workflow["permissions"] == {"contents": "read"}
    concurrency = workflow["concurrency"]
    assert isinstance(concurrency, dict)
    assert "group" in concurrency
    assert "cancel-in-progress" in concurrency


# ---------------------------------------------------------------------------
# F-4: maintenance-governance.yml paths + consistent Ruff target
# ---------------------------------------------------------------------------


def test_f4_maintenance_governance_triggers_on_frontend_src_and_aligns_ruff() -> None:
    workflow = _load_yaml(WORKFLOWS_DIR / "maintenance-governance.yml")
    triggers = workflow.get("on", workflow.get(True))
    assert "frontend/src/**" in triggers["pull_request"]["paths"]

    ruff_step = next(
        step
        for step in workflow["jobs"]["backend-maintenance-informational"]["steps"]
        if step.get("name") == "Run full backend Ruff report (informational)"
    )
    assert "cd backend" in ruff_step["run"]
    assert "ruff check --config ruff.toml app ../tests/backend/pytest scripts" in ruff_step["run"]


# ---------------------------------------------------------------------------
# F-5: backend-postgres.yml expanded Postgres suite coverage
# ---------------------------------------------------------------------------


def test_f5_backend_postgres_workflow_expands_postgres_regression_coverage() -> None:
    workflow = _load_yaml(WORKFLOWS_DIR / "backend-postgres.yml")
    steps = workflow["jobs"]["postgres-tests"]["steps"]
    commands = "\n".join(step.get("run", "") for step in steps)
    assert "make -f scripts/Makefile test-postgres-ci" in commands

    expanded = next(
        step
        for step in steps
        if step.get("name") == "Run critical auth, RBAC, audit, outbox, and approval Postgres regressions"
    )
    test_files = re.findall(r"\.\./(tests/backend/pytest/test_[A-Za-z0-9_]+\.py)", expanded["run"])
    assert len(test_files) >= 10
    for rel_path in test_files:
        assert (REPO_ROOT / rel_path).is_file(), f"Missing test file referenced by backend-postgres.yml: {rel_path}"


# ---------------------------------------------------------------------------
# F-7: Remove obsolete --legacy-peer-deps across Docker/dev/audit
# ---------------------------------------------------------------------------


def test_f7_no_legacy_peer_deps_in_dockerfile_dev_script_or_audit_phases() -> None:
    for rel in (
        "frontend/Dockerfile",
        "scripts/dev.sh",
        "scripts/security/prod_readiness_audit/phases.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "--legacy-peer-deps" not in text, rel
    assert "RUN npm ci --include=dev\n" in (REPO_ROOT / "frontend/Dockerfile").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# F-8: backend/Dockerfile single pip bootstrap & .dockerignore
# ---------------------------------------------------------------------------


def test_f8_backend_dockerfile_deduplicates_pip_and_dockerignore_excludes_tests_and_env() -> None:
    dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.count("-r requirements-pip.lock") == 1
    assert dockerfile.count("COPY locks/cpython313-alpine324-x86_64/requirements-pip.lock") == 1
    assert "FROM builder-base AS builder-cpython\n" in dockerfile
    assert "FROM builder-base AS builder-pip\n" in dockerfile
    assert "FROM builder-pip AS builder-runtime\n" in dockerfile
    assert "FROM builder-pip AS builder-dbtasks\n" in dockerfile
    builder_base = dockerfile.split("AS builder-base\n", 1)[1].split("FROM builder-base AS builder-cpython\n", 1)[0]
    assert "requirements-pip.lock" not in builder_base

    dockerignore_lines = {
        line.strip()
        for line in (REPO_ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "tests/" in dockerignore_lines
    assert ".env" in dockerignore_lines
    assert ".env.*" in dockerignore_lines


# ---------------------------------------------------------------------------
# F-9 & F-10: dependabot /docker/redis, pinned audit images, CI Postgres 16
# ---------------------------------------------------------------------------


def test_f9_dependabot_covers_redis_docker_and_phases_pins_audit_images() -> None:
    dependabot = _load_yaml(REPO_ROOT / ".github" / "dependabot.yml")
    redis_entries = [
        entry
        for entry in dependabot["updates"]
        if entry.get("package-ecosystem") == "docker" and entry.get("directory") == "/docker/redis"
    ]
    assert len(redis_entries) == 1
    assert redis_entries[0]["cooldown"]["default-days"] >= 7

    phases_text = (REPO_ROOT / "scripts/security/prod_readiness_audit/phases.py").read_text(encoding="utf-8")
    assert re.search(r"postgres:16@sha256:[0-9a-f]{64}", phases_text)
    assert re.search(r"registry:2@sha256:[0-9a-f]{64}", phases_text)
    assert not re.search(r"postgres:16(?![@])", phases_text)
    assert not re.search(r"registry:2(?![@])", phases_text)


def test_f10_all_ci_workflows_use_digest_pinned_postgres_16() -> None:
    postgres_images: list[tuple[str, str]] = []
    for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        text = wf_path.read_text(encoding="utf-8")
        assert "postgres:15" not in text, f"{wf_path.name} still references postgres:15"
        workflow = yaml.safe_load(text)
        for job in (workflow.get("jobs") or {}).values():
            for service in (job.get("services") or {}).values():
                image = str(service.get("image", ""))
                if image.startswith("postgres:"):
                    postgres_images.append((wf_path.name, image))

    assert postgres_images, "Expected postgres service definitions in CI workflows"
    for wf_name, image in postgres_images:
        assert re.fullmatch(r"postgres:16@sha256:[0-9a-f]{64}", image), (wf_name, image)


# ---------------------------------------------------------------------------
# F-11: Exact protobuf pin & constrained Linux bundle wheelhouse
# ---------------------------------------------------------------------------


def test_f11_requirements_runtime_pins_protobuf_and_bundle_script_uses_constraints() -> None:
    runtime_reqs = (REPO_ROOT / "backend" / "requirements-runtime.txt").read_text(encoding="utf-8")
    assert "protobuf==7.37.0" in runtime_reqs.splitlines()
    assert "protobuf>=" not in runtime_reqs

    bundle_script = BUILD_BUNDLE_SCRIPT.read_text(encoding="utf-8")
    assert '-c "${REPO_ROOT}/backend/requirements-dev-constraints.txt"' in bundle_script
    assert "requirements-constraints.txt" in bundle_script


# ---------------------------------------------------------------------------
# F-12: BuildKit layer caching in security.yml and release.yml
# ---------------------------------------------------------------------------


def test_f12_security_and_release_workflows_enable_buildkit_caching() -> None:
    for wf_name, expected_jobs in (
        ("security.yml", ("container-security", "dbtasks-container-security", "zap-dast")),
        ("release.yml", ("docker-images",)),
    ):
        workflow = _load_yaml(WORKFLOWS_DIR / wf_name)
        for job_id in expected_jobs:
            steps = workflow["jobs"][job_id]["steps"]
            assert any(str(s.get("uses", "")).startswith("actions/cache@") for s in steps), (wf_name, job_id)
            run_text = "\n".join(s.get("run", "") for s in steps)
            assert "docker buildx create" in run_text, (wf_name, job_id)
            assert "--cache-from" in run_text and "--cache-to" in run_text, (wf_name, job_id)
            for line in run_text.splitlines():
                if "--cache-to" in line:
                    assert line.strip().startswith("docker buildx build "), (wf_name, job_id, line)


# ---------------------------------------------------------------------------
# F-17: scripts/deploy.sh secrets_edit resists command injection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "malicious_editor",
    [
        "true; touch {marker}",
        "true && touch {marker}",
        "true | touch {marker}",
        "true $(touch {marker})",
        "true `touch {marker}`",
    ],
)
def test_f17_secrets_edit_rejects_shell_injection_in_editor(tmp_path: Path, malicious_editor: str) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    marker = tmp_path / "pwned"
    editor_value = malicious_editor.format(marker=marker)

    result = subprocess.run(
        [
            "bash",
            str(DEPLOY_SCRIPT),
            "secrets-edit",
            "--target",
            "docker",
            "--config",
            str(config_path),
            "--secret-dir",
            str(secret_dir),
            "--yes",
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "EDITOR": editor_value, "VISUAL": ""},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert not marker.exists(), "Shell injection executed via EDITOR!"
    assert "Unsupported shell metacharacters" in result.stderr


def test_f17_secrets_edit_allows_multi_arg_editor_without_bash_lc(tmp_path: Path) -> None:
    deploy_text = DEPLOY_SCRIPT.read_text(encoding="utf-8")
    secrets_edit_body = deploy_text.split("secrets_edit() (", 1)[1].split("\n)\n", 1)[0]
    assert "bash -lc" not in secrets_edit_body

    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    result = subprocess.run(
        [
            "bash",
            str(DEPLOY_SCRIPT),
            "secrets-edit",
            "--target",
            "docker",
            "--config",
            str(config_path),
            "--secret-dir",
            str(secret_dir),
            "--dry-run",
            "--yes",
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "EDITOR": "env --", "VISUAL": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "+ env -- " in result.stdout


def test_f17_secrets_edit_cleans_up_workspace_on_editor_failure_blank_secret_sigint_and_bad_quoting(
    tmp_path: Path,
) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    base_cmd = [
        "bash",
        str(DEPLOY_SCRIPT),
        "secrets-edit",
        "--target",
        "docker",
        "--config",
        str(config_path),
        "--secret-dir",
        str(secret_dir),
        "--yes",
    ]

    # 1. Invalid quoting in EDITOR fails cleanly (python3 exit status not masked by mapfile).
    bad_quote = subprocess.run(
        base_cmd,
        cwd=REPO_ROOT,
        env={**os.environ, "EDITOR": "nano 'unclosed", "VISUAL": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_quote.returncode != 0
    assert "Invalid EDITOR/VISUAL quoting" in bad_quote.stderr
    assert not list(tmp_path.glob(".riskhub-secrets-edit.*"))

    # 2. EDITOR=false leaves zero temp workspaces behind.
    editor_fail = subprocess.run(
        base_cmd,
        cwd=REPO_ROOT,
        env={**os.environ, "EDITOR": "false", "VISUAL": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert editor_fail.returncode != 0
    assert not list(tmp_path.glob(".riskhub-secrets-edit.*"))

    # 3. Blank required secret causing die leaves zero temp workspaces behind.
    blanker = tmp_path / "blank-editor.sh"
    blanker.write_text("#!/usr/bin/env bash\n: > \"$1\"\n", encoding="utf-8")
    blanker.chmod(0o755)
    blank_res = subprocess.run(
        base_cmd,
        cwd=REPO_ROOT,
        env={**os.environ, "EDITOR": str(blanker), "VISUAL": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert blank_res.returncode != 0
    assert "DATABASE_URL is required" in blank_res.stderr
    assert not list(tmp_path.glob(".riskhub-secrets-edit.*"))

    # 4. SIGINT while editor is running leaves zero temp workspaces behind.
    ready_marker = tmp_path / "editor-ready"
    slow_editor = tmp_path / "slow-editor.sh"
    slow_editor.write_text(
        f"#!/usr/bin/env bash\nprintf '%s' \"$1\" > {str(ready_marker)!r}\nsleep 30\n",
        encoding="utf-8",
    )
    slow_editor.chmod(0o755)
    proc = subprocess.Popen(
        base_cmd,
        cwd=REPO_ROOT,
        env={**os.environ, "EDITOR": str(slow_editor), "VISUAL": ""},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        for _ in range(100):
            if ready_marker.is_file() and ready_marker.read_text(encoding="utf-8").strip():
                break
            time.sleep(0.05)
        assert ready_marker.is_file(), "Editor never started"
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
    assert proc.returncode != 0
    assert not list(tmp_path.glob(".riskhub-secrets-edit.*"))


# ---------------------------------------------------------------------------
# F-18: Linux deploy lock, nginx pre-copy validation, pre-activation recovery, rollback config re-render
# ---------------------------------------------------------------------------


def test_f18_linux_deploy_lock_unified_path_stale_recovery_and_trap_order(tmp_path: Path) -> None:
    linux_text = LINUX_LIB.read_text(encoding="utf-8")
    # Single unified lock path (never split .lock vs .lock.d based on -w).
    assert ".riskhub-linux-deploy.lock.d" in linux_text
    assert ".riskhub-linux-deploy.lock\"" not in linux_text

    # Both linux_deploy_or_upgrade and linux_rollback register EXIT/INT/TERM traps BEFORE acquiring the lock.
    for fn_name in ("linux_deploy_or_upgrade", "linux_rollback"):
        fn_body = linux_text.split(f"{fn_name}() (", 1)[1].split("\n)\n", 1)[0]
        assert fn_body.index("trap '") < fn_body.index("linux_acquire_deploy_lock"), fn_name
        assert "trap 'exit 130' INT" in fn_body, fn_name
        assert "trap 'exit 143' TERM" in fn_body, fn_name

    # 1. Active lock holder blocks concurrent acquirer on the unified lock path.
    ready_file = tmp_path / "lock-held"
    holder_script = (
        f'source "{REPO_ROOT}/scripts/deploy/lib/common.sh"\n'
        f'source "{LINUX_LIB}"\n'
        "DRY_RUN=false\n"
        f'LINUX_RELEASES_DIR="{tmp_path}/releases"\n'
        "trap 'linux_release_deploy_lock' EXIT\n"
        "trap 'exit 143' TERM\n"
        "linux_acquire_deploy_lock\n"
        f'touch "{ready_file}"\n'
        "sleep 15\n"
    )
    holder = subprocess.Popen(
        ["bash", "-euo", "pipefail", "-c", holder_script],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        for _ in range(100):
            if ready_file.exists():
                break
            time.sleep(0.05)
        assert ready_file.exists(), "Lock holder did not acquire lock"
        lock_dir = tmp_path / ".riskhub-linux-deploy.lock.d"
        assert lock_dir.is_dir()

        contender_script = (
            f'source "{REPO_ROOT}/scripts/deploy/lib/common.sh"\n'
            f'source "{LINUX_LIB}"\n'
            "DRY_RUN=false\n"
            f'LINUX_RELEASES_DIR="{tmp_path}/releases"\n'
            "linux_acquire_deploy_lock\n"
        )
        result = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", contender_script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "already in progress" in result.stderr
        assert lock_dir.is_dir(), "Failed contender must not remove active lock"

        # Non-writable parent (simulated non-root sudo) hits the EXACT SAME lock dir.
        ro_parent = tmp_path / "ro-opt"
        ro_parent.mkdir()
        ro_lock = ro_parent / ".riskhub-linux-deploy.lock.d"
        ro_lock.mkdir()
        (ro_lock / "owner").write_text(f"pid={holder.pid}\nstart_time=\ntoken=active\n", encoding="utf-8")
        ro_parent.chmod(0o555)
        try:
            priv_log = tmp_path / "priv-lock.log"
            sudo_contender = (
                f'source "{REPO_ROOT}/scripts/deploy/lib/common.sh"\n'
                f'source "{LINUX_LIB}"\n'
                "DRY_RUN=false\n"
                f'LINUX_RELEASES_DIR="{ro_parent}/releases"\n'
                f'run_privileged() {{ printf "%s\\n" "$*" >> "{priv_log}"; "$@"; }}\n'
                "linux_acquire_deploy_lock\n"
            )
            sudo_res = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", sudo_contender],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            assert sudo_res.returncode != 0
            assert "already in progress" in sudo_res.stderr
            assert str(ro_lock) in sudo_res.stderr
        finally:
            ro_parent.chmod(0o755)
    finally:
        if holder.poll() is None:
            os.killpg(holder.pid, signal.SIGTERM)
        holder.wait(timeout=5)
    assert not (tmp_path / ".riskhub-linux-deploy.lock.d").exists()

    # 2. Stale lock with a dead PID is recovered automatically.
    stale_dir = tmp_path / ".riskhub-linux-deploy.lock.d"
    stale_dir.mkdir()
    (stale_dir / "owner").write_text("pid=99999999\nstart_time=1\ntoken=dead\n", encoding="utf-8")
    recover_script = (
        f'source "{REPO_ROOT}/scripts/deploy/lib/common.sh"\n'
        f'source "{LINUX_LIB}"\n'
        "DRY_RUN=false\n"
        f'LINUX_RELEASES_DIR="{tmp_path}/releases"\n'
        "trap 'linux_release_deploy_lock' EXIT\n"
        "linux_acquire_deploy_lock\n"
        'test -f "${LINUX_DEPLOY_LOCK_DIR}/owner"\n'
    )
    recover_res = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", recover_script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert recover_res.returncode == 0, recover_res.stderr
    assert "Recovering stale Linux deployment lock" in recover_res.stderr
    assert not stale_dir.exists()


def test_f18_linux_render_validates_nginx_before_mutating_runtime_and_rollback_rerenders(
    tmp_path: Path,
) -> None:
    linux_text = LINUX_LIB.read_text(encoding="utf-8")
    render_body = linux_text.split("linux_render_runtime_files() (", 1)[1].split("\n)\n", 1)[0]
    assert render_body.index("run nginx -t") < render_body.index("copy_runtime_file")

    # Verify failed upgrade before symlink activation restores previous backend.env,
    # creates config_snapshot outside /tmp (under runtime_parent_dir), and restarts stopped services.
    releases_dir = tmp_path / "releases"
    prev_release = releases_dir / "v-prev"
    prev_release.mkdir(parents=True)
    current_link = tmp_path / "current"
    current_link.symlink_to(prev_release)
    previous_link = tmp_path / "previous"
    runtime_parent = tmp_path / "etc-riskhub"
    runtime_dir = runtime_parent / "runtime"
    runtime_dir.mkdir(parents=True)
    backend_env = runtime_dir / "backend.env"
    backend_env.write_text("ORIGINAL_CONFIG=1\n", encoding="utf-8")
    redis_url = runtime_dir / "redis_url"
    redis_url.write_text("redis://:orig@127.0.0.1:6379/0\n", encoding="utf-8")
    redis_url.chmod(0o440)
    nginx_site = tmp_path / "nginx-site.conf"
    nginx_site.write_text("server { listen 80; }\n", encoding="utf-8")
    config_path = tmp_path / "riskhub.env"
    config_path.write_text("PUBLIC_URL=https://riskhub.example.com\n", encoding="utf-8")
    bundle = tmp_path / "riskhub-linux-v-next.tar.gz"
    bundle.write_bytes(b"placeholder")
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    calls_log = tmp_path / "calls.log"
    snapshot_check_log = tmp_path / "snapshot-check.log"
    custom_tmp = tmp_path / "custom-tmp"
    custom_tmp.mkdir()

    program = f"""
set -euo pipefail
export TMPDIR="{custom_tmp}"
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
YES=true
DRY_RUN=false
LINUX_RELEASES_DIR="{releases_dir}"
LINUX_CURRENT_LINK="{current_link}"
LINUX_PREVIOUS_LINK="{previous_link}"
LINUX_BACKEND_ENV="{backend_env}"
RUNTIME_DIR="{runtime_dir}"
LINUX_NGINX_SITE="{nginx_site}"
bundle_version() {{ printf 'v-next\\n'; }}
linux_preflight() {{ :; }}
linux_install_release() {{ :; }}
linux_install_venvs() {{ :; }}
linux_identity_preflight() {{ :; }}
linux_render_runtime_files() {{
  printf '%s\\n' "$config_snapshot" > "{snapshot_check_log}"
  printf 'BROKEN_NEW_CONFIG=1\\n' > "$LINUX_BACKEND_ENV"
  chmod 600 "{redis_url}"
  printf 'redis://:broken@127.0.0.1:6379/0\\n' > "{redis_url}"
  printf 'broken nginx\\n' > "{nginx_site}"
}}
linux_run_db_tasks() {{ return 42; }}
run_privileged() {{
  printf '%s\\n' "$*" >> "{calls_log}"
  case "$1" in
    mkdir|rm|cp|ln|chmod|test) "$@" ;;
    chown|systemctl) return 0 ;;
  esac
}}
linux_deploy_or_upgrade upgrade "{config_path}" "{bundle}" "{digest}"
"""
    res = subprocess.run(["bash", "-c", program], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert res.returncode == 42, res.stderr
    assert backend_env.read_text(encoding="utf-8") == "ORIGINAL_CONFIG=1\n"
    assert redis_url.read_text(encoding="utf-8") == "redis://:orig@127.0.0.1:6379/0\n"
    assert stat.S_IMODE(redis_url.stat().st_mode) == 0o440
    assert stat.S_IMODE(backend_env.stat().st_mode) == 0o640
    assert nginx_site.read_text(encoding="utf-8") == "server { listen 80; }\n"
    assert stat.S_IMODE(nginx_site.stat().st_mode) == 0o644
    snapshot_path = snapshot_check_log.read_text(encoding="utf-8").strip()
    assert snapshot_path.startswith(str(runtime_parent) + "/.riskhub-linux-snapshot.")
    assert not snapshot_path.startswith(str(custom_tmp))
    assert not Path(snapshot_path).exists(), "Snapshot temp dir must be cleaned up on exit"
    assert not (tmp_path / ".riskhub-linux-deploy.lock.d").exists()
    calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert any(line.startswith("systemctl stop ") for line in calls)
    assert any(line.startswith("systemctl start ") for line in calls)

    # Verify linux_restore_active_config uses copy_runtime_file (preserving root:riskhub ownership)
    # and copy_file (644) instead of cp -p, and failed rollback releases lock and cleans snapshot.
    restore_body = linux_text.split("linux_restore_active_config() {", 1)[1].split("\n}\n", 1)[0]
    assert "copy_runtime_file" in restore_body
    assert "copy_file" in restore_body
    assert "cp -p" not in restore_body

    rollback_body = linux_text.split("linux_rollback() (", 1)[1]
    assert rollback_body.index("linux_render_runtime_files") < rollback_body.index('ln -sfn "$previous_target"')

    previous_link.symlink_to(prev_release)
    rollback_fail_program = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
YES=true
DRY_RUN=false
LINUX_RELEASES_DIR="{releases_dir}"
LINUX_CURRENT_LINK="{current_link}"
LINUX_PREVIOUS_LINK="{previous_link}"
LINUX_BACKEND_ENV="{backend_env}"
RUNTIME_DIR="{runtime_dir}"
LINUX_NGINX_SITE="{nginx_site}"
linux_preflight() {{ :; }}
linux_identity_preflight() {{ return 55; }}
linux_rollback "{config_path}"
"""
    rb_res = subprocess.run(
        ["bash", "-c", rollback_fail_program],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert rb_res.returncode == 55
    assert not (tmp_path / ".riskhub-linux-deploy.lock.d").exists()


def test_f18_privileged_config_snapshot_captures_restricted_files_and_preserves_ownership(
    tmp_path: Path,
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses 0000 permissions")
    runtime_parent = tmp_path / "etc-riskhub"
    runtime_dir = runtime_parent / "runtime"
    runtime_dir.mkdir(parents=True)
    backend_env = runtime_dir / "backend.env"
    backend_env.write_text("SECRET_RUNTIME=original\n", encoding="utf-8")
    redis_url = runtime_dir / "redis_url"
    redis_url.write_text("redis://:secret-pw@127.0.0.1:6379/0\n", encoding="utf-8")
    nginx_site = tmp_path / "nginx-site.conf"
    nginx_site.write_text("server { listen 8080; }\n", encoding="utf-8")
    priv_log = tmp_path / "priv.log"

    # Make runtime files unreadable without privilege (simulating 0640/0440 root:riskhub).
    backend_env.chmod(0o000)
    redis_url.chmod(0o000)
    try:
        program = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
DRY_RUN=false
LINUX_BACKEND_ENV="{backend_env}"
RUNTIME_DIR="{runtime_dir}"
LINUX_NGINX_SITE="{nginx_site}"
ensure_linux_user() {{ :; }}
should_use_privileged_ownership() {{ return 0; }}
run_privileged() {{
  printf '%s\\n' "$*" >> "{priv_log}"
  case "$1" in
    chown) return 0 ;;
    cp)
      # Simulate root reading 0000 source file during snapshot copy.
      local src_arg=""
      if [[ "${{2:-}}" == "--" ]]; then src_arg="$3"; else src_arg="$2"; fi
      if [[ -f "$src_arg" && ! -r "$src_arg" ]]; then
        chmod 600 "$src_arg"
        "$@"
        chmod 000 "$src_arg"
      else
        "$@"
      fi
      ;;
    *) "$@" ;;
  esac
}}
snap_dir="$(make_temp_dir_in_parent_dir "$(runtime_parent_dir)" "riskhub-linux-snapshot")"
trap 'cleanup_temp_dir "${{snap_dir:-}}"' EXIT
linux_snapshot_active_config "$snap_dir"
chmod 600 "{backend_env}" "{redis_url}"
printf 'MUTATED=1\\n' > "{backend_env}"
printf 'redis://:mutated@127.0.0.1:6379/0\\n' > "{redis_url}"
linux_restore_active_config "$snap_dir"
"""
        res = subprocess.run(
            ["bash", "-c", program],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
        assert backend_env.read_text(encoding="utf-8") == "SECRET_RUNTIME=original\n"
        assert redis_url.read_text(encoding="utf-8") == "redis://:secret-pw@127.0.0.1:6379/0\n"
        assert stat.S_IMODE(backend_env.stat().st_mode) == 0o640
        assert stat.S_IMODE(redis_url.stat().st_mode) == 0o440
        priv_calls = priv_log.read_text(encoding="utf-8").splitlines()
        assert any(c.startswith("cp -- ") and str(backend_env) in c for c in priv_calls)
        assert any(c.startswith("cp -- ") and str(redis_url) in c for c in priv_calls)
        assert f"chown root:riskhub {backend_env}" in priv_calls
        assert f"chown root:riskhub {redis_url}" in priv_calls
        assert f"chmod 640 {backend_env}" in priv_calls
        assert f"chmod 440 {redis_url}" in priv_calls
    finally:
        backend_env.chmod(0o600)
        redis_url.chmod(0o600)


# ---------------------------------------------------------------------------
# F-19: Linux nginx parity (gzip, immutable asset cache, header inheritance)
# ---------------------------------------------------------------------------


def test_f19_linux_nginx_template_has_gzip_and_immutable_asset_cache() -> None:
    linux_tmpl = (REPO_ROOT / "scripts/deploy/templates/linux/nginx-site.conf.tmpl").read_text(encoding="utf-8")
    assert "gzip on;" in linux_tmpl
    assert "gzip_types" in linux_tmpl
    assert r"location ~* \.(js|css|png|jpg|jpeg|gif|ico|svg|woff|woff2|ttf|eot)$" in linux_tmpl
    assert 'set $asset_cache_control "public, immutable, max-age=31536000";' in linux_tmpl
    # Ensure Ubuntu 24.04 nginx compatibility (no nginx 1.29-only directive).
    assert "add_header_inherit" not in linux_tmpl

    snippet = (REPO_ROOT / "frontend/nginx/security-headers.conf").read_text(encoding="utf-8")
    assert "plain-HTTP" in snippet or "plain HTTP" in snippet


# ---------------------------------------------------------------------------
# F-20: Narrow Docker TRUSTED_PROXIES to /32 + deterministic frontend static IP
# ---------------------------------------------------------------------------


def test_f20_docker_trusted_proxies_narrowed_to_32_and_frontend_static_ip(tmp_path: Path) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path, DOCKER_NETWORK_SUBNET="10.42.0.0/28")
    out_dir = tmp_path / "out"
    res = subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            "write-runtime",
            "--config",
            str(config_path),
            "--target",
            "docker",
            "--secret-dir",
            str(secret_dir),
            "--runtime-dir",
            str(tmp_path / "runtime"),
            "--out-dir",
            str(out_dir),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.returncode == 0
    backend_env = _parse_env(out_dir / "backend.env")
    frontend_env = _parse_env(out_dir / "frontend.env")

    trusted = json.loads(backend_env["TRUSTED_PROXIES"])
    assert trusted == ["127.0.0.1", "::1", "10.42.0.1/32", "10.42.0.14/32"]
    assert "10.42.0.0/28" not in trusted
    assert frontend_env["FRONTEND_STATIC_IP"] == "10.42.0.14"

    # Behavioral check with real ClientIPResolver: sibling container (.2) CANNOT spoof XFF,
    # while frontend (.14) behind host TLS proxy (.1) resolves the real client IP.
    resolver = ClientIPResolver(trusted)
    assert resolver.resolve(peer_ip="10.42.0.2", forwarded_for="198.51.100.7") == "10.42.0.2"
    assert resolver.resolve(peer_ip="10.42.0.14", forwarded_for="203.0.113.9, 10.42.0.1") == "203.0.113.9"

    # install_frontend.sh passes --ip 10.42.0.14 on docker run.
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "network" && "${2:-}" == "inspect" && "$*" == *"--format"* ]]; then\n'
        '  printf "10.42.0.0/28\\n"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)
    dry = subprocess.run(
        [
            str(PROD_DIR / "install_frontend.sh"),
            "--frontend-env",
            str(out_dir / "frontend.env"),
            "--frontend-image",
            "ghcr.io/example/riskhub-frontend:v1@sha256:" + ("a" * 64),
            "--dry-run",
            "--yes",
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--ip 10.42.0.14" in dry.stderr

    # Gateway IP (network_address + 1 = 10.42.0.1) is rejected by preflight.sh.
    gw_frontend_env = tmp_path / "gw-frontend.env"
    gw_frontend_env.write_text(
        "FRONTEND_HOST_PORT=18082\n"
        "FRONTEND_CONTAINER_PORT=80\n"
        "SERVER_NAME=riskhub.example.com\n"
        "DOCKER_NETWORK_SUBNET=10.42.0.0/28\n"
        "FRONTEND_STATIC_IP=10.42.0.1\n",
        encoding="utf-8",
    )
    gw_res = subprocess.run(
        [
            str(PROD_DIR / "install_frontend.sh"),
            "--frontend-env",
            str(gw_frontend_env),
            "--frontend-image",
            "ghcr.io/example/riskhub-frontend:v1@sha256:" + ("a" * 64),
            "--dry-run",
            "--yes",
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert gw_res.returncode != 0
    assert "usable non-gateway host IP" in gw_res.stderr

    # IPv6 FRONTEND_STATIC_IP uses --ip6 instead of --ip.
    v6_frontend_env = tmp_path / "v6-frontend.env"
    v6_frontend_env.write_text(
        "FRONTEND_HOST_PORT=18083\n"
        "FRONTEND_CONTAINER_PORT=80\n"
        "SERVER_NAME=riskhub.example.com\n"
        "DOCKER_NETWORK_SUBNET=fd00:1234::/64\n"
        "FRONTEND_STATIC_IP=fd00:1234::fffe\n",
        encoding="utf-8",
    )
    v6_docker = fake_bin / "docker"
    v6_docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "network" && "${2:-}" == "inspect" && "$*" == *"--format"* ]]; then\n'
        '  printf "fd00:1234::/64\\n"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    v6_docker.chmod(0o755)
    v6_dry = subprocess.run(
        [
            str(PROD_DIR / "install_frontend.sh"),
            "--frontend-env",
            str(v6_frontend_env),
            "--frontend-image",
            "ghcr.io/example/riskhub-frontend:v1@sha256:" + ("a" * 64),
            "--dry-run",
            "--yes",
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--ip6 fd00:1234::fffe" in v6_dry.stderr
    assert "--ip fd00:1234::fffe" not in v6_dry.stderr


# ---------------------------------------------------------------------------
# F-21: Container hardening flags across scripts/prod/*.sh
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("script_name", "long_running"),
    [
        ("install_backend.sh", True),
        ("install_redis.sh", True),
        ("install_frontend.sh", True),
        ("run_migrations.sh", False),
        ("bootstrap_db.sh", False),
    ],
)
def test_f21_prod_container_scripts_enforce_least_privilege_and_limits(
    script_name: str, long_running: bool
) -> None:
    text = (PROD_DIR / script_name).read_text(encoding="utf-8")
    for required in ("--security-opt no-new-privileges", "--cap-drop ALL", "--read-only", "--tmpfs", "--pids-limit"):
        assert required in text, (script_name, required)
    if long_running:
        assert "--memory" in text, script_name
        assert "--log-driver json-file" in text, script_name
        assert "--log-opt max-size=" in text, script_name
        assert "--log-opt max-file=" in text, script_name


def test_f21_install_backend_scales_and_configures_pids_limit(tmp_path: Path) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path, API_WORKERS="8")
    runtime_dir = tmp_path / "runtime"
    subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            "write-runtime",
            "--config",
            str(config_path),
            "--target",
            "docker",
            "--secret-dir",
            str(secret_dir),
            "--runtime-dir",
            str(runtime_dir),
            "--out-dir",
            str(runtime_dir),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\t\' "$@" >> "$FAKE_DOCKER_LOG"\n'
        'printf "\\n" >> "$FAKE_DOCKER_LOG"\n'
        'if [[ "${1:-}" == "container" && "${2:-}" == "inspect" ]]; then exit 1; fi\n'
        'if [[ "${1:-}" == "network" && "${2:-}" == "inspect" && "$*" == *"--format"* ]]; then\n'
        '  printf "172.31.255.0/24\\n"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)

    def run_install(*extra_args: str, env_override: dict[str, str] | None = None) -> list[str]:
        docker_log.write_text("", encoding="utf-8")
        env = {
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "FAKE_DOCKER_LOG": str(docker_log),
            "RISKHUB_DEFAULT_SECRET_DIR": str(secret_dir),
            "RISKHUB_RUNTIME_DIR": str(runtime_dir),
        }
        if env_override:
            env.update(env_override)
        subprocess.run(
            [
                str(PROD_DIR / "install_backend.sh"),
                "--backend-env",
                str(runtime_dir / "backend.env"),
                "--backend-image",
                "ghcr.io/example/riskhub-backend:v1@sha256:" + ("a" * 64),
                "--yes",
                *extra_args,
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        run_lines = [
            line.rstrip("\t").split("\t")
            for line in docker_log.read_text(encoding="utf-8").splitlines()
            if line.startswith("run\t")
        ]
        assert len(run_lines) == 1
        return run_lines[0]

    api_8 = run_install("--instance", "api", "--workers", "8")
    assert api_8[api_8.index("--pids-limit") + 1] == "768"

    api_4 = run_install("--instance", "api", "--workers", "4")
    assert api_4[api_4.index("--pids-limit") + 1] == "512"

    sched = run_install("--instance", "scheduler")
    assert sched[sched.index("--pids-limit") + 1] == "128"

    override = run_install("--instance", "api", "--workers", "4", env_override={"RISKHUB_BACKEND_PIDS_LIMIT": "1024"})
    assert override[override.index("--pids-limit") + 1] == "1024"


# ---------------------------------------------------------------------------
# F-22: Systemd unit sandboxing verified with systemd-analyze
# ---------------------------------------------------------------------------


def test_f22_systemd_unit_templates_include_sandboxing_and_verify(tmp_path: Path) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    units: list[Path] = []
    for subcmd, filename, extra_args in (
        ("render-linux-backend-unit", "riskhub-backend.service", ["--config", str(config_path)]),
        ("render-linux-scheduler-unit", "riskhub-scheduler.service", []),
        ("render-linux-redis-unit", "riskhub-redis.service", ["--secret-dir", str(secret_dir)]),
    ):
        rendered = subprocess.run(
            [sys.executable, str(RENDERER), subcmd, *extra_args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for directive in (
            "NoNewPrivileges=yes",
            "ProtectSystem=strict",
            "ProtectHome=yes",
            "PrivateTmp=yes",
            "PrivateDevices=yes",
            "ProtectKernelTunables=yes",
            "ProtectKernelModules=yes",
            "ProtectControlGroups=yes",
            "RestrictNamespaces=yes",
            "LockPersonality=yes",
            "CapabilityBoundingSet=",
            "SystemCallArchitectures=native",
            "SystemCallErrorNumber=EPERM",
            "SystemCallFilter=@system-service",
        ):
            assert directive in rendered, (filename, directive)
        unit_file = tmp_path / filename
        unit_file.write_text(rendered, encoding="utf-8")
        units.append(unit_file)

    if shutil.which("systemd-analyze"):
        verify = subprocess.run(
            ["systemd-analyze", "verify", "--man=no", *(str(u) for u in units)],
            capture_output=True,
            text=True,
            check=False,
        )
        # Filter out expected non-existent /opt/riskhub/current path notices in unit test temp dirs;
        # syntax/directive errors fail systemd-analyze verify with unknown lvalue / invalid setting.
        combined = verify.stdout + verify.stderr
        assert "Unknown key name" not in combined, combined
        assert "Unknown lvalue" not in combined, combined
        assert "Failed to parse" not in combined, combined


# ---------------------------------------------------------------------------
# F-23: scripts/prod/rollback.sh preserves API_WORKERS and runs smoke_test.sh
# ---------------------------------------------------------------------------


def test_f23_rollback_preserves_api_workers_and_runs_smoke_test(tmp_path: Path) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path, API_WORKERS="6")
    runtime_dir = tmp_path / "runtime"
    subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            "write-runtime",
            "--config",
            str(config_path),
            "--target",
            "docker",
            "--secret-dir",
            str(secret_dir),
            "--runtime-dir",
            str(runtime_dir),
            "--out-dir",
            str(runtime_dir),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  ps) exit 0 ;;
  container)
    if [[ "${2:-}" == "inspect" && "${3:-}" == "--format" ]]; then
      if [[ "${4:-}" == *"Labels"* ]]; then
        printf 'ghcr.io/example/riskhub:prev@sha256:%064d\\n' 1
      else
        printf 'ghcr.io/example/riskhub:curr@sha256:%064d\\n' 2
      fi
    fi
    exit 0
    ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)

    res = subprocess.run(
        [
            str(PROD_DIR / "rollback.sh"),
            "--i-understand-db-wont-downgrade",
            "--backend-env",
            str(runtime_dir / "backend.env"),
            "--frontend-env",
            str(runtime_dir / "frontend.env"),
            "--dry-run",
            "--yes",
        ],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "RISKHUB_DEFAULT_SECRET_DIR": str(secret_dir),
            "RISKHUB_RUNTIME_DIR": str(runtime_dir),
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--instance api --workers 6" in res.stderr
    assert "smoke_test.sh --frontend-env" in res.stderr


# ---------------------------------------------------------------------------
# F-24: doctor.py handles unreadable secret files gracefully
# ---------------------------------------------------------------------------


def test_f24_doctor_handles_unreadable_secret_files_without_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    common = importlib.import_module("install_lib.common")
    doctor = importlib.import_module("install_lib.doctor")

    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    secret_key_path = secret_dir / "secret_key"

    orig_read_text = Path.read_text

    def deny_secret_key(self: Path, *args, **kwargs) -> str:
        if self == secret_key_path:
            raise PermissionError("simulated 0400 root-owned secret")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny_secret_key)
    monkeypatch.setattr(
        doctor,
        "production_status_payload",
        lambda *_a, **_kw: {
            "metadata": {"present": True, "stale": False},
            "identity": {"configuration": "valid", "security": "available", "delivery": "healthy"},
        },
    )
    monkeypatch.setattr(doctor, "docker_container_state", lambda _name: "running")

    paths = common.InstallPaths(
        repo_root=REPO_ROOT,
        config_path=config_path,
        secret_dir=secret_dir,
        runtime_dir=runtime_dir,
        linux_root=tmp_path / "opt",
        linux_current_link=tmp_path / "opt" / "current",
        compose_script=REPO_ROOT / "scripts" / "compose.sh",
        dev_script=REPO_ROOT / "scripts" / "dev.sh",
        deploy_script=DEPLOY_SCRIPT,
    )
    doctor.run_doctor(
        mode="production",
        target="docker",
        config_path=config_path,
        secret_dir=secret_dir,
        runtime_dir=runtime_dir,
        json_output=True,
        repair=True,
        deep=False,
        options=common.SharedOptions(yes=True),
        paths=paths,
    )
    payload = json.loads(capsys.readouterr().out)
    assert "secret_key_unreadable" in payload["findings"]
    assert "repair_requires_operator_reconciliation" in payload["findings"]
    assert payload["repair_applied"] is False


def test_f24_doctor_and_identity_diagnostics_handle_real_chmod_000_secret_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses 0000 directory permissions")
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    common = importlib.import_module("install_lib.common")
    doctor = importlib.import_module("install_lib.doctor")
    identity_diag = importlib.import_module("install_lib.identity_diagnostics")

    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    monkeypatch.setattr(
        doctor,
        "production_status_payload",
        lambda *_a, **_kw: {
            "metadata": {"present": True, "stale": False},
            "identity": {"configuration": "valid", "security": "available", "delivery": "healthy"},
        },
    )
    monkeypatch.setattr(doctor, "docker_container_state", lambda _name: "running")

    paths = common.InstallPaths(
        repo_root=REPO_ROOT,
        config_path=config_path,
        secret_dir=secret_dir,
        runtime_dir=runtime_dir,
        linux_root=tmp_path / "opt",
        linux_current_link=tmp_path / "opt" / "current",
        compose_script=REPO_ROOT / "scripts" / "compose.sh",
        dev_script=REPO_ROOT / "scripts" / "dev.sh",
        deploy_script=DEPLOY_SCRIPT,
    )

    secret_dir.chmod(0o000)
    try:
        doctor.run_doctor(
            mode="production",
            target="docker",
            config_path=config_path,
            secret_dir=secret_dir,
            runtime_dir=runtime_dir,
            json_output=True,
            repair=False,
            deep=False,
            options=common.SharedOptions(yes=True),
            paths=paths,
        )
        payload = json.loads(capsys.readouterr().out)
        for secret_name in ("database_url", "secret_key", "redis_password"):
            assert f"{secret_name}_unreadable" in payload["findings"]
            assert f"{secret_name}_missing" not in payload["findings"]
    finally:
        secret_dir.chmod(0o700)

    # Verify identity_diagnostics catches OSError when config_path is unreadable.
    config_path.chmod(0o000)
    try:
        diag = identity_diag.identity_diagnostics(
            paths,
            target="docker",
            config_path=config_path,
            secret_dir=secret_dir,
            runtime_dir=runtime_dir,
        )
        assert diag["configuration"] == "unavailable"
        assert diag["security"] == "unavailable"
    finally:
        config_path.chmod(0o600)


# ---------------------------------------------------------------------------
# F-25: Restrictive backup permissions + rotation & robust bundle version parsing
# ---------------------------------------------------------------------------


def test_f25_backups_enforce_0700_0600_and_rotate_and_version_parsing_is_accurate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    common = importlib.import_module("install_lib.common")
    prod_release = importlib.import_module("install_lib.production_release")
    runtime_state = importlib.import_module("install_lib.runtime_state")

    config_path = tmp_path / "riskhub.env"
    config_path.write_text("PUBLIC_URL=https://riskhub.example.com\n", encoding="utf-8")
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    (runtime_dir / "backend.env").write_text("DEBUG=false\n", encoding="utf-8")
    (runtime_dir / "metadata.env").write_text(
        "TARGET='docker'\nSECRET_LEAK='should-be-dropped'\n", encoding="utf-8"
    )

    for idx in range(5):
        backup_id = f"20260101T00000{idx}Z"
        prod_release.backup_non_secret_production_state(
            config_path, runtime_dir, backup_id, max_backups=3
        )
        time.sleep(0.01)

    backups_dir = runtime_dir / "backups"
    assert stat.S_IMODE(backups_dir.stat().st_mode) == 0o700
    remaining = sorted(p.name for p in backups_dir.iterdir() if p.is_dir())
    assert remaining == ["20260101T000002Z", "20260101T000003Z", "20260101T000004Z"]

    latest = backups_dir / remaining[-1]
    assert stat.S_IMODE(latest.stat().st_mode) == 0o700
    assert stat.S_IMODE((latest / "config").stat().st_mode) == 0o700
    assert stat.S_IMODE((latest / "config" / "riskhub.env").stat().st_mode) == 0o600
    assert stat.S_IMODE((latest / "runtime" / "metadata.env").stat().st_mode) == 0o600
    assert "SECRET_LEAK" not in (latest / "runtime" / "metadata.env").read_text(encoding="utf-8")

    # bundle_version_guess must not misparse words starting with 'v'.
    assert common.bundle_version_guess("riskhub-linux-v1.2.3.tar.gz") == "v1.2.3"
    assert common.bundle_version_guess("riskhub-linux-v1.2.3-rc1.tar.gz") == "v1.2.3-rc1"
    assert common.bundle_version_guess("riskhub-linux-2.0.0.tar.gz") == "2.0.0"
    assert common.bundle_version_guess("riskhub-vendor-v1.2.3.tar.gz") == "v1.2.3"
    assert common.bundle_version_guess("riskhub-verify-2.0.1-rc2.tgz") == "2.0.1-rc2"
    assert common.bundle_version_guess("riskhub-vendor-verify.tar.gz") is None

    # resolve_linux_bundle_version reads authoritative manifest.json version.
    bundle_path = tmp_path / "custom-vendor-archive.tar.gz"
    manifest = {
        "schema_version": 1,
        "version": "v9.8.7-rc1",
        "git_commit": "0" * 40,
        "git_ref": "refs/tags/v9.8.7-rc1",
        "bundle_root": "riskhub-linux-v9.8.7-rc1",
        "files": {},
    }
    manifest_bytes = (json.dumps(manifest) + "\n").encode("utf-8")
    with tarfile.open(bundle_path, "w:gz") as archive:
        d = tarfile.TarInfo("riskhub-linux-v9.8.7-rc1")
        d.type = tarfile.DIRTYPE
        d.mode = 0o755
        archive.addfile(d)
        f = tarfile.TarInfo("riskhub-linux-v9.8.7-rc1/manifest.json")
        f.size = len(manifest_bytes)
        f.mode = 0o644
        archive.addfile(f, io.BytesIO(manifest_bytes))

    digest = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    paths = common.InstallPaths(
        repo_root=REPO_ROOT,
        config_path=config_path,
        secret_dir=tmp_path / "secrets",
        runtime_dir=runtime_dir,
        linux_root=tmp_path / "opt",
        linux_current_link=tmp_path / "opt" / "current",
        compose_script=REPO_ROOT / "scripts" / "compose.sh",
        dev_script=REPO_ROOT / "scripts" / "dev.sh",
        deploy_script=DEPLOY_SCRIPT,
    )
    assert runtime_state.resolve_linux_bundle_version(paths, str(bundle_path), digest) == "v9.8.7-rc1"


# ---------------------------------------------------------------------------
# F-26: run_playwright_with_watchdog.sh isolates child PGID and survives timeout
# ---------------------------------------------------------------------------


def test_f26_playwright_watchdog_isolates_pgid_and_finalizes_on_timeout(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    grandchild_pid_file = tmp_path / "grandchild.pid"
    fake_npx = fake_bin / "npx"
    fake_npx.write_text(
        f"""#!/usr/bin/env bash
sleep 30 &
echo "$!" > "{grandchild_pid_file}"
wait
""",
        encoding="utf-8",
    )
    fake_npx.chmod(0o755)

    artifact_base = tmp_path / "artifacts"
    result = subprocess.run(
        ["bash", str(WATCHDOG_SCRIPT)],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "PLAYWRIGHT_TIMEOUT_SECONDS": "2",
            "PLAYWRIGHT_GRACE_SECONDS": "1",
            "PLAYWRIGHT_RUN_LABEL": "timeout-test",
            "PLAYWRIGHT_ARTIFACT_BASE": str(artifact_base),
        },
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    # Watchdog must survive its own timeout, finalize cleanly, write summary, and kill grandchild.
    assert result.returncode == 1
    summary_file = artifact_base / "timeout-test" / "summary.txt"
    assert summary_file.is_file(), result.stdout + result.stderr
    summary_text = summary_file.read_text(encoding="utf-8")
    assert "timed_out=1" in summary_text
    assert "verdict=fail_no_junit" in summary_text

    if grandchild_pid_file.exists():
        gc_pid = int(grandchild_pid_file.read_text(encoding="utf-8").strip())
        time.sleep(0.2)
        with pytest.raises(ProcessLookupError):
            os.kill(gc_pid, 0)


# ---------------------------------------------------------------------------
# F-27: backend.env.example clean without broken comment or duplicate DEBUG
# ---------------------------------------------------------------------------


def test_f27_backend_env_example_has_no_broken_comment_or_duplicate_debug() -> None:
    example = PROD_DIR / "config" / "backend.env.example"
    text = example.read_text(encoding="utf-8")
    assert "DEBUG=false." not in [line.strip() for line in text.splitlines()]
    assert "# - Redis is required in production when DEBUG=false." in text

    spec = importlib.util.spec_from_file_location("deploy_render_f27", RENDERER)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    parsed = mod._parse_env_file(example)
    assert parsed["DEBUG"] == "false"
    assert parsed["API_WORKERS"] == "4"
    assert json.loads(parsed["TRUSTED_PROXIES"]) == [
        "127.0.0.1",
        "::1",
        "172.31.255.1/32",
        "172.31.255.254/32",
    ]


# ---------------------------------------------------------------------------
# F-28: scripts/dev.sh uses set -euo pipefail and portable sha256_of_file
# ---------------------------------------------------------------------------


def test_f28_dev_script_strict_mode_and_portable_sha256(tmp_path: Path) -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert "\nset -euo pipefail\n" in text

    sample = tmp_path / "sample.txt"
    sample.write_bytes(b"riskhub-sha256-test\n")
    expected = hashlib.sha256(b"riskhub-sha256-test\n").hexdigest()

    match = re.search(r"^sha256_of_file\(\) \{\n.*?^\}\n", text, re.MULTILINE | re.DOTALL)
    assert match is not None
    fn_src = match.group(0)

    # Test Linux path with sha256sum available and shasum absent.
    bin_sha256sum = tmp_path / "bin-sha256sum"
    bin_sha256sum.mkdir()
    for tool in ("sha256sum", "awk"):
        resolved = shutil.which(tool)
        if resolved:
            (bin_sha256sum / tool).symlink_to(resolved)

    bash_bin = shutil.which("bash") or "/bin/bash"
    if (bin_sha256sum / "sha256sum").exists():
        res = subprocess.run(
            [bash_bin, "-euo", "pipefail", "-c", f'{fn_src}\nsha256_of_file "{sample}"'],
            env={"PATH": str(bin_sha256sum)},
            capture_output=True,
            text=True,
            check=True,
        )
        assert res.stdout.strip() == expected

    # Test fallback path with neither sha256sum nor shasum (uses python3).
    bin_python_only = tmp_path / "bin-python"
    bin_python_only.mkdir()
    (bin_python_only / "python3").symlink_to(sys.executable)
    res_py = subprocess.run(
        [bash_bin, "-euo", "pipefail", "-c", f'{fn_src}\nsha256_of_file "{sample}"'],
        env={"PATH": str(bin_python_only)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert res_py.stdout.strip() == expected


# ---------------------------------------------------------------------------
# F-29: Single shared reliability DB probe (scripts/prod/lib/db_probe.py)
# ---------------------------------------------------------------------------


def test_f29_reliability_db_probe_is_deduplicated_across_all_scripts() -> None:
    assert DB_PROBE.is_file()
    for path in (PROD_DIR / "smoke_test.sh", PROD_DIR / "verify_runtime.sh", LINUX_LIB):
        text = path.read_text(encoding="utf-8")
        assert "SELECT tablename FROM pg_tables" not in text, path
        assert "SELECT COUNT(*) FROM scheduler_job_runs" not in text, path
        assert "db_probe.py" in text, path

    spec = importlib.util.spec_from_file_location("db_probe_f29", DB_PROBE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    payload, rc = mod.classify_smoke_payload(missing_tables=[], scheduler_runtime_rows=1, dead_letter_count=0)
    assert rc == 0 and payload["scheduler_runtime_rows"] == 1
    _, rc_temp = mod.classify_smoke_payload(missing_tables=[], scheduler_runtime_rows=0, dead_letter_count=0)
    assert rc_temp == 75
    _, rc_dead = mod.classify_smoke_payload(missing_tables=[], scheduler_runtime_rows=1, dead_letter_count=1)
    assert rc_dead == 1
    _, rc_missing = mod.classify_smoke_payload(
        missing_tables=["app_outbox_events"], scheduler_runtime_rows=1, dead_letter_count=0
    )
    assert rc_missing == 1
    _, rc_dup = mod.classify_smoke_payload(missing_tables=[], scheduler_runtime_rows=2, dead_letter_count=0)
    assert rc_dup == 1


# ---------------------------------------------------------------------------
# Wave 3 Pass 2: BLOCKER-1, MAJOR-1..3, MINOR-2 regressions
# ---------------------------------------------------------------------------


def _write_priv_helper_script(path: Path, managed_dirs: list[Path], log_file: Path) -> None:
    """Create a fake `sudo` binary that simulates root privileges on managed dirs."""
    quoted_dirs = " ".join(f'"{d}"' for d in managed_dirs)
    path.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "{log_file}"
managed=({quoted_dirs})
declare -a saved_modes=()
for i in "${{!managed[@]}}"; do
  d="${{managed[$i]}}"
  if [[ -d "$d" ]]; then
    saved_modes[$i]="$(stat -c '%a' "$d")"
    chmod 755 "$d"
  else
    saved_modes[$i]=""
  fi
done
restore_modes() {{
  for i in "${{!managed[@]}}"; do
    d="${{managed[$i]}}"
    m="${{saved_modes[$i]:-}}"
    if [[ -n "$m" && -d "$d" ]]; then
      chmod "$m" "$d" || true
    fi
  done
}}
trap restore_modes EXIT
case "${{1:-}}" in
  chown|systemctl) exit 0 ;;
  *) "$@" ;;
esac
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def test_pass2_blocker1_cleanup_and_exit_traps_on_non_writable_parent_dir(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses 0555 directory permissions")

    ro_parent = tmp_path / "etc-riskhub"
    ro_parent.mkdir()
    child_dir = ro_parent / ".riskhub-linux-snapshot.abc"
    child_dir.mkdir(mode=0o700)
    (child_dir / "payload").write_text("secret\n", encoding="utf-8")
    child_file = ro_parent / ".riskhub-write.xyz"
    child_file.write_text("temp\n", encoding="utf-8")
    child_file.chmod(0o600)

    priv_log = tmp_path / "priv.log"
    ro_parent.chmod(0o555)
    try:
        # 1. cleanup_temp_dir & cleanup_temp_file must elevate via run_privileged on 0555 parent.
        cleanup_prog = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
DRY_RUN=false
run_privileged() {{
  printf '%s\\n' "$*" >> "{priv_log}"
  chmod 755 "{ro_parent}"
  local rc=0
  "$@" || rc=$?
  chmod 555 "{ro_parent}"
  return "$rc"
}}
cleanup_temp_dir "{child_dir}"
cleanup_temp_file "{child_file}"
"""
        res = subprocess.run(["bash", "-c", cleanup_prog], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        assert res.returncode == 0, res.stderr
        assert not child_dir.exists()
        assert not child_file.exists()
        calls = priv_log.read_text(encoding="utf-8").splitlines()
        assert f"rm -rf -- {child_dir}" in calls
        assert f"rm -f -- {child_file}" in calls
    finally:
        ro_parent.chmod(0o755)

    # 2. secrets_edit on 0555 parent dir (both success and failure paths) leaves zero workspaces.
    sec_parent = tmp_path / "sec-parent"
    sec_parent.mkdir()
    config_path, secret_dir = _write_deploy_fixtures(sec_parent)
    fake_bin = tmp_path / "fake-sudo-bin"
    fake_bin.mkdir()
    sudo_log = tmp_path / "sudo-secrets.log"
    _write_priv_helper_script(fake_bin / "sudo", [sec_parent, secret_dir], sudo_log)
    sec_parent.chmod(0o555)
    try:
        for editor_cmd, expected_ok in (("true", True), ("false", False)):
            se_res = subprocess.run(
                [
                    "bash",
                    str(DEPLOY_SCRIPT),
                    "secrets-edit",
                    "--target",
                    "docker",
                    "--config",
                    str(config_path),
                    "--secret-dir",
                    str(secret_dir),
                    "--yes",
                ],
                cwd=REPO_ROOT,
                env={
                    **os.environ,
                    "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                    "EDITOR": editor_cmd,
                    "VISUAL": "",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            if expected_ok:
                assert se_res.returncode == 0, se_res.stderr
            else:
                assert se_res.returncode != 0
            assert not list(sec_parent.glob(".riskhub-secrets-edit.*"))
    finally:
        sec_parent.chmod(0o755)

    # 3. linux_deploy_or_upgrade and linux_rollback on 0555 runtime_parent_dir (success + failure + trap resilience).
    opt_root = tmp_path / "opt-riskhub"
    releases_dir = opt_root / "releases"
    prev_release = releases_dir / "v-prev"
    prev_release.mkdir(parents=True)
    current_link = opt_root / "current"
    current_link.symlink_to(prev_release)
    previous_link = opt_root / "previous"
    rt_parent = tmp_path / "ro-etc-riskhub"
    runtime_dir = rt_parent / "runtime"
    runtime_dir.mkdir(parents=True)
    backend_env = runtime_dir / "backend.env"
    backend_env.write_text("ORIG=1\n", encoding="utf-8")
    nginx_site = tmp_path / "ro-nginx.conf"
    nginx_site.write_text("server {}\n", encoding="utf-8")
    cfg = tmp_path / "ro-riskhub.env"
    cfg.write_text("PUBLIC_URL=https://riskhub.example.com\n", encoding="utf-8")
    bundle = tmp_path / "riskhub-linux-v-next.tar.gz"
    bundle.write_bytes(b"bundle-bytes")
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()

    linux_sudo_log = tmp_path / "sudo-linux.log"
    _write_priv_helper_script(fake_bin / "sudo", [rt_parent, runtime_dir], linux_sudo_log)
    rt_parent.chmod(0o555)
    try:
        def _run_upgrade(version: str, fail_db: bool, break_cleanup: bool = False) -> subprocess.CompletedProcess[str]:
            break_fn = "cleanup_temp_dir() { return 99; }" if break_cleanup else ""
            db_body = "return 42" if fail_db else ":"
            prog = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
YES=true
DRY_RUN=false
LINUX_RELEASES_DIR="{releases_dir}"
LINUX_CURRENT_LINK="{current_link}"
LINUX_PREVIOUS_LINK="{previous_link}"
LINUX_BACKEND_ENV="{backend_env}"
RUNTIME_DIR="{runtime_dir}"
LINUX_NGINX_SITE="{nginx_site}"
bundle_version() {{ printf '{version}\\n'; }}
linux_preflight() {{ :; }}
linux_install_release() {{ :; }}
linux_install_venvs() {{ :; }}
linux_identity_preflight() {{ :; }}
linux_render_runtime_files() {{ :; }}
linux_run_db_tasks() {{ {db_body}; }}
linux_reload_services() {{ :; }}
linux_smoke() {{ :; }}
{break_fn}
run_privileged() {{
  chmod 755 "{rt_parent}"
  local rc=0
  case "$1" in
    chown|systemctl) rc=0 ;;
    *) "$@" || rc=$? ;;
  esac
  chmod 555 "{rt_parent}"
  return "$rc"
}}
linux_deploy_or_upgrade upgrade "{cfg}" "{bundle}" "{digest}"
"""
            return subprocess.run(
                ["bash", "-c", prog],
                cwd=REPO_ROOT,
                env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
                capture_output=True,
                text=True,
                check=False,
            )

        # Success path on 0555 parent: exit 0, zero orphaned snapshot or lock dirs.
        ok_up = _run_upgrade("v-ok", fail_db=False)
        assert ok_up.returncode == 0, ok_up.stderr
        assert not list(rt_parent.glob(".riskhub-linux-snapshot.*"))
        assert not (opt_root / ".riskhub-linux-deploy.lock.d").exists()

        # Failure path on 0555 parent: preserves rc=42, zero orphaned snapshot or lock dirs.
        fail_up = _run_upgrade("v-fail", fail_db=True)
        assert fail_up.returncode == 42, fail_up.stderr
        assert not list(rt_parent.glob(".riskhub-linux-snapshot.*"))
        assert not (opt_root / ".riskhub-linux-deploy.lock.d").exists()

        # Trap resilience: even if cleanup_temp_dir fails inside EXIT trap, lock is STILL released!
        broken_trap_up = _run_upgrade("v-trap", fail_db=True, break_cleanup=True)
        assert broken_trap_up.returncode == 42, broken_trap_up.stderr
        assert not (opt_root / ".riskhub-linux-deploy.lock.d").exists()
        # Clean up the intentionally skipped snapshot dir from broken_trap_up.
        rt_parent.chmod(0o755)
        for leftover in rt_parent.glob(".riskhub-linux-snapshot.*"):
            shutil.rmtree(leftover)
        rt_parent.chmod(0o555)

        # linux_rollback success, failure, and trap resilience on 0555 parent.
        def _run_rollback(fail_render: bool, break_cleanup: bool = False) -> subprocess.CompletedProcess[str]:
            break_fn = "cleanup_temp_dir() { return 88; }" if break_cleanup else ""
            render_body = "return 55" if fail_render else ":"
            prog = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
YES=true
DRY_RUN=false
LINUX_RELEASES_DIR="{releases_dir}"
LINUX_CURRENT_LINK="{current_link}"
LINUX_PREVIOUS_LINK="{previous_link}"
LINUX_BACKEND_ENV="{backend_env}"
RUNTIME_DIR="{runtime_dir}"
LINUX_NGINX_SITE="{nginx_site}"
linux_preflight() {{ :; }}
linux_identity_preflight() {{ :; }}
linux_render_runtime_files() {{ {render_body}; }}
linux_reload_services() {{ :; }}
linux_smoke() {{ :; }}
{break_fn}
run_privileged() {{
  chmod 755 "{rt_parent}"
  local rc=0
  case "$1" in
    chown|systemctl) rc=0 ;;
    *) "$@" || rc=$? ;;
  esac
  chmod 555 "{rt_parent}"
  return "$rc"
}}
linux_rollback "{cfg}"
"""
            return subprocess.run(
                ["bash", "-c", prog],
                cwd=REPO_ROOT,
                env={**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"},
                capture_output=True,
                text=True,
                check=False,
            )

        ok_rb = _run_rollback(fail_render=False)
        assert ok_rb.returncode == 0, ok_rb.stderr
        assert not list(rt_parent.glob(".riskhub-linux-snapshot.*"))
        assert not (opt_root / ".riskhub-linux-deploy.lock.d").exists()

        fail_rb = _run_rollback(fail_render=True)
        assert fail_rb.returncode == 55, fail_rb.stderr
        assert not list(rt_parent.glob(".riskhub-linux-snapshot.*"))
        assert not (opt_root / ".riskhub-linux-deploy.lock.d").exists()

        broken_trap_rb = _run_rollback(fail_render=True, break_cleanup=True)
        assert broken_trap_rb.returncode == 55, broken_trap_rb.stderr
        assert not (opt_root / ".riskhub-linux-deploy.lock.d").exists()
    finally:
        rt_parent.chmod(0o755)


def test_pass2_major1_install_backend_rejects_octal_and_invalid_workers_or_pids_limit(tmp_path: Path) -> None:
    config_path, secret_dir = _write_deploy_fixtures(tmp_path, API_WORKERS="4")
    runtime_dir = tmp_path / "runtime"
    subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            "write-runtime",
            "--config",
            str(config_path),
            "--target",
            "docker",
            "--secret-dir",
            str(secret_dir),
            "--runtime-dir",
            str(runtime_dir),
            "--out-dir",
            str(runtime_dir),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\t\' "$@" >> "$FAKE_DOCKER_LOG"\n'
        'printf "\\n" >> "$FAKE_DOCKER_LOG"\n'
        'if [[ "${1:-}" == "container" && "${2:-}" == "inspect" ]]; then exit 1; fi\n'
        'if [[ "${1:-}" == "network" && "${2:-}" == "inspect" && "$*" == *"--format"* ]]; then\n'
        '  printf "172.31.255.0/24\\n"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)

    def invoke(
        *extra_args: str,
        env_override: dict[str, str] | None = None,
        backend_env_path: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        docker_log.write_text("", encoding="utf-8")
        env = {
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "FAKE_DOCKER_LOG": str(docker_log),
            "RISKHUB_DEFAULT_SECRET_DIR": str(secret_dir),
            "RISKHUB_RUNTIME_DIR": str(runtime_dir),
        }
        if env_override:
            env.update(env_override)
        return subprocess.run(
            [
                str(PROD_DIR / "install_backend.sh"),
                "--backend-env",
                str(backend_env_path or (runtime_dir / "backend.env")),
                "--backend-image",
                "ghcr.io/example/riskhub-backend:v1@sha256:" + ("a" * 64),
                "--yes",
                *extra_args,
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    for bad_pids in ("08", "077", "080", "0", "63"):
        res = invoke("--instance", "api", "--workers", "4", env_override={"RISKHUB_BACKEND_PIDS_LIMIT": bad_pids})
        assert res.returncode != 0, bad_pids
        assert "Invalid RISKHUB_BACKEND_PIDS_LIMIT" in res.stderr, (bad_pids, res.stderr)
        assert "value too great for base" not in res.stderr, (bad_pids, res.stderr)

    ok_64 = invoke("--instance", "api", "--workers", "4", env_override={"RISKHUB_BACKEND_PIDS_LIMIT": "64"})
    assert ok_64.returncode == 0, ok_64.stderr
    assert "--pids-limit\t64" in docker_log.read_text(encoding="utf-8")

    for bad_workers in ("08", "0"):
        res = invoke("--instance", "api", "--workers", bad_workers)
        assert res.returncode != 0, bad_workers
        assert "Invalid --workers" in res.stderr, (bad_workers, res.stderr)
        assert "value too great for base" not in res.stderr, (bad_workers, res.stderr)

    # API_WORKERS=08 in backend.env (without --workers flag) must also be rejected cleanly.
    octal_env = tmp_path / "backend-octal.env"
    octal_env.write_text(
        (runtime_dir / "backend.env").read_text(encoding="utf-8").replace("API_WORKERS=4", "API_WORKERS=08"),
        encoding="utf-8",
    )
    res_env = invoke("--instance", "api", backend_env_path=octal_env)
    assert res_env.returncode != 0
    assert "Invalid --workers" in res_env.stderr
    assert "value too great for base" not in res_env.stderr


def test_pass2_major2_stale_reclaim_recovery_and_0700_parent_lock_release(tmp_path: Path) -> None:
    # 1. Abandoned .reclaim with dead PID is recovered automatically alongside stale lock.
    opt_dead = tmp_path / "opt-dead"
    opt_dead.mkdir()
    lock_dir = opt_dead / ".riskhub-linux-deploy.lock.d"
    reclaim_dir = opt_dead / ".riskhub-linux-deploy.lock.d.reclaim"
    lock_dir.mkdir()
    (lock_dir / "owner").write_text("pid=99999999\nstart_time=1\ntoken=dead-lock\n", encoding="utf-8")
    reclaim_dir.mkdir()
    (reclaim_dir / "owner").write_text("pid=99999998\nstart_time=1\ntoken=dead-reclaim\n", encoding="utf-8")

    owner_capture = tmp_path / "captured-owner.txt"
    prog_dead = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
DRY_RUN=false
LINUX_RELEASES_DIR="{opt_dead}/releases"
trap 'linux_release_deploy_lock' EXIT
linux_acquire_deploy_lock
cat "${{LINUX_DEPLOY_LOCK_DIR}}/owner" > "{owner_capture}"
"""
    res_dead = subprocess.run(["bash", "-c", prog_dead], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert res_dead.returncode == 0, res_dead.stderr
    assert not lock_dir.exists()
    assert not reclaim_dir.exists()
    owner_text = owner_capture.read_text(encoding="utf-8")
    assert "pid=" in owner_text and "token=" in owner_text and "timestamp=" in owner_text

    # 2. Abandoned empty .reclaim (no owner file, older than 30s) is recovered automatically.
    lock_dir.mkdir()
    (lock_dir / "owner").write_text("pid=99999999\nstart_time=1\ntoken=dead-lock-2\n", encoding="utf-8")
    reclaim_dir.mkdir()
    old_ts = time.time() - 60
    os.utime(reclaim_dir, (old_ts, old_ts))
    res_old = subprocess.run(["bash", "-c", prog_dead], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert res_old.returncode == 0, res_old.stderr
    assert not lock_dir.exists()
    assert not reclaim_dir.exists()

    # 3. Active .reclaim owned by a live PID is NOT stolen.
    lock_dir.mkdir()
    (lock_dir / "owner").write_text("pid=99999999\nstart_time=1\ntoken=dead-lock-3\n", encoding="utf-8")
    reclaim_dir.mkdir()
    (reclaim_dir / "owner").write_text(f"pid={os.getpid()}\nstart_time=\ntoken=live-reclaim\n", encoding="utf-8")
    res_live = subprocess.run(["bash", "-c", prog_dead], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert res_live.returncode != 0
    assert "already in progress" in res_live.stderr
    assert reclaim_dir.is_dir(), "Must not remove active reclaim holder's directory"

    # 4. Lock acquire + release on a 0700 root:root-inaccessible parent (simulated with 0000 + run_privileged).
    if os.geteuid() == 0:
        pytest.skip("root bypasses 0000 directory permissions")
    priv_parent = tmp_path / "opt-0700-root"
    priv_parent.mkdir()
    priv_lock = priv_parent / ".riskhub-linux-deploy.lock.d"
    priv_calls = tmp_path / "priv-lock-0700.log"
    priv_parent.chmod(0o000)
    try:
        prog_0700 = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
DRY_RUN=false
LINUX_RELEASES_DIR="{priv_parent}/releases"
run_privileged() {{
  printf '%s\\n' "$1" >> "{priv_calls}"
  chmod 700 "{priv_parent}"
  local rc=0
  "$@" || rc=$?
  chmod 000 "{priv_parent}"
  return "$rc"
}}
trap 'linux_release_deploy_lock' EXIT
linux_acquire_deploy_lock
"""
        res_0700 = subprocess.run(["bash", "-c", prog_0700], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        assert res_0700.returncode == 0, res_0700.stderr
        priv_parent.chmod(0o700)
        assert not priv_lock.exists(), "Lock directory was leaked on 0700 root:root parent!"

        # Verify token mismatch inside 0000 parent does NOT remove another holder's lock.
        priv_lock.mkdir()
        (priv_lock / "owner").write_text("pid=1\nstart_time=\ntoken=other-holder\n", encoding="utf-8")
        priv_parent.chmod(0o000)
        prog_mismatch = f"""
set -euo pipefail
source "{REPO_ROOT}/scripts/deploy/lib/common.sh"
source "{LINUX_LIB}"
DRY_RUN=false
LINUX_DEPLOY_LOCK_DIR="{priv_lock}"
LINUX_DEPLOY_LOCK_TOKEN="my-stale-token"
run_privileged() {{
  chmod 700 "{priv_parent}"
  local rc=0
  "$@" || rc=$?
  chmod 000 "{priv_parent}"
  return "$rc"
}}
linux_release_deploy_lock
"""
        res_mm = subprocess.run(
            ["bash", "-c", prog_mismatch], cwd=REPO_ROOT, capture_output=True, text=True, check=False
        )
        assert res_mm.returncode == 0, res_mm.stderr
        priv_parent.chmod(0o700)
        assert priv_lock.is_dir(), "Token-mismatched release must not remove another holder's lock"
    finally:
        priv_parent.chmod(0o700)


def test_pass2_major3_unmocked_doctor_handles_000_config_and_install_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses 0000 file permissions")
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    common = importlib.import_module("install_lib.common")
    doctor = importlib.import_module("install_lib.doctor")
    runtime_state = importlib.import_module("install_lib.runtime_state")

    config_path, secret_dir = _write_deploy_fixtures(tmp_path)
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    state_path = runtime_dir / "install-state.json"
    state_path.write_text(json.dumps({"target": "linux"}) + "\n", encoding="utf-8")

    paths = common.InstallPaths(
        repo_root=REPO_ROOT,
        config_path=config_path,
        secret_dir=secret_dir,
        runtime_dir=runtime_dir,
        linux_root=tmp_path / "opt",
        linux_current_link=tmp_path / "opt" / "current",
        compose_script=REPO_ROOT / "scripts" / "compose.sh",
        dev_script=REPO_ROOT / "scripts" / "dev.sh",
        deploy_script=DEPLOY_SCRIPT,
    )

    config_path.chmod(0o000)
    state_path.chmod(0o000)
    try:
        assert common.read_envfile_value(config_path, "PUBLIC_URL") is None
        assert runtime_state.load_install_state(paths, runtime_dir) is None

        # Completely un-mocked doctor.run_doctor (no production_status_payload mock).
        doctor.run_doctor(
            mode="production",
            target="linux",
            config_path=config_path,
            secret_dir=secret_dir,
            runtime_dir=runtime_dir,
            json_output=True,
            repair=False,
            deep=False,
            options=common.SharedOptions(yes=True),
            paths=paths,
        )
        payload = json.loads(capsys.readouterr().out)
        assert "config_unreadable" in payload["findings"]
        assert "install_state_unreadable" in payload["findings"]
        assert "identity_security_unavailable" in payload["findings"]

        # Un-mocked doctor.run_doctor with repair=True refuses mutation cleanly without crashing.
        doctor.run_doctor(
            mode="production",
            target="linux",
            config_path=config_path,
            secret_dir=secret_dir,
            runtime_dir=runtime_dir,
            json_output=True,
            repair=True,
            deep=False,
            options=common.SharedOptions(yes=True),
            paths=paths,
        )
        repair_payload = json.loads(capsys.readouterr().out)
        assert repair_payload["repair_applied"] is False
        assert "repair_requires_operator_reconciliation" in repair_payload["findings"]
    finally:
        config_path.chmod(0o600)
        state_path.chmod(0o600)

    # Also verify corrupt install-state.json returns None instead of crashing.
    state_path.write_text("{not valid json", encoding="utf-8")
    assert runtime_state.load_install_state(paths, runtime_dir) is None


def test_pass2_minor2_ensure_network_passes_ipv6_flag_for_ipv6_subnets(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker-net.log"
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "network" && "${2:-}" == "inspect" ]]; then exit 1; fi\n'
        'printf \'%s\\n\' "$*" >> "$FAKE_DOCKER_LOG"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)

    prog = f"""
set -euo pipefail
source "{PROD_DIR}/lib/common.sh"
DRY_RUN=false
ensure_network "riskhub-v6" "fd00:1234::/64"
ensure_network "riskhub-v4" "10.42.0.0/28"
"""
    res = subprocess.run(
        ["bash", "-c", prog],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "FAKE_DOCKER_LOG": str(docker_log),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    lines = docker_log.read_text(encoding="utf-8").splitlines()
    assert "network create --ipv6 --subnet fd00:1234::/64 riskhub-v6" in lines
    assert "network create --subnet 10.42.0.0/28 riskhub-v4" in lines

