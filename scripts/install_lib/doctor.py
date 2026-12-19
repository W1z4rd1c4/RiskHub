from __future__ import annotations

import json
from pathlib import Path

from install_lib.common import (
    InstallPaths,
    SharedOptions,
    command_exists,
    curl_ok,
    port_listening,
    run_command,
    secret_placeholder,
)
from install_lib.diagnostics import build_doctor_diagnostic_plan
from install_lib.production_identity import recorded_identity
from install_lib.production import (
    summary_demo,
    summary_dev,
    summary_production_lifecycle,
    verify_demo,
    verify_dev,
)
from install_lib.runtime_adapters import run_lifecycle_commands
from install_lib.runtime_state import (
    docker_container_state,
    install_state_path,
    production_status_payload,
    rebuild_install_state_from_live,
    resolve_production_target,
)
from install_lib.status import resolved_dev_node_status

LOCAL_ARTIFACT_WARNING_BYTES = 100 * 1024 * 1024
REQUIRED_PRODUCTION_SECRET_NAMES = ("database_url", "secret_key", "redis_password")


def _legacy_secret_placeholder(name: str) -> str | None:
    legacy_secret_key = "-".join(("replace", "with", "32", "char", "secret", "key"))
    legacy_redis_password = "-".join(("replace", "with", "redis", "password"))
    placeholders = {
        "database_url": "postgresql+asyncpg://riskhub:replace-me@db.example.com:5432/riskhub",
        "secret_key": legacy_secret_key,
        "redis_password": legacy_redis_password,
    }
    return placeholders.get(name)


def _trimmed_secret_value(secret_path: Path) -> str:
    try:
        return secret_path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _secret_value_is_legacy_placeholder(secret_path: Path) -> bool:
    legacy_placeholder = _legacy_secret_placeholder(secret_path.name)
    return legacy_placeholder is not None and _trimmed_secret_value(secret_path) == legacy_placeholder


def _secret_value_is_unresolved_placeholder(secret_path: Path) -> bool:
    value = _trimmed_secret_value(secret_path)
    if not value:
        return False
    try:
        canonical_placeholder = secret_placeholder(secret_path.name)
    except KeyError:
        return False
    return value == canonical_placeholder or value == _legacy_secret_placeholder(secret_path.name)


def _bounded_tree_size(path: Path, *, limit_bytes: int) -> int:
    if not path.exists():
        return 0
    total = 0
    for child in path.rglob("*"):
        if not child.is_file():
            continue
        try:
            total += child.stat().st_size
        except OSError:
            continue
        if total >= limit_bytes:
            return total
    return total


def _append_local_artifact_findings(paths: InstallPaths, findings: list[str], actions: list[str]) -> None:
    artifact_checks = (
        ("local_backend_logs_oversized", paths.repo_root / "backend" / "logs", "rm -rf backend/logs/*"),
        ("local_test_results_oversized", paths.repo_root / "tests" / "results", "rm -rf tests/results/*"),
    )
    for finding, path, cleanup_command in artifact_checks:
        if _bounded_tree_size(path, limit_bytes=LOCAL_ARTIFACT_WARNING_BYTES) < LOCAL_ARTIFACT_WARNING_BYTES:
            continue
        findings.append(finding)
        actions.append(f"optional local cleanup: {cleanup_command}")


def run_doctor(
    *,
    mode: str,
    target: str | None,
    config_path: Path,
    secret_dir: Path,
    runtime_dir: Path,
    json_output: bool,
    repair: bool,
    deep: bool,
    options: SharedOptions,
    paths: InstallPaths,
) -> None:
    findings: list[str] = []
    actions: list[str] = []
    repair_applied = False
    deep_check = "not_run"

    payload: dict
    _append_local_artifact_findings(paths, findings, actions)

    if mode == "demo":
        diagnostic_plan = build_doctor_diagnostic_plan(
            paths=paths,
            mode=mode,
            resolved_target=None,
            config_path=config_path,
            secret_dir=secret_dir,
            repair=repair,
            deep=deep,
        )
        if not command_exists("docker"):
            findings.append("docker_daemon_unavailable")
        for name, key in (
            ("riskhub-db", "db_container_not_running"),
            ("riskhub-redis", "redis_container_not_running"),
            ("riskhub-backend", "backend_container_not_running"),
            ("riskhub-frontend", "frontend_container_not_running"),
        ):
            if docker_container_state(name) != "running":
                findings.append(key)
        if not curl_ok("http://localhost/login"):
            findings.append("login_page_unreachable")
        if not curl_ok("http://localhost/api/v1/auth/config"):
            findings.append("auth_config_unreachable")

        if deep:
            if options.dry_run:
                run_lifecycle_commands(
                    diagnostic_plan.deep_check_commands, options=options
                )
                deep_check = "dry_run"
            else:
                try:
                    verify_demo(options)
                    deep_check = "pass"
                except Exception:
                    deep_check = "fail"
                    findings.append("deep_verify_failed")

        if repair:
            repair_plan = diagnostic_plan.repair_plan
            actions.extend(repair_plan.actions)
            run_lifecycle_commands(repair_plan.commands, options=options)
            if not options.dry_run:
                repair_applied = True
                verify_demo(options)

        payload = {
            **diagnostic_plan.payload_defaults,
            "deep_check": deep_check,
            "repair_applied": repair_applied,
            "findings": findings,
            "actions": actions,
        }
    elif mode == "dev":
        diagnostic_plan = build_doctor_diagnostic_plan(
            paths=paths,
            mode=mode,
            resolved_target=None,
            config_path=config_path,
            secret_dir=secret_dir,
            repair=repair,
            deep=deep,
        )
        if docker_container_state("riskhub-db") != "running":
            findings.append("db_container_not_running")
        if docker_container_state("riskhub-redis") != "running":
            findings.append("redis_container_not_running")
        if not port_listening(8000):
            findings.append("backend_listener_missing")
        if not port_listening(5173):
            findings.append("frontend_listener_missing")
        if not (paths.repo_root / "backend" / "venv").is_dir():
            findings.append("backend_venv_missing")
        if not (paths.repo_root / "frontend" / "node_modules").is_dir():
            findings.append("frontend_node_modules_missing")
        # Same engines.node floor check as `install.sh status` and scripts/dev.sh, not mere presence.
        if not resolved_dev_node_status()["valid"]:
            findings.append("node_major_invalid")
        if not curl_ok("http://localhost:8000/api/v1/auth/config"):
            findings.append("auth_config_unreachable")

        if deep:
            if options.dry_run:
                run_lifecycle_commands(
                    diagnostic_plan.deep_check_commands, options=options
                )
                deep_check = "dry_run"
            else:
                try:
                    verify_dev(options)
                    deep_check = "pass"
                except Exception:
                    deep_check = "fail"
                    findings.append("deep_verify_failed")

        if repair:
            repair_plan = diagnostic_plan.repair_plan
            actions.extend(repair_plan.actions)
            run_lifecycle_commands(repair_plan.commands, options=options)
            if not options.dry_run:
                repair_applied = True
                verify_dev(options)

        payload = {
            **diagnostic_plan.payload_defaults,
            "deep_check": deep_check,
            "repair_applied": repair_applied,
            "findings": findings,
            "actions": actions,
        }
    else:
        resolved_target = resolve_production_target(paths, target, runtime_dir)
        diagnostic_plan = build_doctor_diagnostic_plan(
            paths=paths,
            mode=mode,
            resolved_target=resolved_target,
            config_path=config_path,
            secret_dir=secret_dir,
            repair=repair,
            deep=deep,
        )
        state_payload = production_status_payload(
            paths,
            target=resolved_target,
            config_path=config_path,
            secret_dir=secret_dir,
            runtime_dir=runtime_dir,
            deep=deep,
        )
        identity = state_payload["identity"]
        if (
            identity.get("configuration") != "valid"
            or identity.get("security") != "available"
        ):
            findings.append("identity_security_unavailable")
        if identity.get("delivery") == "degraded":
            findings.append("identity_delivery_degraded")
        if (
            identity.get("auth_mode") == "password"
            and identity.get("onboarding") != "completed"
        ):
            findings.append("native_onboarding_incomplete")
        if not state_payload["metadata"]["present"]:
            state_path = install_state_path(paths, runtime_dir)
            try:
                state_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                findings.append("install_state_missing")
            except (OSError, UnicodeError):
                findings.append("install_state_unreadable")
            else:
                findings.append("install_state_unreadable")
        if state_payload["metadata"]["stale"]:
            findings.append("install_state_stale")
        try:
            config_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            findings.append("config_missing")
        except (OSError, UnicodeError):
            findings.append("config_unreadable")
        if not secret_dir.exists():
            findings.append("secret_dir_missing")
        if not runtime_dir.exists():
            findings.append("runtime_dir_missing")
        for secret_name in REQUIRED_PRODUCTION_SECRET_NAMES:
            secret_path = secret_dir / secret_name
            try:
                secret_value = secret_path.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                findings.append(f"{secret_name}_missing")
                continue
            except (OSError, UnicodeError):
                findings.append(f"{secret_name}_unreadable")
                continue
            if not secret_value:
                findings.append(f"{secret_name}_missing")
            elif _secret_value_is_legacy_placeholder(secret_path):
                findings.append(f"{secret_name}_legacy_placeholder")

        if resolved_target == "docker":
            for container_name, finding_name in (
                ("riskhub-redis", "redis_not_running"),
                ("riskhub-backend", "backend_not_running"),
                ("riskhub-backend-scheduler", "scheduler_not_running"),
                ("riskhub-frontend", "frontend_not_running"),
            ):
                if docker_container_state(container_name) != "running":
                    findings.append(finding_name)

        if deep:
            smoke_command = list(diagnostic_plan.deep_check_commands[0])
            if options.dry_run:
                run_lifecycle_commands([smoke_command], options=options)
                deep_check = "dry_run"
            else:
                try:
                    run_command(smoke_command, options=options)
                    deep_check = "pass"
                except Exception:
                    deep_check = "fail"
                    findings.append("smoke_check_failed")

        if repair:
            identity_invalid = (
                identity.get("configuration") != "valid"
                or identity.get("security") != "available"
            )
            credentials_missing = any(
                not _trimmed_secret_value(secret_dir / name)
                or _secret_value_is_unresolved_placeholder(secret_dir / name)
                for name in REQUIRED_PRODUCTION_SECRET_NAMES
            )
            if identity_invalid or credentials_missing:
                findings.append("repair_requires_operator_reconciliation")
                actions.append(
                    "Restore the recorded configuration and protected files from the installation backup; "
                    "doctor cannot recreate identity keys, credentials, accounts or enrollment grants."
                )
            else:
                if resolved_target == "docker":
                    actions.append("restart docker managed resources")
                    for container_name in (
                        "riskhub-redis",
                        "riskhub-backend",
                        "riskhub-backend-scheduler",
                        "riskhub-frontend",
                    ):
                        if docker_container_state(container_name) != "missing":
                            run_command(
                                ["docker", "restart", container_name], options=options
                            )

                actions.append(
                    f"{paths.deploy_script} status --target {resolved_target}"
                )
                actions.append(
                    f"{paths.deploy_script} smoke --target {resolved_target} "
                    f"--config {config_path} --secret-dir {secret_dir}"
                )
                run_command(
                    [paths.deploy_script, "status", "--target", resolved_target],
                    options=options,
                )
                run_command(
                    [
                        paths.deploy_script,
                        "smoke",
                        "--target",
                        resolved_target,
                        "--config",
                        str(config_path),
                        "--secret-dir",
                        str(secret_dir),
                    ],
                    options=options,
                )
                if not options.dry_run:
                    rebuild_install_state_from_live(
                        paths,
                        target=resolved_target,
                        config_path=config_path,
                        secret_dir=secret_dir,
                        runtime_dir=runtime_dir,
                    )
                    repair_applied = True

        payload = {
            **diagnostic_plan.payload_defaults,
            "deep_check": deep_check,
            "identity": identity,
            "repair_applied": repair_applied,
            "findings": findings,
            "actions": actions,
        }

    if json_output:
        print(json.dumps(payload, sort_keys=True))
        return

    print("\n=== RiskHub Doctor ===")
    print(f"Mode: {payload['mode']}")
    if payload.get("target"):
        print(f"Target: {payload['target']}")
    print(f"Repair requested: {'yes' if payload.get('repair_requested') else 'no'}")
    print(f"Repair applied: {'yes' if payload.get('repair_applied') else 'no'}")
    if payload.get("findings"):
        print("Findings:")
        for finding in payload["findings"]:
            print(f"  - {finding}")
    if repair_applied:
        if mode == "demo":
            summary_demo()
        elif mode == "dev":
            summary_dev()
        else:
            choice, policy = recorded_identity(config_path) or ("unrecorded", "not_applicable")
            summary_production_lifecycle(
                "doctor", payload["target"], config_path, secret_dir,
                user_management=choice, mfa_policy=policy,
            )
