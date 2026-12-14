from __future__ import annotations

import json
from pathlib import Path

from security.release_parity_audit.startup_preflight import engines_node_floor, parse_node_version

from install_lib.common import (
    InstallPaths,
    SharedOptions,
    command_exists,
    curl_ok,
    port_listening,
    run_capture,
)
from install_lib.diagnostics import build_status_diagnostic_plan
from install_lib.runtime_adapters import run_lifecycle_commands
from install_lib.runtime_state import (
    docker_container_state,
    production_status_payload,
    resolve_production_target,
)


def resolved_dev_node_status() -> dict:
    """Check the PATH Node against the engines.node floor that scripts/dev.sh enforces."""
    floor = engines_node_floor()
    status = {
        "present": False,
        "version": None,
        "major": None,
        "required_major": floor.major,
        "required_floor": str(floor),
        "valid": False,
    }
    if not command_exists("node"):
        return status
    result = run_capture(["node", "-p", "process.versions.node"])
    version = result.stdout.strip() if result.returncode == 0 else ""
    parsed = parse_node_version(version)
    if parsed is None:
        return status
    major = parsed[0]
    return {**status, "present": True, "version": version, "major": major, "valid": floor.accepts(version)}


def demo_status_payload() -> dict:
    return {
        "mode": "demo",
        "docker_ready": command_exists("docker"),
        "containers": {
            "db": docker_container_state("riskhub-db"),
            "redis": docker_container_state("riskhub-redis"),
            "backend": docker_container_state("riskhub-backend"),
            "frontend": docker_container_state("riskhub-frontend"),
        },
        "http": {
            "login": curl_ok("http://localhost/login"),
            "auth_config": curl_ok("http://localhost/api/v1/auth/config"),
        },
    }


def dev_status_payload(paths: InstallPaths) -> dict:
    readiness_ok = curl_ok("http://localhost:8000/api/v1/readyz")
    return {
        "mode": "dev",
        "docker": {
            "db": docker_container_state("riskhub-db"),
            "redis": docker_container_state("riskhub-redis"),
        },
        "listeners": {
            "backend_8000": port_listening(8000),
            "frontend_5173": port_listening(5173),
        },
        "http": {
            "login": curl_ok("http://localhost:5173/login"),
            "health": readiness_ok,
            "readyz": readiness_ok,
            "auth_config": curl_ok("http://localhost:8000/api/v1/auth/config"),
        },
        "dependencies": {
            "backend_venv": (paths.repo_root / "backend" / "venv").is_dir(),
            "frontend_node_modules": (paths.repo_root / "frontend" / "node_modules").is_dir(),
        },
        "node": resolved_dev_node_status(),
    }


def print_status_human(payload: dict) -> None:
    print("\n=== RiskHub Status ===")
    print(f"Mode: {payload['mode']}")
    if payload["mode"] == "production":
        print(f"Target: {payload['target']}")
        print(f"Public URL: {payload.get('public_url') or 'unknown'}")
        for key, value in payload.get("identity", {}).items():
            if isinstance(value, str):
                print(f"Identity {key.replace('_', ' ')}: {value}")
    if payload["mode"] == "demo":
        print(f"Docker ready: {'yes' if payload['docker_ready'] else 'no'}")


def run_status(
    mode: str,
    *,
    target: str | None,
    config_path: Path,
    secret_dir: Path,
    runtime_dir: Path,
    json_output: bool,
    options: SharedOptions,
    paths: InstallPaths,
) -> None:
    if options.dry_run:
        resolved_target = None
        if mode not in {"demo", "dev"}:
            resolved_target = resolve_production_target(paths, target, runtime_dir)
        diagnostic_plan = build_status_diagnostic_plan(
            paths=paths,
            mode=mode,
            resolved_target=resolved_target,
        )
        run_lifecycle_commands(diagnostic_plan.probe_commands, options=options)
        return

    if mode == "demo":
        payload = demo_status_payload()
    elif mode == "dev":
        payload = dev_status_payload(paths)
    else:
        resolved_target = resolve_production_target(paths, target, runtime_dir)
        payload = production_status_payload(
            paths,
            target=resolved_target,
            config_path=config_path,
            secret_dir=secret_dir,
            runtime_dir=runtime_dir,
        )

    if json_output:
        print(json.dumps(payload, sort_keys=True))
    else:
        print_status_human(payload)
