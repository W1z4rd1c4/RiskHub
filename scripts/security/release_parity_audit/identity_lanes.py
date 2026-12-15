"""Identity deployment-method lanes for the release parity audit (ADR-019 section 5).

Each lane is ``<method>-<target>[-<mfa_policy>]`` and records exactly one status:
``PASS``, ``FAIL``, ``INFRA_BLOCKED`` or ``SKIPPED_BY_OWNER``. A lane renders its
configuration from its own method template, builds its secret layout from the
method's own protected files and must never carry the other method's inputs.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import secrets as secure_random
import shutil
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

# backend/ is on sys.path via the package bootstrap (release_parity_audit/__init__.py).
from app.core.production_contract import (
    IDENTITY_METHOD_CONFIG_KEYS,
    IDENTITY_METHOD_SECRET_FILES,
    IDENTITY_PROFILE_CHOICES,
    foreign_identity_method_inputs,
)
from riskhub_tools import process

from release_parity_audit.negative_network_boundary import boundary_failures
from release_parity_audit.negative_network_exits import process_exit_failures
from release_parity_audit.runtime_commands import deploy_cli_prod_docker_dry_run_command
from release_parity_audit.strict_json import DuplicateKeyError, loads_unique
from release_parity_audit.types import CommandResult

PASS: Final = "PASS"
FAIL: Final = "FAIL"
INFRA_BLOCKED: Final = "INFRA_BLOCKED"
SKIPPED_BY_OWNER: Final = "SKIPPED_BY_OWNER"
LANE_STATUSES: tuple[str, ...] = (PASS, FAIL, INFRA_BLOCKED, SKIPPED_BY_OWNER)

LANES_SCHEMA_VERSION = 1
OWNER_AMENDMENT = "#208 owner amendment 2026-09-26"
# Only these checks may be skipped, and only because the owner said so. They are
# never part of a mandatory lane; everything else still runs and is recorded.
OWNER_SKIPPED_CHECKS: dict[str, str] = {
    "entra_real_tenant": (
        "Real Entra tenant journeys (fresh install, login, offboarding, operations) are "
        f"SKIPPED_BY_OWNER ({OWNER_AMENDMENT}); stubbed-Graph contract regressions still run."
    ),
    "linux_runtime": (
        "Linux deployment/runtime journeys are SKIPPED_BY_OWNER "
        f"({OWNER_AMENDMENT}); Linux render/packaging/static checks still run."
    ),
}

METHOD_TEMPLATES: dict[str, str] = {
    "entra": "scripts/deploy/templates/riskhub.env.example",
    "custom": "scripts/deploy/templates/riskhub-native.env.example",
}
SHARED_SECRET_FILES: tuple[str, ...] = ("database_url", "secret_key", "redis_password")
RENDERER = "scripts/deploy/lib/render.py"
ENTRA_STUBBED_GRAPH_REGRESSIONS: tuple[str, ...] = (
    "../tests/backend/pytest/test_sso_exchange.py",
    "../tests/backend/pytest/test_sso_token_service.py",
    "../tests/backend/pytest/test_graph_directory_components.py",
    "../tests/backend/pytest/test_entra_confidential_credentials.py",
    "../tests/backend/pytest/test_ad_deprovision_service.py",
    "../tests/backend/pytest/test_bootstrap_sso_user.py",
    "../tests/backend/pytest/test_directory_lookup.py",
    "../tests/backend/pytest/test_identity_directory_isolation.py",
)
NATIVE_CONTRACT_REGRESSIONS: tuple[str, ...] = (
    "../tests/backend/pytest/test_native_deploy_contracts.py",
)
REGRESSION_SUITES: dict[str, tuple[str, ...]] = {
    "entra_stubbed_graph_contracts": ENTRA_STUBBED_GRAPH_REGRESSIONS,
    "native_contract_regressions": NATIVE_CONTRACT_REGRESSIONS,
}

# Interface for the native negative-network evidence (#208 item 9): one JSON file
# per mandatory lane, ``<results-dir>/<lane-id>.json``. The journeys are #208 item 9's
# plus the native Docker matrix row's "upgrade/restore" (#208 items 17 and 24).
NEGATIVE_NETWORK_SCHEMA = "riskhub.identity-negative-network.v1"
NEGATIVE_NETWORK_REQUIRED_JOURNEYS: tuple[str, ...] = (
    "startup",
    "onboarding",
    "login",
    "refresh",
    "admin",
    "status",
    "doctor",
    "recovery",
    "upgrade",
    "restore",
)
DEFAULT_NEGATIVE_NETWORK_RESULTS = Path("tests") / "results" / "identity-negative-network"
# Internal dependencies the native journeys must visibly reach (non-vacuity), by role.
NEGATIVE_NETWORK_INTERNAL_DEPENDENCIES: tuple[str, ...] = ("postgres", "redis", "smtp")
# Docker-target results name both images they ran (tags) and their content ids.
NEGATIVE_NETWORK_IMAGE_ROLES: tuple[str, ...] = ("runtime", "dbtasks")
_IMAGE_ID_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


def _load_egress_recorder() -> Any:
    """The producer's own egress recorder: the one source of what a Microsoft identity host is.

    Loaded by path (it is a standalone, stdlib-only script mounted into the lane
    containers); importing it installs no hook.
    """
    path = Path(__file__).resolve().parents[3] / "tests" / "backend" / "pytest" / "_native_egress_recorder.py"
    spec = importlib.util.spec_from_file_location("riskhub_native_egress_recorder", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the native egress recorder from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_EGRESS_RECORDER = _load_egress_recorder()
# Every Microsoft identity suffix the recorder refuses must be blocked at the boundary.
NEGATIVE_NETWORK_REQUIRED_BLOCKED_HOSTS: tuple[str, ...] = tuple(
    f"*.{suffix}" for suffix in _EGRESS_RECORDER.MICROSOFT_IDENTITY_SUFFIXES
)


def _is_microsoft_identity_host(host: object) -> bool:
    return bool(_EGRESS_RECORDER.is_microsoft_identity_host(host))

# One valid-looking foreign input per method, used to prove mixed configs are refused.
_FOREIGN_CONFIG_PROBES: dict[str, tuple[str, str]] = {
    "entra": ("LOCAL_MFA_POLICY", "required"),
    "custom": ("ENTRA_TENANT_ID", "00000000-0000-0000-0000-000000000000"),
}
_RENDER_TIMEOUT_SEC = 120
_DEPLOY_TIMEOUT_SEC = 600
_REGRESSION_TIMEOUT_SEC = 1800


@dataclass(frozen=True)
class IdentityLane:
    method: str
    target: str
    mfa_policy: str | None = None

    @property
    def id(self) -> str:
        return "-".join(part for part in (self.method, self.target, self.mfa_policy) if part)

    @property
    def mandatory(self) -> bool:
        # Owner amendment: native Docker lanes for both MFA policies must pass.
        return self.method == "custom" and self.target == "docker"


IDENTITY_LANES: tuple[IdentityLane, ...] = (
    IdentityLane("entra", "docker"),
    IdentityLane("entra", "linux"),
    IdentityLane("custom", "docker", "required"),
    IdentityLane("custom", "docker", "optional"),
    IdentityLane("custom", "linux", "required"),
    IdentityLane("custom", "linux", "optional"),
)
IDENTITY_LANE_IDS: tuple[str, ...] = tuple(lane.id for lane in IDENTITY_LANES)


def lane_by_id(lane_id: str) -> IdentityLane:
    for lane in IDENTITY_LANES:
        if lane.id == lane_id:
            return lane
    raise ValueError(f"unknown identity lane: {lane_id}")


def lane_checks(lane: IdentityLane) -> tuple[str, ...]:
    """Checks a lane must record; shared baseline first, then its target and method branch."""
    checks = ["method_config", "mixed_method_refused", "runtime_render"]
    if lane.target == "docker":
        checks.append("docker_deploy_dry_run")
    else:
        checks.extend(["linux_packaging_static", "linux_runtime"])
    if lane.method == "entra":
        checks.extend(["entra_stubbed_graph_contracts", "entra_real_tenant"])
    else:
        checks.append("native_contract_regressions")
        if lane.target == "docker":
            checks.append("negative_network")
    return tuple(checks)


@dataclass(frozen=True)
class CommandOutcome:
    rc: int
    stdout: str
    stderr: str
    log_path: str


class LaneCommandRunner(Protocol):
    def __call__(
        self,
        command_id: str,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str] | None = None,
        timeout_sec: int = 600,
    ) -> CommandOutcome: ...


def subprocess_lane_runner(
    logs_dir: Path, *, record: Callable[[CommandResult], Any] | None = None
) -> LaneCommandRunner:
    """Run argv without a shell, keep stdout separate and log every command."""

    def run(
        command_id: str,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str] | None = None,
        timeout_sec: int = 600,
    ) -> CommandOutcome:
        started = datetime.now(UTC)
        run_env = os.environ.copy()
        run_env.update(env or {})
        try:
            completed = process.run(
                list(argv),
                cwd=str(cwd),
                env=run_env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            rc, stdout, stderr = completed.returncode, completed.stdout, completed.stderr
        except process.TimeoutExpired as exc:
            rc = 124
            stdout = exc.stdout if isinstance(exc.stdout, str) else ""
            stderr = (exc.stderr if isinstance(exc.stderr, str) else "") + (
                f"\n[TIMEOUT] command exceeded {timeout_sec}s\n"
            )
        except OSError as exc:
            rc, stdout, stderr = 127, "", f"{type(exc).__name__}: {exc}\n"
        ended = datetime.now(UTC)
        log_path = logs_dir / f"{command_id}.log"
        command_text = " ".join(str(part) for part in argv)
        log_path.write_text(
            f"$ {command_text}\n\n[stdout]\n{stdout}\n[stderr]\n{stderr}", encoding="utf-8"
        )
        if record is not None:
            record(
                CommandResult(
                    command_id=command_id,
                    command=command_text,
                    cwd=str(cwd),
                    required=False,
                    rc=rc,
                    start_utc=started.isoformat(),
                    end_utc=ended.isoformat(),
                    duration_sec=round((ended - started).total_seconds(), 3),
                    log_path=str(log_path),
                    timeout_sec=timeout_sec,
                )
            )
        return CommandOutcome(rc=rc, stdout=stdout, stderr=stderr, log_path=str(log_path))

    return run


@dataclass(frozen=True)
class LaneCheckResult:
    check_id: str
    status: str
    reason: str
    evidence: tuple[str, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.check_id,
            "status": self.status,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "details": dict(self.details),
            "owner_skip": self.check_id in OWNER_SKIPPED_CHECKS and self.status == SKIPPED_BY_OWNER,
        }


@dataclass(frozen=True)
class LaneLayout:
    template: str
    template_sha256: str
    config_path: Path
    secret_dir: Path
    runtime_dir: Path
    secret_files: tuple[str, ...]


@dataclass(frozen=True)
class LaneRecord:
    lane: IdentityLane
    checks: tuple[LaneCheckResult, ...]
    layout: LaneLayout | None = None


@dataclass
class IdentityLaneContext:
    repo_root: Path
    work_root: Path
    candidate_git_sha: str | None
    negative_network_dir: Path
    run: LaneCommandRunner
    render_python: str = sys.executable
    regression_python: str | None = None
    # Why each considered interpreter was refused; cited when the regressions are INFRA_BLOCKED.
    regression_python_rejected: tuple[str, ...] = ()
    regression_cache: dict[str, LaneCheckResult] = field(default_factory=dict)


def aggregate_lane_status(lane: IdentityLane, checks: Iterable[LaneCheckResult]) -> str:
    """One status per lane; a missing, unknown or unauthorized result is never PASS."""
    results = list(checks)
    expected = lane_checks(lane)
    by_id = {result.check_id: result for result in results}
    statuses: list[str] = []
    for result in results:
        if result.status not in LANE_STATUSES or result.check_id not in expected:
            statuses.append(FAIL)
        elif result.status == SKIPPED_BY_OWNER and (
            lane.mandatory or result.check_id not in OWNER_SKIPPED_CHECKS
        ):
            statuses.append(FAIL)
        else:
            statuses.append(result.status)
    if FAIL in statuses:
        return FAIL
    if any(check_id not in by_id for check_id in expected) or INFRA_BLOCKED in statuses:
        return INFRA_BLOCKED
    if SKIPPED_BY_OWNER in statuses:
        return SKIPPED_BY_OWNER
    return PASS


def lane_blocks_release(lane: IdentityLane, status: str) -> bool:
    if status == PASS:
        return False
    return not (status == SKIPPED_BY_OWNER and not lane.mandatory)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _render_lane_config(template_text: str, overrides: Mapping[str, str]) -> str:
    pending = dict(overrides)
    lines = []
    for raw_line in template_text.splitlines():
        key = raw_line.split("=", 1)[0].strip()
        if not raw_line.lstrip().startswith("#") and "=" in raw_line and key in pending:
            lines.append(f"{key}={pending.pop(key)}")
        else:
            lines.append(raw_line)
    lines.extend(f"{key}={value}" for key, value in pending.items())
    return "\n".join(lines) + "\n"


def _lane_secret_material(name: str) -> str:
    if name == "database_url":
        password = secure_random.token_urlsafe(18)
        return f"postgresql+asyncpg://riskhub:{password}@postgres.example.com:5432/riskhub\n"
    if name == "local_auth_keyring":
        return json.dumps(
            {
                "version": 1,
                "purposes": {
                    purpose: {
                        "active": "v1",
                        "keys": {"v1": base64.b64encode(secure_random.token_bytes(32)).decode()},
                    }
                    for purpose in ("delivery", "totp", "action")
                },
            }
        )
    if name == "local_recovery_approvers":
        return json.dumps(
            {
                "version": 1,
                "approvers": [
                    {
                        "id": f"parity-approver-{index}",
                        "name": f"Release parity approver {index}",
                        "public_key": base64.b64encode(secure_random.token_bytes(32)).decode(),
                    }
                    for index in (1, 2)
                ],
            }
        )
    return secure_random.token_urlsafe(32) + "\n"


# Owned secret files a lane materializes. Certificate credentials, the optional native
# blocklist and private SMTP CA are not part of the default lane layouts.
_LANE_METHOD_SECRET_FILES: dict[str, tuple[str, ...]] = {
    "entra": ("entra_client_secret",),
    "custom": ("local_auth_keyring", "local_recovery_approvers", "local_smtp_password"),
}


def _write_secret(path: Path, value: str) -> None:
    # Read-only at rest (deploy.sh refuses writable secrets); replace, never rewrite.
    path.unlink(missing_ok=True)
    path.write_text(value, encoding="utf-8")
    path.chmod(0o400)


def prepare_lane_layout(lane: IdentityLane, *, repo_root: Path, work_dir: Path) -> LaneLayout:
    """Render the lane config from its own template and its own secret files."""
    template = METHOD_TEMPLATES[lane.method]
    template_path = repo_root / template
    overrides = {"LOCAL_MFA_POLICY": lane.mfa_policy} if lane.mfa_policy else {}
    foreign_keys = set(IDENTITY_METHOD_CONFIG_KEYS[_other_method(lane.method)])
    if foreign_keys & set(overrides):
        raise ValueError(f"lane {lane.id} overrides another method's keys")
    secret_files = (*SHARED_SECRET_FILES, *_LANE_METHOD_SECRET_FILES[lane.method])
    if not set(_LANE_METHOD_SECRET_FILES[lane.method]) <= set(IDENTITY_METHOD_SECRET_FILES[lane.method]):
        raise ValueError(f"lane {lane.id} secret layout is not owned by its method")

    work_dir.mkdir(parents=True, exist_ok=True)
    config_path = work_dir / "riskhub.env"
    secret_dir = work_dir / "secrets"
    runtime_dir = work_dir / "runtime"
    config_path.write_text(
        _render_lane_config(template_path.read_text(encoding="utf-8"), overrides),
        encoding="utf-8",
    )
    config_path.chmod(0o600)
    for directory in (secret_dir, runtime_dir):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o750)
    for name in secret_files:
        _write_secret(secret_dir / name, _lane_secret_material(name))
    return LaneLayout(
        template=template,
        template_sha256=_sha256(template_path),
        config_path=config_path,
        secret_dir=secret_dir,
        runtime_dir=runtime_dir,
        secret_files=tuple(secret_files),
    )


def _other_method(method: str) -> str:
    return next(name for name in IDENTITY_PROFILE_CHOICES if name != method)


def _command_id(lane: IdentityLane, step: str) -> str:
    return f"identity_lane_{lane.id}_{step}".replace("-", "_")


def _render(
    context: IdentityLaneContext, lane: IdentityLane, step: str, *args: str | Path
) -> CommandOutcome:
    return context.run(
        _command_id(lane, step),
        [context.render_python, str(context.repo_root / RENDERER), *map(str, args)],
        cwd=context.repo_root,
        timeout_sec=_RENDER_TIMEOUT_SEC,
    )


def _first_line(text: str) -> str:
    stripped = text.strip()
    return stripped.splitlines()[-1][:300] if stripped else ""


def check_method_config(
    lane: IdentityLane, layout: LaneLayout, context: IdentityLaneContext
) -> LaneCheckResult:
    config = _parse_env_text(layout.config_path.read_text(encoding="utf-8"))
    present = sorted(os.listdir(layout.secret_dir))
    foreign = list(foreign_identity_method_inputs(lane.method, config, present))
    details: dict[str, Any] = {
        "template": layout.template,
        "template_sha256": layout.template_sha256,
        "config_keys": sorted(config),
        "secret_files": present,
        "foreign_inputs": foreign,
        "profile": None,
    }
    if foreign:
        return LaneCheckResult(
            "method_config",
            FAIL,
            "lane layout carries another method's inputs: " + ", ".join(foreign),
            details=details,
        )
    validated = _render(
        context, lane, "validate_profile", "validate-profile", "--config", layout.config_path,
        "--secret-dir", layout.secret_dir,
    )
    admitted = _render(
        context, lane, "admit_release", "admit-release", "--config", layout.config_path,
        "--secret-dir", layout.secret_dir,
    )
    evidence = (validated.log_path, admitted.log_path)
    profile = validated.stdout.strip()
    details["profile"] = profile or None
    if validated.rc != 0:
        reason = f"validate-profile refused the lane config: {_first_line(validated.stderr)}"
        return LaneCheckResult("method_config", FAIL, reason, evidence, details)
    if profile != lane.method:
        reason = f"validate-profile reported profile {profile!r}, expected {lane.method!r}"
        return LaneCheckResult("method_config", FAIL, reason, evidence, details)
    if admitted.rc != 0:
        reason = f"admit-release refused the lane config: {_first_line(admitted.stderr)}"
        return LaneCheckResult("method_config", FAIL, reason, evidence, details)
    return LaneCheckResult(
        "method_config",
        PASS,
        f"{layout.template} validates as {profile!r} and is admitted for release",
        evidence,
        details,
    )


def check_mixed_method_refused(
    lane: IdentityLane, layout: LaneLayout, context: IdentityLaneContext
) -> LaneCheckResult:
    """A lane config with one foreign key, or one foreign secret file, must be refused."""
    other = _other_method(lane.method)
    foreign_key, foreign_value = _FOREIGN_CONFIG_PROBES[lane.method]
    foreign_file = IDENTITY_METHOD_SECRET_FILES[other][0]
    base = layout.config_path.parent

    mixed_config = base / "mixed-config.env"
    mixed_config.write_text(
        layout.config_path.read_text(encoding="utf-8") + f"{foreign_key}={foreign_value}\n",
        encoding="utf-8",
    )
    mixed_secrets = base / "mixed-secrets"
    if mixed_secrets.exists():
        shutil.rmtree(mixed_secrets)
    shutil.copytree(layout.secret_dir, mixed_secrets)
    _write_secret(mixed_secrets / foreign_file, "release-parity-foreign-method-material\n")

    variants = (
        ("config", foreign_key, mixed_config, layout.secret_dir),
        ("secret", foreign_file, layout.config_path, mixed_secrets),
    )
    evidence: list[str] = []
    accepted: list[str] = []
    unnamed: list[str] = []
    for variant, name, config_path, secret_dir in variants:
        for command in ("validate-profile", "admit-release"):
            outcome = _render(
                context,
                lane,
                f"mixed_{variant}_{command.replace('-', '_')}",
                command,
                "--config",
                config_path,
                "--secret-dir",
                secret_dir,
            )
            evidence.append(outcome.log_path)
            if outcome.rc == 0:
                accepted.append(f"{command} with foreign {name}")
            elif name not in outcome.stderr:
                unnamed.append(f"{command} did not name foreign {name}")
    shutil.rmtree(mixed_secrets, ignore_errors=True)
    details = {"foreign_config_key": foreign_key, "foreign_secret_file": foreign_file}
    if accepted:
        return LaneCheckResult(
            "mixed_method_refused",
            FAIL,
            "renderer accepted a mixed-method layout: " + "; ".join(accepted),
            tuple(evidence),
            details,
        )
    if unnamed:
        return LaneCheckResult(
            "mixed_method_refused", FAIL, "; ".join(unnamed), tuple(evidence), details
        )
    return LaneCheckResult(
        "mixed_method_refused",
        PASS,
        f"validate-profile and admit-release refuse {foreign_key} and {foreign_file} by name",
        tuple(evidence),
        details,
    )


def check_runtime_render(
    lane: IdentityLane, layout: LaneLayout, context: IdentityLaneContext
) -> LaneCheckResult:
    out_dir = layout.config_path.parent / f"rendered-{lane.target}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    written = _render(
        context, lane, "write_runtime", "write-runtime", "--config", layout.config_path,
        "--target", lane.target, "--secret-dir", layout.secret_dir, "--runtime-dir",
        layout.runtime_dir, "--out-dir", out_dir,
    )
    evidence = [written.log_path]
    backend_env = out_dir / "backend.env"
    if written.rc != 0 or not backend_env.is_file():
        reason = f"write-runtime --target {lane.target} failed: {_first_line(written.stderr)}"
        return LaneCheckResult("runtime_render", FAIL, reason, tuple(evidence))
    rendered = _parse_env_text(backend_env.read_text(encoding="utf-8"))
    problems: list[str] = []
    expected_tuple = IDENTITY_PROFILE_CHOICES[lane.method]
    if (rendered.get("AUTH_MODE"), rendered.get("DIRECTORY_PROVIDER")) != expected_tuple:
        problems.append(f"rendered identity tuple is not {expected_tuple}")
    foreign = list(foreign_identity_method_inputs(lane.method, rendered))
    if foreign:
        problems.append("rendered runtime carries foreign keys: " + ", ".join(foreign))
    if lane.mfa_policy and rendered.get("LOCAL_MFA_POLICY") != lane.mfa_policy:
        problems.append(f"rendered LOCAL_MFA_POLICY is not {lane.mfa_policy}")
    revalidated = _render(
        context, lane, "validate_rendered_runtime", "validate-profile", "--config", backend_env,
        "--secret-dir", layout.secret_dir,
    )
    evidence.append(revalidated.log_path)
    if revalidated.rc != 0 or revalidated.stdout.strip() != lane.method:
        problems.append(
            f"rendered runtime does not revalidate as {lane.method!r}: "
            f"{_first_line(revalidated.stderr) or revalidated.stdout.strip()}"
        )
    details = {"rendered_keys": sorted(rendered), "foreign_inputs": foreign}
    if problems:
        return LaneCheckResult("runtime_render", FAIL, "; ".join(problems), tuple(evidence), details)
    return LaneCheckResult(
        "runtime_render",
        PASS,
        f"{lane.target} runtime renders only shared and {lane.method} keys and revalidates",
        tuple(evidence),
        details,
    )


def check_docker_deploy_dry_run(
    lane: IdentityLane, layout: LaneLayout, context: IdentityLaneContext
) -> LaneCheckResult:
    command = deploy_cli_prod_docker_dry_run_command(
        runtime_dir=layout.runtime_dir, config=layout.config_path, secret_dir=layout.secret_dir
    )
    outcome = context.run(
        _command_id(lane, "docker_deploy_dry_run"),
        ["bash", "-c", command],
        cwd=context.repo_root,
        timeout_sec=_DEPLOY_TIMEOUT_SEC,
    )
    if outcome.rc != 0:
        reason = f"deploy.sh --target docker --dry-run failed: {_first_line(outcome.stderr)}"
        return LaneCheckResult("docker_deploy_dry_run", FAIL, reason, (outcome.log_path,))
    return LaneCheckResult(
        "docker_deploy_dry_run",
        PASS,
        "deploy.sh deploy --target docker --dry-run accepts the lane layout",
        (outcome.log_path,),
    )


def check_linux_packaging_static(
    lane: IdentityLane, layout: LaneLayout, context: IdentityLaneContext
) -> LaneCheckResult:
    release_root = "/opt/riskhub/releases/release-parity"
    steps: list[tuple[str, list[str | Path]]] = [
        ("linux_backend_unit", ["render-linux-backend-unit", "--config", layout.config_path,
                                "--runtime-dir", layout.runtime_dir]),
        ("linux_scheduler_unit", ["render-linux-scheduler-unit", "--runtime-dir", layout.runtime_dir]),
        ("linux_redis_unit", ["render-linux-redis-unit", "--secret-dir", layout.secret_dir]),
        ("linux_site", ["render-linux-site", "--config", layout.config_path, "--release-root", release_root]),
        ("linux_nginx_full", ["render-linux-nginx-full", "--config", layout.config_path,
                              "--release-root", release_root]),
    ]
    evidence: list[str] = []
    failures: list[str] = []
    for step, args in steps:
        outcome = _render(context, lane, step, *args)
        evidence.append(outcome.log_path)
        if outcome.rc != 0 or not outcome.stdout.strip():
            failures.append(f"{args[0]}: {_first_line(outcome.stderr) or 'empty output'}")
    syntax = context.run(
        _command_id(lane, "linux_shell_syntax"),
        ["bash", "-n", "scripts/deploy.sh", "scripts/deploy/lib/linux.sh",
         "scripts/release/build_linux_bundle.sh"],
        cwd=context.repo_root,
        timeout_sec=_RENDER_TIMEOUT_SEC,
    )
    evidence.append(syntax.log_path)
    if syntax.rc != 0:
        failures.append(f"shell syntax: {_first_line(syntax.stderr)}")
    if failures:
        return LaneCheckResult("linux_packaging_static", FAIL, "; ".join(failures), tuple(evidence))
    return LaneCheckResult(
        "linux_packaging_static",
        PASS,
        "Linux units, site and nginx render for the lane; deploy/bundle scripts parse",
        tuple(evidence),
    )


def check_regression_suite(
    check_id: str, lane: IdentityLane, context: IdentityLaneContext
) -> LaneCheckResult:
    """Run a method's offline contract regressions once per audit and share the result."""
    cached = context.regression_cache.get(check_id)
    if cached is not None:
        return cached
    suite = REGRESSION_SUITES[check_id]
    if context.regression_python is None:
        rejected = list(context.regression_python_rejected)
        result = LaneCheckResult(
            check_id,
            INFRA_BLOCKED,
            "no backend interpreter with pytest is available "
            "(set RISKHUB_IDENTITY_LANE_PYTHON or BACKEND_PYTHON, or create backend/.venv)"
            + (f"; rejected: {'; '.join(rejected)}" if rejected else ""),
            details={"tests": list(suite), "rejected_interpreters": rejected},
        )
    else:
        outcome = context.run(
            f"identity_lane_{check_id}",
            [context.regression_python, "-m", "pytest", "-q", "--no-cov", "-p", "no:cacheprovider", *suite],
            cwd=context.repo_root / "backend",
            timeout_sec=_REGRESSION_TIMEOUT_SEC,
        )
        summary = _first_line(outcome.stdout) or _first_line(outcome.stderr)
        result = LaneCheckResult(
            check_id,
            PASS if outcome.rc == 0 else FAIL,
            f"pytest rc={outcome.rc}: {summary}",
            (outcome.log_path,),
            {"tests": list(suite), "rc": outcome.rc},
        )
    context.regression_cache[check_id] = result
    return result


def evaluate_negative_network_result(
    lane: IdentityLane, results_dir: Path, candidate_git_sha: str | None
) -> LaneCheckResult:
    """Consume the per-lane zero-Microsoft-egress result (#208 item 9)."""
    path = results_dir / f"{lane.id}.json"
    check_id = "negative_network"
    if not path.is_file():
        return LaneCheckResult(
            check_id, INFRA_BLOCKED, f"no negative-network result for {lane.id} at {path}"
        )
    evidence = (str(path),)
    try:
        payload = loads_unique(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, DuplicateKeyError) as exc:
        return LaneCheckResult(check_id, FAIL, f"malformed negative-network result: {exc}", evidence)
    if not isinstance(payload, dict):
        return LaneCheckResult(check_id, FAIL, "malformed negative-network result: not an object", evidence)

    def fail(reason: str) -> LaneCheckResult:
        return LaneCheckResult(check_id, FAIL, reason, evidence, details)

    attempts = payload.get("microsoft_identity_connection_attempts")
    journeys = payload.get("journeys")
    details: dict[str, Any] = {
        "result_sha256": _sha256(path),
        "status_reported": payload.get("status"),
        "microsoft_identity_connection_attempts": attempts,
        "blocked_hosts": payload.get("blocked_hosts"),
        "journeys": journeys,
        "command": payload.get("command"),
        **{
            key: payload.get(key)
            for key in (
                "schema",
                "candidate_git_sha",
                "mfa_policy",
                "exit_code",
                "process_exits",
                "observed_events",
                "internal_dependencies",
                "images",
                "image_ids",
                "boundary",
            )
        },
    }
    if payload.get("schema") != NEGATIVE_NETWORK_SCHEMA:
        return fail(f"negative-network result schema is not {NEGATIVE_NETWORK_SCHEMA}")
    for key, expected in (
        ("lane", lane.id),
        ("method", lane.method),
        ("target", lane.target),
        ("mfa_policy", lane.mfa_policy),
    ):
        if payload.get(key) != expected:
            return fail(f"negative-network result {key} is {payload.get(key)!r}, expected {expected!r}")
    if candidate_git_sha is None or payload.get("candidate_git_sha") != candidate_git_sha:
        return fail("negative-network result is for another candidate commit")
    status = payload.get("status")
    if status == INFRA_BLOCKED:
        return LaneCheckResult(
            check_id,
            INFRA_BLOCKED,
            f"negative-network run was infrastructure-blocked: {payload.get('reason', 'no reason given')}",
            evidence,
            details,
        )
    if status == FAIL:
        return fail(f"negative-network run reported FAIL: {payload.get('reason', 'no reason given')}")
    if status != PASS:
        return fail(f"negative-network result status {status!r} is not PASS, FAIL or INFRA_BLOCKED")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        return fail("negative-network result has no integer Microsoft identity attempt count")
    attempt_log = payload.get("attempts")
    if not isinstance(attempt_log, list) or not all(isinstance(item, dict) for item in attempt_log):
        return fail("negative-network result has no attempts list to recount")
    # Reclassify every destination with the recorder's own policy, whatever its label.
    recounted = sum(
        1
        for item in attempt_log
        if item.get("violation") == "microsoft" or _is_microsoft_identity_host(item.get("host"))
    )
    if recounted != attempts:
        return fail(
            f"attempts list records {recounted} Microsoft identity attempt(s) "
            f"but microsoft_identity_connection_attempts is {attempts}"
        )
    if attempts != 0:
        return fail(f"{attempts} Microsoft identity/Graph connection attempt(s) observed; zero required")
    violations = [item for item in attempt_log if item.get("violation")]
    if violations:
        return fail(f"{len(violations)} egress violation(s) recorded in attempts; zero required")
    if attempt_log:
        return fail(f"{len(attempt_log)} egress attempt(s) recorded; a PASS records none")
    exit_code = payload.get("exit_code")
    if type(exit_code) is not int or exit_code != 0:
        return fail(f"negative-network command exit code is {exit_code!r}, expected integer 0")
    # Recomputed from the recorded processes with the producer's own rule (R3-5).
    exit_failures = process_exit_failures(payload.get("process_exits"))
    if exit_failures:
        return fail("; ".join(exit_failures))
    hosts = payload.get("blocked_hosts")
    if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) and h for h in hosts):
        return fail("negative-network result lists no blocked_hosts at the environment boundary")
    unlisted = [host for host in NEGATIVE_NETWORK_REQUIRED_BLOCKED_HOSTS if host not in hosts]
    if unlisted:
        return fail("negative-network blocked_hosts omits Microsoft identity hosts: " + ", ".join(unlisted))
    covered = set(journeys) if isinstance(journeys, list) else set()
    missing = [name for name in NEGATIVE_NETWORK_REQUIRED_JOURNEYS if name not in covered]
    if missing:
        return fail("negative-network result does not cover journeys: " + ", ".join(missing))
    vacuous = _negative_network_vacuity(payload, lane)
    if vacuous:
        return fail(vacuous)
    return LaneCheckResult(
        check_id,
        PASS,
        "zero Microsoft identity/Graph connection attempts across all native journeys",
        evidence,
        details,
    )


def _port(destination: object) -> str | None:
    if not isinstance(destination, str) or ":" not in destination:
        return None
    host, port = destination.rsplit(":", 1)
    return port if host and port.isdigit() else None


# A recorder connect event carries the resolved address, so a dependency declared as
# ``localhost`` shows up as a loopback literal.
_LOCALHOST_ADDRESSES = frozenset({"localhost", "127.0.0.1", "::1"})


def _undeclared_destinations(
    destinations: list[object], dependencies: Mapping[str, object], boundary: object, lane: IdentityLane
) -> list[str]:
    """Destinations whose host is not a declared dependency host (or the recorded bridge gateway).

    Hosts are compared, never classified: an IP literal is internal only when it is
    declared, so no Microsoft (or any other) address can pass as internal (R3-5).
    """
    allowed = {
        str(value).rsplit(":", 1)[0] for value in dependencies.values() if _port(value) is not None
    }
    if "localhost" in allowed:
        allowed |= _LOCALHOST_ADDRESSES
    gateway = boundary.get("gateway") if isinstance(boundary, dict) else None
    if lane.target == "docker" and isinstance(gateway, str) and gateway:
        allowed.add(gateway)
    return [
        str(item)
        for item in destinations
        if _port(item) is None or str(item).rsplit(":", 1)[0] not in allowed
    ]


def _negative_network_vacuity(payload: Mapping[str, Any], lane: IdentityLane) -> str | None:
    """Why a PASS-shaped result does not prove the journeys ran inside the boundary, or None."""
    observed = payload.get("observed_events")
    if isinstance(observed, bool) or not isinstance(observed, int) or observed <= 0:
        return "negative-network result observed no recorder events (observed_events must be > 0)"
    destinations = payload.get("internal_destinations")
    if not isinstance(destinations, list) or not destinations:
        return "negative-network result lists no internal_destinations"
    microsoft = [
        item for item in destinations if isinstance(item, str) and _is_microsoft_identity_host(item.rsplit(":", 1)[0])
    ]
    if microsoft:
        return "negative-network result reached a Microsoft identity destination: " + ", ".join(microsoft)
    seen_ports = {_port(item) for item in destinations} - {None}
    dependencies = payload.get("internal_dependencies")
    if not isinstance(dependencies, dict):
        return "negative-network result has no internal_dependencies"
    undeclared = _undeclared_destinations(destinations, dependencies, payload.get("boundary"), lane)
    if undeclared:
        return (
            "negative-network internal_destinations are not declared internal dependency hosts: "
            + ", ".join(undeclared)
        )
    for role in NEGATIVE_NETWORK_INTERNAL_DEPENDENCIES:
        port = _port(dependencies.get(role))
        if port is None:
            return f"negative-network result internal_dependencies.{role} is not host:port"
        if port not in seen_ports:
            return f"internal dependency {role} ({dependencies.get(role)}) was never reached"
    if lane.target != "docker":
        return None
    images, image_ids = payload.get("images"), payload.get("image_ids")
    for role in NEGATIVE_NETWORK_IMAGE_ROLES:
        if not isinstance(images, dict) or not isinstance(images.get(role), str) or not images[role]:
            return f"negative-network result names no {role} image"
        image_id = image_ids.get(role) if isinstance(image_ids, dict) else None
        if not isinstance(image_id, str) or not _IMAGE_ID_PATTERN.fullmatch(image_id):
            return f"negative-network result image_ids.{role} is not a sha256 image id"
    # The producer refuses PASS on the same rule set (negative_network_boundary.py).
    unproven = boundary_failures(payload.get("boundary"))
    if unproven:
        return "negative-network docker boundary is not proven closed: " + "; ".join(unproven)
    return None


def _owner_skip(check_id: str) -> LaneCheckResult:
    return LaneCheckResult(
        check_id, SKIPPED_BY_OWNER, OWNER_SKIPPED_CHECKS[check_id], details={"reference": OWNER_AMENDMENT}
    )


def _infra_blocked(check_id: str, exc: BaseException) -> LaneCheckResult:
    return LaneCheckResult(check_id, INFRA_BLOCKED, f"check could not run: {type(exc).__name__}: {exc}")


def run_lane(lane: IdentityLane, context: IdentityLaneContext) -> LaneRecord:
    try:
        layout = prepare_lane_layout(lane, repo_root=context.repo_root, work_dir=context.work_root / lane.id)
    except (OSError, ValueError) as exc:
        return LaneRecord(lane=lane, checks=(_infra_blocked("method_config", exc),))
    checks: list[LaneCheckResult] = []
    layout_checks: dict[str, Callable[[IdentityLane, LaneLayout, IdentityLaneContext], LaneCheckResult]] = {
        "method_config": check_method_config,
        "mixed_method_refused": check_mixed_method_refused,
        "runtime_render": check_runtime_render,
        "docker_deploy_dry_run": check_docker_deploy_dry_run,
        "linux_packaging_static": check_linux_packaging_static,
    }
    for check_id in lane_checks(lane):
        try:
            if check_id in OWNER_SKIPPED_CHECKS:
                checks.append(_owner_skip(check_id))
            elif check_id in layout_checks:
                checks.append(layout_checks[check_id](lane, layout, context))
            elif check_id in REGRESSION_SUITES:
                checks.append(check_regression_suite(check_id, lane, context))
            elif check_id == "negative_network":
                checks.append(
                    evaluate_negative_network_result(
                        lane, context.negative_network_dir, context.candidate_git_sha
                    )
                )
        except (OSError, ValueError, process.SubprocessError) as exc:
            checks.append(_infra_blocked(check_id, exc))
    return LaneRecord(lane=lane, checks=tuple(checks), layout=layout)


def summarize_lanes(
    records: Sequence[LaneRecord],
    *,
    candidate_git_sha: str | None,
    negative_network_dir: Path,
) -> dict[str, Any]:
    lanes: list[dict[str, Any]] = []
    for record in records:
        status = aggregate_lane_status(record.lane, record.checks)
        layout = record.layout
        lanes.append(
            {
                "id": record.lane.id,
                "method": record.lane.method,
                "target": record.lane.target,
                "mfa_policy": record.lane.mfa_policy,
                "mandatory": record.lane.mandatory,
                "status": status,
                "blocks_release": lane_blocks_release(record.lane, status),
                "owner_amendment": OWNER_AMENDMENT if status == SKIPPED_BY_OWNER else None,
                "template": METHOD_TEMPLATES[record.lane.method],
                "template_sha256": layout.template_sha256 if layout else None,
                "secret_files": list(layout.secret_files) if layout else [],
                "checks": [check.to_json() for check in record.checks],
            }
        )
    selected = [lane["id"] for lane in lanes]
    blocking = [lane["id"] for lane in lanes if lane["blocks_release"]]
    matrix_complete = set(selected) == set(IDENTITY_LANE_IDS)
    return {
        "schema_version": LANES_SCHEMA_VERSION,
        "contract": "ADR-019 section 5",
        "owner_amendment": OWNER_AMENDMENT,
        "candidate_git_sha": candidate_git_sha,
        "matrix_lanes": list(IDENTITY_LANE_IDS),
        "selected_lanes": selected,
        "negative_network_results_dir": str(negative_network_dir),
        "negative_network_schema": NEGATIVE_NETWORK_SCHEMA,
        "lanes": lanes,
        "statuses": {lane["id"]: lane["status"] for lane in lanes},
        "status_counts": {status: sum(1 for lane in lanes if lane["status"] == status) for status in LANE_STATUSES},
        "blocking_lanes": blocking,
        "owner_skipped_lanes": [lane["id"] for lane in lanes if lane["status"] == SKIPPED_BY_OWNER],
        "selected_lanes_acceptable": bool(lanes) and not blocking,
        "matrix_complete": matrix_complete,
        "release_acceptable": matrix_complete and not blocking,
    }


def run_identity_lanes(
    context: IdentityLaneContext, lane_ids: Sequence[str] | None = None
) -> dict[str, Any]:
    lanes = [lane_by_id(lane_id) for lane_id in lane_ids] if lane_ids else list(IDENTITY_LANES)
    records = [run_lane(lane, context) for lane in lanes]
    return summarize_lanes(
        records,
        candidate_git_sha=context.candidate_git_sha,
        negative_network_dir=context.negative_network_dir,
    )


@dataclass(frozen=True)
class RegressionInterpreter:
    """The interpreter chosen for the lane regressions, and why the others were refused."""

    python: str | None
    rejected: tuple[str, ...] = ()


_REGRESSION_PROBE_TIMEOUT_SEC = 60


def resolve_regression_python(
    repo_root: Path, environ: Mapping[str, str] | None = None
) -> RegressionInterpreter:
    """First interpreter that can run the backend regressions (pytest + app deps).

    Never raises: a missing backend directory or an interpreter whose probe cannot run
    is recorded as a rejection, so the regression checks are INFRA_BLOCKED with a reason
    instead of the probe aborting the whole audit.

    ``environ`` defaults to this process's environment. This phase owns that read: the
    audit facade delegates environment and process work to its phases.
    """
    if environ is None:
        environ = os.environ
    backend_dir = repo_root / "backend"
    if not backend_dir.is_dir():
        return RegressionInterpreter(None, (f"{backend_dir}: no backend directory to run regressions from",))
    explicit = [environ.get(name, "") for name in ("RISKHUB_IDENTITY_LANE_PYTHON", "BACKEND_PYTHON")]
    defaults = [str(backend_dir / ".venv" / "bin" / "python"), str(backend_dir / "venv" / "bin" / "python")]
    rejected: list[str] = []
    for candidate in [*explicit, *defaults]:
        if not candidate:
            continue
        if not Path(candidate).is_file():
            if candidate in explicit:
                rejected.append(f"{candidate}: not a file")
            continue
        try:
            probe = process.run(
                [candidate, "-c", "import pytest, fastapi, sqlalchemy"],
                cwd=str(backend_dir),
                capture_output=True,
                check=False,
                timeout=_REGRESSION_PROBE_TIMEOUT_SEC,
            )
        except (OSError, process.SubprocessError) as exc:
            rejected.append(f"{candidate}: probe could not run ({type(exc).__name__})")
            continue
        if probe.returncode == 0:
            return RegressionInterpreter(candidate, tuple(rejected))
        rejected.append(f"{candidate}: cannot import pytest, fastapi and sqlalchemy")
    return RegressionInterpreter(None, tuple(rejected))
