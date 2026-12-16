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


def test_native_operator_prepares_a_nonlogin_nginx_worker_before_install(native_plan):
    _, steps = native_plan
    command = steps["p3_native_operator"].command
    # Each privileged operation must target only the disposable container.
    prefix = command[command.index("docker exec "):].split(" apk add", 1)[0]
    assert prefix.startswith('docker exec "$(grep -Ex "[0-9a-f]{64}" ')
    setup = command[command.index(prefix):].split("; ")
    assert setup == [
        f"{prefix} apk add --no-cache bash curl docker-cli openssl shadow",
        f"{prefix} groupadd --system nginx",
        f"{prefix} useradd --system --gid nginx --no-create-home --home-dir /var/lib/nginx --shell /bin/false nginx",
        f"{prefix} apk add --no-cache nginx",
    ]


@pytest.mark.parametrize(
    ("args", "docker_rc", "expected"),
    [
        ("/home/riskhub/.local/bin/uvicorn app.main:app --workers 1", 0, True),
        ("uvicorn another.app:app", 0, False),
        ("uvicorn app.main:app --workers 1", 1, False),
    ],
)
def test_scheduler_checks_live_processes_without_in_image_ps(native_plan, args, docker_rc, expected):
    from prod_readiness_audit.phases import build_prod_readiness_phases

    state, _ = native_plan
    step, = (
        step for phase in build_prod_readiness_phases(state) for step in phase.commands
        if step.command_id == "p3_scheduler_ps"
    )
    assert step.required
    stub = """docker() {
        [[ "$*" == "top riskhub-backend-scheduler -eo pid,comm,args" ]] || return 99
        echo "PID COMMAND COMMAND"
        echo "100 python $TEST_ARGS"
        return "$TEST_DOCKER_RC"
    }
    """
    result = subprocess.run(
        ["bash", "-c", stub + step.command],
        capture_output=True,
        env={**os.environ, "TEST_ARGS": args, "TEST_DOCKER_RC": str(docker_rc)},
        timeout=10,
    )
    assert (result.returncode == 0) is expected


def test_native_plan_rehearses_compatible_rollback_and_fails_closed(native_plan):
    from prod_readiness_audit.scoring import evaluate_mandatory_controls

    state, steps = native_plan
    required = [
        f"p3_native_{action}"
        for action in (
            "storage",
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
        assert f"redis-image-{release}.ref" in proxy
        assert f"--stage {action}" in proxy

    def failures():
        return [f for f in evaluate_mandatory_controls(state) if f["id"] == "MC-13"]

    state.command_results = [{"id": name, "rc": 0} for name in steps]
    assert failures()[0]["details"]["missing_probes"] == ["deploy", "upgrade", "rollback"]
    for stage in ("deploy", "upgrade", "rollback"):
        path = state.log_dir / f"p3_native_proxy_after_{stage}.log"
        receipt = (
            f"Native HTTPS proxy passed after {stage} "
            "(images, Redis, client, auth, host, cookie, origin, CSRF)\n"
        )
        path.write_text(receipt[: receipt.index(" (")])
        assert stage in failures()[0]["details"]["missing_probes"]
        path.write_text(receipt)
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


def test_native_proxy_uses_the_local_ca_and_isolates_each_cookie_jar(tmp_path, monkeypatch):
    import secrets
    import ssl

    import httpx
    from prod_readiness_audit import native_operator

    context = ssl.create_default_context()
    token = secrets.token_urlsafe(24)
    requests = []
    correlated = []

    def local_context(*, cafile):
        assert cafile == str(tmp_path / "edge.crt")
        return context

    def respond(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 12345
        requests.append(request)
        if request.headers["host"] == "invalid.example.com":
            return httpx.Response(400)
        if request.url.path == "/api/v1/auth/config":
            return httpx.Response(200, json={
                "auth_mode": "password",
                "identity": {"mode": "native", "external_directory": "disabled"},
                "local_mfa_policy": "required",
                "password_login_enabled": True, "demo_login_enabled": False, "sso": {"enabled": False},
            })
        if request.url.path == "/api/v1/auth/csrf":
            return httpx.Response(204, headers={
                "Set-Cookie": f"riskhub_csrf_token={token}; Path=/; Secure; HttpOnly",
                "X-CSRF-Token": token,
            })
        assert request.url.path == "/api/v1/auth/refresh"
        assert request.method == "POST"
        if request.headers["origin"] != "https://127.0.0.1:12345" or "cookie" not in request.headers:
            return httpx.Response(403)
        assert request.headers["cookie"] == f"riskhub_csrf_token={token}"
        assert request.headers["x-csrf-token"] == token
        return httpx.Response(401)

    def local_transport(*, verify, trust_env, local_address):
        assert verify is context and verify.check_hostname
        assert trust_env is False and local_address == "127.0.0.2"
        return httpx.MockTransport(respond)

    monkeypatch.setattr(ssl, "create_default_context", local_context)
    monkeypatch.setattr(httpx, "HTTPTransport", local_transport)
    monkeypatch.setattr(native_operator, "_check_proxy_log", correlated.append)
    native_operator.check_proxy(tmp_path, tls_port=12345)
    assert len(requests) == 6
    assert correlated == [requests[0].headers["x-request-id"]]
    assert "cookie" not in requests[4].headers
    assert "x-csrf-token" not in requests[4].headers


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
    monkeypatch.setattr("riskhub_tools.process.run", lambda *args, **kwargs: result)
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
        image = {"riskhub-frontend": "web", "riskhub-redis": "redis"}.get(service, "api")
        return subprocess.CompletedProcess(command, 0, stdout=f"{service}-{generation} true {image}")

    monkeypatch.setattr("riskhub_tools.process.run", inspect)
    _check_services(tmp_path, backend="api", frontend="web", redis="redis")
    with pytest.raises(RuntimeError, match="replacement"):
        _check_services(tmp_path, backend="api", frontend="web", redis="redis")
    generation = 2
    with pytest.raises(RuntimeError, match="candidate image"):
        _check_services(tmp_path, backend="api", frontend="stale", redis="redis")
    with pytest.raises(RuntimeError, match="riskhub-redis"):
        _check_services(tmp_path, backend="api", frontend="web", redis="stale")
    _check_services(tmp_path, backend="api", frontend="web", redis="redis")


def test_native_redis_value_survives_both_image_changes_and_is_removed(tmp_path, monkeypatch):
    from prod_readiness_audit.native_operator import _check_redis_state

    store = {}
    stderr = ""

    def redis(command, **_kwargs):
        assert command[:3] == ["docker", "exec", "riskhub-redis"]
        action, key, *args = command[7:]
        if action == "SET":
            assert args == ["retained", "EX", "14400", "NX"]
            store[key] = args[0]
            result = "OK"
        elif action == "GETDEL":
            result = store.pop(key, "")
        else:
            assert action == "GET"
            result = store.get(key, "")
        return subprocess.CompletedProcess(command, 0, stdout=result, stderr=stderr)

    monkeypatch.setattr("riskhub_tools.process.run", redis)
    for stage in ("deploy", "upgrade", "rollback"):
        _check_redis_state(tmp_path, stage)
    assert not store
    with pytest.raises(RuntimeError, match="Redis continuity"):
        _check_redis_state(tmp_path, "upgrade")
    stderr = "AUTH failed"
    with pytest.raises(RuntimeError, match="Redis continuity"):
        _check_redis_state(tmp_path, "deploy")


def test_audit_storage_rejects_foreign_names_and_switches_to_new_volumes(monkeypatch):
    from prod_readiness_audit import docker_storage as storage

    containers = {"riskhub-backend"}
    networks = {"bridge"}
    volumes = {}

    def docker(*args):
        if args[:2] == ("container", "ls"):
            return "\n".join(containers)
        if args[:2] == ("network", "ls"):
            return "\n".join(networks)
        if args[:2] == ("volume", "ls"):
            return "\n".join(volumes)
        if args[:2] == ("volume", "inspect"):
            return volumes[args[-1]]
        if args[:2] == ("volume", "create"):
            assert args[-1] not in volumes
            volumes[args[-1]] = args[-2].split("=", 1)[1]
        else:
            assert args[:2] == ("volume", "rm")
            for name in args[2:]:
                volumes.pop(name)
        return ""

    monkeypatch.setattr(storage, "_docker", docker)
    with pytest.raises(RuntimeError, match="disposable"):
        storage.prepare("guard", "fixture")
    containers.clear()
    networks.add("riskhub-network")
    with pytest.raises(RuntimeError, match="disposable"):
        storage.prepare("guard", "fixture")
    networks.remove("riskhub-network")
    volumes["riskhub-redis-data"] = "unrelated"
    with pytest.raises(RuntimeError, match="disposable"):
        storage.prepare("guard", "fixture")
    volumes.clear()
    storage.prepare("guard", "fixture")
    storage.prepare("entra", "fixture")
    assert volumes == {name: "fixture/entra" for name in storage.VOLUMES}
    storage.prepare("native", "fixture")
    assert volumes == {name: "fixture/native" for name in storage.VOLUMES}
    volumes["riskhub-backend-logs"] = "unrelated"
    with pytest.raises(RuntimeError, match="outside"):
        storage.prepare("cleanup", "fixture")
    assert len(volumes) == 2
    volumes["riskhub-backend-logs"] = "fixture/native"
    storage.prepare("cleanup", "fixture")
    assert not volumes


def test_audit_never_touches_existing_services_after_an_unsafe_host_result(native_plan, monkeypatch):
    from prod_readiness_audit import cli

    state, _ = native_plan
    calls = []

    def record(state, step):
        calls.append(step.command_id)
        return {"rc": int(step.command_id == "p3_disposable_host")}

    monkeypatch.setattr(cli, "build_run_state", lambda **_kwargs: state)
    monkeypatch.setattr(cli, "run_command", record)
    assert cli.run_prod_readiness_audit(run_id=state.run_id) == 1
    assert calls[-1] == "p3_disposable_host"
    assert not any(name.startswith("cleanup_final_") for name in calls)
    status = json.loads(state.run_status_json.read_text())
    assert status["failure_code"] == "unsafe_docker_fixture"
