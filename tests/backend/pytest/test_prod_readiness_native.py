"""Native operator rehearsal, proxy evidence and mandatory release control."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SECURITY = REPO_ROOT / "scripts" / "security"
if str(SECURITY) not in sys.path:
    sys.path.insert(0, str(SECURITY))


@pytest.fixture
def native_plan(tmp_path):
    from prod_readiness_audit.phases import build_prod_readiness_phases
    from prod_readiness_audit.run_state import build_plan_state

    artifacts = tmp_path / "audit artifacts"
    state = build_plan_state(
        root_dir=REPO_ROOT,
        run_id="native-operator",
        report_date="2026-12-15",
        artifact_root=artifacts,
        report_path=artifacts / "report.md",
        postgres_port=55432,
        frontend_host_port=28888,
        registry_port=56000,
        security_probe_port=29888,
    )
    state.ensure_directories()
    return state, {
        step.command_id: step
        for phase in build_prod_readiness_phases(state)
        for step in phase.commands
        if step.command_id.startswith("p3_native_") or step.command_id == "cleanup_final_native_fixture"
    }


def test_native_plan_rehearses_compatible_rollback_and_fails_closed(native_plan):
    from prod_readiness_audit.scoring import evaluate_mandatory_controls

    state, steps = native_plan
    required = [
        f"p3_native_{action}"
        for action in (
            "database",
            "operator",
            "init",
            "secrets_init",
            "config",
            "preflight",
            "dry_run",
            "deploy",
            "edge",
            "proxy_after_deploy",
            "upgrade",
            "proxy_after_upgrade",
            "rollback",
            "proxy_after_rollback",
        )
    ] + ["cleanup_final_native_fixture"]
    assert [name for name in steps if not name.startswith("p3_native_retire_")] == required
    assert all(step.required for step in steps.values())
    for step in steps.values():
        subprocess.run(["bash", "-nc", step.command], check=True)
    for action, release in (("deploy", "deploy"), ("upgrade", "upgrade"), ("rollback", "deploy")):
        command = steps[f"p3_native_{action}"].command
        expected_cli = "deploy" if action == "deploy" else "upgrade"
        assert f"./scripts/deploy.sh {expected_cli} --target docker" in command
        assert "--dry-run" not in command
        for image in ("backend", "backend-db", "frontend", "redis"):
            assert f"--{image}-image " in command
            assert f"{image}-image-{release}.ref" in command
        proxy = steps[f"p3_native_proxy_after_{action}"].command
        assert "native_operator probe --tls-port 29888" in proxy
        assert f"backend-image-{release}.ref" in proxy
        assert f"frontend-image-{release}.ref" in proxy

    def failures():
        return [f for f in evaluate_mandatory_controls(state) if f["id"] == "MC-13"]

    state.command_results = [{"id": name, "rc": 0} for name in steps]
    assert not failures()
    for name in required:
        row = next(item for item in state.command_results if item["id"] == name)
        row["rc"] = 124
        assert failures()[0]["details"][name] == 124
        state.command_results.remove(row)
        assert failures()[0]["details"][name] == 127
        row["rc"] = 0
        state.command_results.append(row)


def test_native_plan_runs_actual_cli_to_dry_run(native_plan, tmp_path):
    """Only simulate the Docker transport. Use real templates, renderer and installer."""
    state, steps = native_plan
    root = tmp_path / "protected"
    root.mkdir(mode=0o700)
    state.native_operator_id.write_text("a" * 64)
    for name in ("backend", "backend-db", "frontend", "redis"):
        (state.tmp_dir / f"{name}-image-deploy.ref").write_text(f"example.test/{name}@sha256:" + "b" * 64)
    docker = tmp_path / "docker"
    docker.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  exec) [[ "$2" =~ ^a{64}$ ]]; shift 2; exec "$@" ;;
  ps) exit 0 ;;
  container|network) [[ "$2" == inspect ]]; exit 1 ;;
  *) exit 99 ;;
esac
"""
    )
    docker.chmod(0o700)
    # A non-root dry run checks for sudo but must never execute it.
    sudo = tmp_path / "sudo"
    sudo.write_text("#!/usr/bin/env bash\nexit 99\n")
    sudo.chmod(0o700)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{Path(sys.executable).parent}:{os.environ['PATH']}",
        "PYTHONPATH": str(SECURITY),
        "RISKHUB_RUNTIME_DIR": str(root / "runtime"),
        # A root test process must use an existing account, never create a host user.
        "RISKHUB_LINUX_USER": "root",
        "RISKHUB_LINUX_GROUP": "root",
    }

    def run(action):
        command = steps[f"p3_native_{action}"].command
        result = subprocess.run(
            ["bash", "-c", command], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, result.stderr
        return command + result.stdout + result.stderr

    output = run("init")
    secrets = root / "secrets"
    keyring = (secrets / "local_auth_keyring").read_text()
    output += run("secrets_init") + run("config") + run("preflight") + run("dry_run")
    assert "--dry-run" in steps["p3_native_dry_run"].command
    assert "scripts.identity_preflight" in output
    assert not (root / "runtime" / "backend.env").exists()
    assert not (root / "handoff").exists()
    assert (secrets / "local_auth_keyring").read_text() == keyring
    assert "PUBLIC_URL=https://127.0.0.1:29888" in (root / "riskhub.env").read_text()
    assert (secrets / "database_url").read_text().strip().endswith(":55432/riskhub_native")
    for path in secrets.iterdir():
        assert not path.name.startswith("entra_")
        assert stat.S_IMODE(path.stat().st_mode) == (0o400 if path.name.startswith("local_") else 0o440)
        assert path.read_text().strip() not in output


def test_native_audit_rejects_an_unsafe_scaffold(tmp_path):
    from prod_readiness_audit.native_operator import _replace_scaffold

    path = tmp_path / "local_smtp_password"
    path.touch()
    path.chmod(0o440)
    with pytest.raises(ValueError, match="Unsafe audit scaffold"):
        _replace_scaffold(path, "example")
    assert not path.read_text()


def test_native_proxy_evidence_requires_the_correlated_client(monkeypatch, capsys):
    from prod_readiness_audit.native_operator import _check_proxy_log

    event = {
        "event": "request_completed",
        "method": "GET",
        "status_code": 200,
        "path": "/api/v1/auth/config",
        "request_id": "probe-id",
        "client_ip": "127.0.0.2",
    }
    result = subprocess.CompletedProcess([], 0, stdout="sensitive data\n", stderr="")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: result)
    for change in (
        {"request_id": "other"},
        {"path": "/other"},
        {"event": "request_started"},
        {"client_ip": "192.0.2.1"},
        {"client_ip": "172.31.255.1"},
        {"status_code": 403},
    ):
        result.stdout += json.dumps({**event, **change}) + "\n"
    with pytest.raises(RuntimeError, match="actual TLS client"):
        _check_proxy_log("probe-id")
    result.stderr = json.dumps(event)
    _check_proxy_log("probe-id")
    assert capsys.readouterr() == ("", "")


def test_native_proxy_requires_replacement_of_the_actual_services(tmp_path, monkeypatch):
    from prod_readiness_audit.native_operator import _check_services

    generation = 1

    def inspect(command, **_kwargs):
        service = command[-1]
        image = "web" if service == "riskhub-frontend" else "api"
        return subprocess.CompletedProcess(command, 0, stdout=f"{service}-{generation} true {image}")

    monkeypatch.setattr(subprocess, "run", inspect)
    _check_services(tmp_path, backend="api", frontend="web")
    with pytest.raises(RuntimeError, match="replacement"):
        _check_services(tmp_path, backend="api", frontend="web")
    generation = 2
    with pytest.raises(RuntimeError, match="candidate image"):
        _check_services(tmp_path, backend="api", frontend="stale")
    _check_services(tmp_path, backend="api", frontend="web")
