"""Contract checks for the unified deployment renderer."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from redis.connection import parse_url

from tests.backend.pytest._credential_fixtures import TEST_SIGNING_KEY, private_key_pem

REPO_ROOT = Path(__file__).resolve().parents[3]
RENDERER = REPO_ROOT / "scripts" / "deploy" / "lib" / "render.py"
DEFAULT_DOCKER_NETWORK_SUBNET = "172.31.255.0/24"

# R3-CI-1: the release audits run this suite as an unprivileged runner; a root run
# must refuse in-place writes to protected fixture files the same way.
pytestmark = pytest.mark.usefixtures("unprivileged_write_semantics")


def _write_config(path: Path, **overrides: str) -> None:
    values = {
        "PUBLIC_URL": "https://riskhub.example.com",
        "ENTRA_TENANT_ID": "00000000-0000-0000-0000-000000000000",
        "ENTRA_CLIENT_ID": "11111111-1111-1111-1111-111111111111",
        "BOOTSTRAP_ADMIN_EMAIL": "admin@example.com",
        "BOOTSTRAP_CRO_EMAIL": "cro@example.com",
        "API_WORKERS": "4",
        "FRONTEND_BIND_PORT": "18080",
    }
    values.update(overrides)
    path.write_text(
        "\n".join(f"{key}={value}" for key, value in values.items()) + "\n",
        encoding="utf-8",
    )


def _write_secrets(path: Path, **overrides: str) -> None:
    values = {
        "database_url": "postgresql+asyncpg://riskhub:secret@postgres.example.com:5432/riskhub\n",
        "secret_key": TEST_SIGNING_KEY + "\n",
        "redis_password": "redis-secret\n",
        "entra_client_secret": "entra-client-secret\n",
    }
    values.update(overrides)
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o750)
    for key, value in values.items():
        secret_path = path / key
        secret_path.write_text(value, encoding="utf-8")
        secret_path.chmod(0o440)


def _parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        if not raw_line or raw_line.startswith("#") or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        values[key] = value
    return values


def _source_shell_assignments(path: Path, *keys: str) -> dict[str, str]:
    shell_script = (
        "set -euo pipefail; "
        'metadata_path="$1"; '
        "shift; "
        'source "$metadata_path"; '
        'for key in "$@"; do printf "%s=%s\\n" "$key" "${!key}"; done'
    )
    result = subprocess.run(
        [
            "bash",
            "-lc",
            shell_script,
            "bash",
            str(path),
            *keys,
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    values: dict[str, str] = {}
    for raw_line in result.stdout.splitlines():
        if not raw_line or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        values[key] = value
    return values


def test_renderer_derives_public_url_hosts_and_target_specific_redis_urls_without_emitting_raw_secrets() -> (
    None
):
    with tempfile.TemporaryDirectory(prefix="riskhub-deploy-render-") as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        docker_out = tmp / "docker"
        linux_out = tmp / "linux"
        _write_config(config_path)
        _write_secrets(secret_dir)

        subprocess.run(
            [
                "python3",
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
                str(docker_out),
            ],
            cwd=REPO_ROOT,
            check=True,
        )
        subprocess.run(
            [
                "python3",
                str(RENDERER),
                "write-runtime",
                "--config",
                str(config_path),
                "--target",
                "linux",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
                "--out-dir",
                str(linux_out),
            ],
            cwd=REPO_ROOT,
            check=True,
        )

        docker_backend = _parse_env(docker_out / "backend.env")
        linux_backend = _parse_env(linux_out / "backend.env")
        docker_meta = _source_shell_assignments(
            docker_out / "metadata.env",
            "SERVER_NAME",
            "FRONTEND_BIND_PORT",
            "DOCKER_NETWORK_SUBNET",
            "ENTRA_GRAPH_CREDENTIAL_MODE",
        )
        linux_meta = _source_shell_assignments(
            linux_out / "metadata.env", "BACKEND_BIND_PORT"
        )

        assert docker_backend["CORS_ORIGINS"] == '["https://riskhub.example.com"]'
        assert docker_backend["ALLOWED_HOSTS"] == '["riskhub.example.com"]'
        assert (
            docker_backend["TRUSTED_PROXIES"]
            == f'["127.0.0.1", "::1", "{DEFAULT_DOCKER_NETWORK_SUBNET}"]'
        )
        assert docker_backend["DOCKER_NETWORK_SUBNET"] == DEFAULT_DOCKER_NETWORK_SUBNET
        assert linux_backend["TRUSTED_PROXIES"] == '["127.0.0.1", "::1"]'
        assert docker_backend["REFRESH_TOKEN_MIGRATION_GRACE"] == "false"
        assert linux_backend["REFRESH_TOKEN_MIGRATION_GRACE"] == "false"
        assert docker_backend["ACCESS_TOKEN_EXPIRE_MINUTES"] == "30"
        assert linux_backend["ACCESS_TOKEN_EXPIRE_MINUTES"] == "30"
        assert docker_backend["PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES"] == "15"
        assert linux_backend["PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES"] == "15"
        assert "DOCKER_NETWORK_SUBNET" not in linux_backend
        assert docker_backend["DATABASE_URL_FILE"] == str(secret_dir / "database_url")
        assert docker_backend["SECRET_KEY_FILE"] == str(secret_dir / "secret_key")
        assert docker_backend["ENTRA_CLIENT_SECRET_FILE"] == str(
            secret_dir / "entra_client_secret"
        )
        assert "ENTRA_CLIENT_CERTIFICATE_THUMBPRINT" not in docker_backend
        assert "ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE" not in docker_backend
        assert docker_backend["REDIS_URL_FILE"] == str(runtime_dir / "redis_url")
        assert docker_backend["DIRECTORY_PROVIDER"] == "graph"
        assert docker_backend["ENTRA_JIT_PROVISIONING_ENABLED"] == "false"
        assert docker_backend["AUTH_SSO_ALLOW_EMAIL_LINK"] == "false"
        assert docker_backend["AUTH_SSO_REQUIRE_CHALLENGE"] == "true"
        assert docker_backend["AD_DEPROVISION_CHECK_INTERVAL_MINUTES"] == "15"
        assert docker_backend["METRICS_ENABLED"] == "false"
        assert docker_backend["OTEL_SERVICE_NAME"] == "riskhub-api"
        assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in docker_backend
        assert "DATABASE_URL" not in docker_backend
        assert "SECRET_KEY" not in docker_backend
        assert "ENTRA_CLIENT_SECRET" not in docker_backend
        assert "ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY" not in docker_backend
        assert "REDIS_PASSWORD" not in docker_backend
        metadata_text = (docker_out / "metadata.env").read_text(encoding="utf-8")
        assert "REDIS_URL=" not in metadata_text
        assert "redis-secret" not in metadata_text
        assert (docker_out / "redis_url").read_text(
            encoding="utf-8"
        ) == "redis://:redis-secret@redis:6379/0\n"
        assert (linux_out / "redis_url").read_text(
            encoding="utf-8"
        ) == "redis://:redis-secret@127.0.0.1:6379/0\n"
        assert docker_meta["SERVER_NAME"] == "riskhub.example.com"
        assert docker_meta["FRONTEND_BIND_PORT"] == "18080"
        assert docker_meta["DOCKER_NETWORK_SUBNET"] == DEFAULT_DOCKER_NETWORK_SUBNET
        assert linux_meta["BACKEND_BIND_PORT"] == "8000"
        assert docker_meta["ENTRA_GRAPH_CREDENTIAL_MODE"] == "secret"


def test_renderer_plumbs_optional_bootstrap_external_ids_only_when_configured() -> None:
    with tempfile.TemporaryDirectory(
        prefix="riskhub-deploy-render-bootstrap-ids-"
    ) as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        out_dir = tmp / "out"
        _write_config(
            config_path,
            BOOTSTRAP_ADMIN_EXTERNAL_ID="11111111-2222-4333-8444-555555555555",
            BOOTSTRAP_CRO_EXTERNAL_ID="66666666-7777-4888-8999-aaaaaaaaaaaa",
        )
        _write_secrets(secret_dir)

        subprocess.run(
            [
                "python3",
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
                str(out_dir),
            ],
            cwd=REPO_ROOT,
            check=True,
        )

        backend_env = _parse_env(out_dir / "backend.env")
        assert backend_env["BOOTSTRAP_ADMIN_EXTERNAL_ID"] == (
            "11111111-2222-4333-8444-555555555555"
        )
        assert backend_env["BOOTSTRAP_CRO_EXTERNAL_ID"] == (
            "66666666-7777-4888-8999-aaaaaaaaaaaa"
        )

        default_config = tmp / "default.env"
        default_out = tmp / "default-out"
        _write_config(default_config)
        subprocess.run(
            [
                "python3",
                str(RENDERER),
                "write-runtime",
                "--config",
                str(default_config),
                "--target",
                "docker",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
                "--out-dir",
                str(default_out),
            ],
            cwd=REPO_ROOT,
            check=True,
        )
        default_backend_env = _parse_env(default_out / "backend.env")
        assert "BOOTSTRAP_ADMIN_EXTERNAL_ID" not in default_backend_env
        assert "BOOTSTRAP_CRO_EXTERNAL_ID" not in default_backend_env


def test_renderer_rejects_duplicate_bootstrap_external_ids_before_rendering() -> None:
    with tempfile.TemporaryDirectory(
        prefix="riskhub-deploy-render-duplicate-bootstrap-id-"
    ) as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        duplicate_external_id = "11111111-2222-4333-8444-555555555555"
        _write_config(
            config_path,
            BOOTSTRAP_ADMIN_EXTERNAL_ID=duplicate_external_id,
            BOOTSTRAP_CRO_EXTERNAL_ID=duplicate_external_id,
        )
        _write_secrets(secret_dir)

        result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "show-json",
                "--config",
                str(config_path),
                "--target",
                "docker",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
            ],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )

        assert result.returncode != 0
        assert (
            "BOOTSTRAP_ADMIN_EXTERNAL_ID and BOOTSTRAP_CRO_EXTERNAL_ID must be different"
            in result.stderr
        )


def test_renderer_rejects_wildcard_public_url_before_rendering_allowed_hosts() -> None:
    with tempfile.TemporaryDirectory(
        prefix="riskhub-deploy-render-wildcard-host-"
    ) as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        _write_config(config_path, PUBLIC_URL="https://*.example.com")
        _write_secrets(secret_dir)

        result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "show-json",
                "--config",
                str(config_path),
                "--target",
                "docker",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
            ],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )

        output = f"{result.stdout}\n{result.stderr}"
        assert result.returncode != 0
        assert "PUBLIC_URL host must not contain wildcard" in output


@pytest.mark.parametrize(
    "authority",
    [".example.com", "risk..example.com", "@example.com", "example.com:", "example.com:bad"],
)
def test_renderer_requires_a_single_explicit_host(tmp_path: Path, authority: str) -> None:
    config = tmp_path / "riskhub.env"
    _write_config(config, PUBLIC_URL=f"https://{authority}")
    render = _render_module()
    with pytest.raises(render.RenderError, match="PUBLIC_URL"):
        render.DeployConfig.from_env_file(config)


def test_renderer_keeps_ipv6_brackets_at_the_http_boundary(tmp_path: Path) -> None:
    config = tmp_path / "riskhub.env"
    _write_config(config, PUBLIC_URL="https://[2001:db8::1]:9443")
    render = _render_module()
    parsed = render.DeployConfig.from_env_file(config)
    assert parsed.hostname == "2001:db8::1"
    assert "SERVER_NAME=2001:db8::1\n" in parsed.frontend_env("docker")
    assert "server_name [2001:db8::1];" in render._render_linux_site(config, "/opt/riskhub")


def test_renderer_passes_through_observability_settings() -> None:
    with tempfile.TemporaryDirectory(
        prefix="riskhub-deploy-render-observability-"
    ) as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        out_dir = tmp / "rendered"
        _write_config(
            config_path,
            METRICS_ENABLED="true",
            OTEL_EXPORTER_OTLP_ENDPOINT="http://otel-collector:4318/v1/traces",
            OTEL_SERVICE_NAME="riskhub-prod",
        )
        _write_secrets(secret_dir)

        subprocess.run(
            [
                "python3",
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
                str(out_dir),
            ],
            cwd=REPO_ROOT,
            check=True,
        )

        backend_env = _parse_env(out_dir / "backend.env")
        assert backend_env["METRICS_ENABLED"] == "true"
        assert (
            backend_env["OTEL_EXPORTER_OTLP_ENDPOINT"]
            == "http://otel-collector:4318/v1/traces"
        )
        assert backend_env["OTEL_SERVICE_NAME"] == "riskhub-prod"


def test_renderer_prefers_certificate_mode_and_omits_secret_file_from_runtime_env() -> (
    None
):
    with tempfile.TemporaryDirectory(prefix="riskhub-deploy-render-cert-") as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        out_dir = tmp / "rendered"
        _write_config(
            config_path,
            ENTRA_CLIENT_CERTIFICATE_THUMBPRINT="ABCDEF1234567890ABCDEF1234567890ABCDEF12",
        )
        _write_secrets(
            secret_dir,
            entra_client_certificate_private_key=private_key_pem() + "\n",
        )

        subprocess.run(
            [
                "python3",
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
                str(out_dir),
            ],
            cwd=REPO_ROOT,
            check=True,
        )

        backend_env = _parse_env(out_dir / "backend.env")
        metadata = _source_shell_assignments(
            out_dir / "metadata.env", "ENTRA_GRAPH_CREDENTIAL_MODE"
        )

        assert (
            backend_env["ENTRA_CLIENT_CERTIFICATE_THUMBPRINT"]
            == "ABCDEF1234567890ABCDEF1234567890ABCDEF12"
        )
        assert backend_env["ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE"] == str(
            secret_dir / "entra_client_certificate_private_key"
        )
        assert "ENTRA_CLIENT_SECRET_FILE" not in backend_env
        assert metadata["ENTRA_GRAPH_CREDENTIAL_MODE"] == "certificate"


def test_renderer_passes_through_entra_business_role_attribute_name() -> None:
    with tempfile.TemporaryDirectory(
        prefix="riskhub-deploy-render-business-role-"
    ) as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        out_dir = tmp / "rendered"
        _write_config(
            config_path,
            ENTRA_BUSINESS_ROLE_ATTRIBUTE_NAME="riskhubBusinessRole",
        )
        _write_secrets(secret_dir)

        subprocess.run(
            [
                "python3",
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
                str(out_dir),
            ],
            cwd=REPO_ROOT,
            check=True,
        )

        backend_env = _parse_env(out_dir / "backend.env")
        assert (
            backend_env["ENTRA_BUSINESS_ROLE_ATTRIBUTE_NAME"] == "riskhubBusinessRole"
        )


def test_renderer_rejects_partial_certificate_configuration() -> None:
    with tempfile.TemporaryDirectory(
        prefix="riskhub-deploy-render-cert-invalid-"
    ) as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        _write_config(
            config_path,
            ENTRA_CLIENT_CERTIFICATE_THUMBPRINT="ABCDEF1234567890ABCDEF1234567890ABCDEF12",
        )
        _write_secrets(secret_dir)

        result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "show-json",
                "--config",
                str(config_path),
                "--target",
                "docker",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
            ],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )

        output = f"{result.stdout}\n{result.stderr}"
        assert result.returncode != 0
        assert (
            "ENTRA_CLIENT_CERTIFICATE_THUMBPRINT is set but no valid entra_client_certificate_private_key"
            in output
        )


def test_renderer_enforces_scheduler_singleton_runtime_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="riskhub-deploy-scheduler-") as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        runtime_out = tmp / "rendered"
        backend_unit = tmp / "riskhub-backend.service"
        scheduler_unit = tmp / "riskhub-scheduler.service"
        redis_unit = tmp / "riskhub-redis.service"
        _write_config(config_path, API_WORKERS="6")
        _write_secrets(secret_dir)

        subprocess.run(
            [
                "python3",
                str(RENDERER),
                "write-runtime",
                "--config",
                str(config_path),
                "--target",
                "linux",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
                "--out-dir",
                str(runtime_out),
            ],
            cwd=REPO_ROOT,
            check=True,
        )
        backend_result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "render-linux-backend-unit",
                "--config",
                str(config_path),
                "--current-link",
                "/opt/riskhub/current",
                "--runtime-dir",
                str(runtime_dir),
                "--redis-service",
                "riskhub-redis",
            ],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        scheduler_result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "render-linux-scheduler-unit",
                "--current-link",
                "/opt/riskhub/current",
                "--runtime-dir",
                str(runtime_dir),
                "--redis-service",
                "riskhub-redis",
            ],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        redis_result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "render-linux-redis-unit",
                "--secret-dir",
                str(secret_dir),
            ],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        backend_unit.write_text(backend_result.stdout, encoding="utf-8")
        scheduler_unit.write_text(scheduler_result.stdout, encoding="utf-8")
        redis_unit.write_text(redis_result.stdout, encoding="utf-8")

        metadata = _source_shell_assignments(
            runtime_out / "metadata.env",
            "SCHEDULER_ENABLED",
            "SCHEDULER_WORKERS",
            "SCHEDULER_BIND_PORT",
        )

        assert metadata["SCHEDULER_ENABLED"] == "true"
        assert metadata["SCHEDULER_WORKERS"] == "1"
        assert metadata["SCHEDULER_BIND_PORT"] == "8001"
        assert "Environment=ENABLE_SCHEDULER=false" in backend_unit.read_text(
            encoding="utf-8"
        )
        assert "--workers 6" in backend_unit.read_text(encoding="utf-8")
        assert "--port 8000" in backend_unit.read_text(encoding="utf-8")
        assert "Requires=riskhub-redis.service" in backend_unit.read_text(
            encoding="utf-8"
        )
        assert "Environment=ENABLE_SCHEDULER=true" in scheduler_unit.read_text(
            encoding="utf-8"
        )
        assert "--workers 1" in scheduler_unit.read_text(encoding="utf-8")
        assert "--port 8001" in scheduler_unit.read_text(encoding="utf-8")
        assert "ExecStart=redis-server /run/riskhub/redis.conf" in redis_unit.read_text(
            encoding="utf-8"
        )
        assert str(secret_dir / "redis_password") in redis_unit.read_text(
            encoding="utf-8"
        )


def test_renderer_rejects_invalid_api_workers() -> None:
    with tempfile.TemporaryDirectory(prefix="riskhub-deploy-invalid-workers-") as td:
        tmp = Path(td)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets"
        runtime_dir = tmp / "runtime"
        _write_config(config_path, API_WORKERS="0")
        _write_secrets(secret_dir)

        result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "show-json",
                "--config",
                str(config_path),
                "--target",
                "docker",
                "--secret-dir",
                str(secret_dir),
                "--runtime-dir",
                str(runtime_dir),
            ],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )

        output = f"{result.stdout}\n{result.stderr}"
        assert result.returncode != 0
        assert "API_WORKERS must be at least 1" in output


def test_renderer_metadata_env_round_trips_shell_safe_values_for_paths_with_spaces() -> (
    None
):
    with tempfile.TemporaryDirectory(prefix="riskhub-deploy-render-spaces-") as td:
        tmp = Path(td) / "workspace with spaces"
        tmp.mkdir(parents=True)
        config_path = tmp / "riskhub.env"
        secret_dir = tmp / "secrets with spaces"
        runtime_dir = tmp / "runtime with spaces"
        out_dir = tmp / "rendered with spaces"
        _write_config(config_path)
        _write_secrets(secret_dir)

        subprocess.run(
            [
                "python3",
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
                str(out_dir),
            ],
            cwd=REPO_ROOT,
            check=True,
        )

        metadata = _source_shell_assignments(
            out_dir / "metadata.env",
            "SECRET_DIR",
            "RUNTIME_DIR",
            "CORS_ORIGINS_JSON",
            "ALLOWED_HOSTS_JSON",
            "TRUSTED_PROXIES_JSON",
            "DOCKER_NETWORK_SUBNET",
            "REDIS_URL_FILE",
            "REDIS_PASSWORD_FILE",
        )

        assert metadata["SECRET_DIR"] == str(secret_dir)
        assert metadata["RUNTIME_DIR"] == str(runtime_dir)
        assert metadata["CORS_ORIGINS_JSON"] == '["https://riskhub.example.com"]'
        assert metadata["ALLOWED_HOSTS_JSON"] == '["riskhub.example.com"]'
        assert (
            metadata["TRUSTED_PROXIES_JSON"]
            == f'["127.0.0.1", "::1", "{DEFAULT_DOCKER_NETWORK_SUBNET}"]'
        )
        assert metadata["DOCKER_NETWORK_SUBNET"] == DEFAULT_DOCKER_NETWORK_SUBNET
        assert metadata["REDIS_URL_FILE"] == str(runtime_dir / "redis_url")
        assert metadata["REDIS_PASSWORD_FILE"] == str(secret_dir / "redis_password")
        metadata_text = (out_dir / "metadata.env").read_text(encoding="utf-8")
        assert "REDIS_URL=" not in metadata_text
        assert "redis-secret" not in metadata_text


# R2-REDIS-1: operators choose redis_password freely (secrets-edit), so the
# redis.conf writers must carry spaces, quotes, backslashes and '#' intact.
HOSTILE_REDIS_PASSWORDS = (
    "has space",
    'pa"ss',
    "it's",
    "back\\slash",
    '"quoted"',
    " lead",
    "trail ",
    "tab\tx",
    "#hash",
    "x\\x41y",
    "$HOME`id`",
    'mix \\" #\'',
)


def _redis_config_args(line: str) -> list[str] | None:
    """Split one redis.conf line like redis-server's sdssplitargs (src/sds.c).

    Returns None where redis-server reports "Unbalanced quotes".
    """
    args: list[str] = []
    i, n = 0, len(line)
    while True:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            return args
        current: list[str] = []
        in_double = in_single = False
        while True:
            c = line[i] if i < n else ""
            if in_double:
                if c == "":
                    return None
                if c == "\\" and line[i + 1 : i + 2] == "x" and re.fullmatch(r"[0-9a-fA-F]{2}", line[i + 2 : i + 4]):
                    current.append(chr(int(line[i + 2 : i + 4], 16)))
                    i += 3
                elif c == "\\" and i + 1 < n:
                    i += 1
                    current.append({"n": "\n", "r": "\r", "t": "\t", "b": "\b", "a": "\a"}.get(line[i], line[i]))
                elif c == '"':
                    if i + 1 < n and not line[i + 1].isspace():
                        return None
                    in_double = False
                    i += 1
                    break
                else:
                    current.append(c)
            elif in_single:
                if c == "":
                    return None
                if c == "\\" and line[i + 1 : i + 2] == "'":
                    i += 1
                    current.append("'")
                elif c == "'":
                    if i + 1 < n and not line[i + 1].isspace():
                        return None
                    in_single = False
                    i += 1
                    break
                else:
                    current.append(c)
            elif c in ("", " ", "\n", "\r", "\t"):
                break
            elif c == '"':
                in_double = True
            elif c == "'":
                in_single = True
            else:
                current.append(c)
            i += 1
        args.append("".join(current))


def _requirepass(config_text: str) -> str:
    lines = [line for line in config_text.splitlines() if line.startswith("requirepass")]
    assert len(lines) == 1, config_text
    args = _redis_config_args(lines[0])
    assert args is not None and len(args) == 2, "redis-server would refuse the requirepass line"
    return args[1]


def test_redis_config_splitter_matches_recorded_redis_server_behaviour() -> None:
    # Recorded against redis-server 7.4.12 (mirror.gcr.io/library/redis:7-alpine):
    # unquoted values split on whitespace, stray quotes are fatal, quotes are stripped.
    assert _redis_config_args("requirepass has space") == ["requirepass", "has", "space"]
    assert _redis_config_args('requirepass pa"ss') is None
    assert _redis_config_args("requirepass it's") is None
    assert _redis_config_args('requirepass "quoted"') == ["requirepass", "quoted"]
    assert _redis_config_args("requirepass trail ") == ["requirepass", "trail"]
    assert _redis_config_args("requirepass back\\slash") == ["requirepass", "back\\slash"]
    assert _redis_config_args('requirepass "a\\"b\\\\c"') == ["requirepass", 'a"b\\c']


def _docker_redis_config(tmp: Path, password_bytes: bytes) -> subprocess.CompletedProcess[str]:
    """Run docker/redis/entrypoint.sh with a recording redis-server stub."""
    entrypoint = (REPO_ROOT / "docker" / "redis" / "entrypoint.sh").read_text(encoding="utf-8")
    runtime_dir = tmp / "run"
    assert entrypoint.count('runtime_dir="/run/riskhub"') == 1
    script = tmp / "entrypoint.sh"
    retargeted = entrypoint.replace('runtime_dir="/run/riskhub"', f'runtime_dir="{runtime_dir}"')
    script.write_text(retargeted, encoding="utf-8")
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "redis-server"
    stub.write_text(f'#!/bin/sh\ncp "$1" "{tmp / "captured.conf"}"\n', encoding="utf-8")
    stub.chmod(0o755)
    password_file = tmp / "redis_password"
    password_file.write_bytes(password_bytes)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "RISKHUB_REDIS_PASSWORD_FILE": str(password_file),
    }
    return subprocess.run(["sh", str(script), "redis-server"], env=env, capture_output=True, text=True)


def _rendered_url_password(tmp: Path, password: str, target: str) -> str | None:
    config_path = tmp / "riskhub.env"
    secret_dir = tmp / "secrets"
    out_dir = tmp / f"out-{target}"
    _write_config(config_path)
    _write_secrets(secret_dir, redis_password=password + "\n")
    subprocess.run(
        [
            "python3",
            str(RENDERER),
            "write-runtime",
            "--config",
            str(config_path),
            "--target",
            target,
            "--secret-dir",
            str(secret_dir),
            "--runtime-dir",
            str(tmp / "runtime"),
            "--out-dir",
            str(out_dir),
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    url = (out_dir / "redis_url").read_text(encoding="utf-8").strip()
    return parse_url(url).get("password")


@pytest.mark.parametrize("password", HOSTILE_REDIS_PASSWORDS)
def test_docker_redis_entrypoint_configures_the_password_the_rendered_url_sends(password: str) -> None:
    with tempfile.TemporaryDirectory(prefix="riskhub-redis-entrypoint-") as td:
        tmp = Path(td)
        result = _docker_redis_config(tmp, (password + "\n").encode("utf-8"))
        assert result.returncode == 0, result.stderr
        configured = _requirepass((tmp / "captured.conf").read_text(encoding="utf-8"))
        assert configured == password
        assert _rendered_url_password(tmp, password, "docker") == password


def test_docker_redis_entrypoint_refuses_an_empty_password_file() -> None:
    # A quoted empty value would be requirepass "" (no authentication); refuse instead.
    with tempfile.TemporaryDirectory(prefix="riskhub-redis-entrypoint-empty-") as td:
        tmp = Path(td)
        result = _docker_redis_config(tmp, b"\n")
        assert result.returncode != 0
        assert not (tmp / "captured.conf").exists()


@pytest.mark.parametrize(
    ("password", "reply", "exit_code", "healthy"),
    [
        (b'check "quoted" password\r\n', "PONG", 0, True),
        (b'check "quoted" password\n', "AUTH failed\nPONG", 0, False),
        (b'check "quoted" password\n', "PONG", 1, False),
        (b'check "quoted" password\n', "NOAUTH", 0, False),
        (b"\n", "PONG", 0, False),
        (None, "PONG", 0, False),
    ],
)
def test_redis_image_health_requires_an_authenticated_clean_pong(
    tmp_path: Path, password: bytes | None, reply: str, exit_code: int, healthy: bool
) -> None:
    redis_dir = REPO_ROOT / "docker" / "redis"
    dockerfile = (redis_dir / "Dockerfile").read_text()
    assert re.search(
        r'^HEALTHCHECK .*CMD \["/usr/local/bin/riskhub-redis-entrypoint.sh", "--healthcheck"\]$',
        dockerfile,
        re.MULTILINE,
    )
    password_file = tmp_path / "custom password"
    if password is not None:
        password_file.write_bytes(password)
    stub = tmp_path / "redis-cli"
    stub.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        'test "$#" = 2 && test "$1" = --raw && test "$2" = PING || exit 2\n'
        """test "$REDISCLI_AUTH" = 'check "quoted" password' || exit 3\n"""
        'printf "%s\\n" "$STUB_REPLY"\n'
        'exit "$STUB_EXIT"\n'
    )
    stub.chmod(0o755)
    result = subprocess.run(
        ["sh", str(redis_dir / "entrypoint.sh"), "--healthcheck"],
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "RISKHUB_REDIS_PASSWORD_FILE": str(password_file),
            "STUB_REPLY": reply,
            "STUB_EXIT": str(exit_code),
        },
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) is healthy
    assert 'check "quoted" password' not in result.stdout + result.stderr


def _unit_dump_command_line(dump: str, directive: str) -> str:
    """The single Command Line a systemd unit dump lists under ``directive``.

    systemd 256+ draws the dump's arrow with glyph(GLYPH_ARROW_RIGHT), "→" in a UTF-8
    or unset locale and "->" otherwise; systemd 255 always prints "->" (R3-CI-2).
    """
    headers = list(re.finditer(rf"^(\t+)(?:->|→) {directive}:\n", dump, re.MULTILINE))
    assert len(headers) == 1, f"{len(headers)} {directive} sections in the unit dump:\n{dump[-2000:]}"
    indent = headers[0].group(1)
    commands = re.match(rf"((?:{indent}\t.*\n)*)", dump[headers[0].end() :])
    assert commands is not None
    lines = re.findall(rf"^{indent}\tCommand Line: (.*)$", commands.group(1), re.MULTILINE)
    assert len(lines) == 1, f"{len(lines)} {directive} commands in the unit dump:\n{commands.group(1)}"
    return lines[0]


def _systemd_command_line(unit: Path, directive: str) -> list[str]:
    """argv systemd parses for a unit directive (read from systemd-analyze's unit dump)."""
    # verify dumps the unit to stdout only at debug level; the debug and job lines a
    # real-systemd host adds go to stderr. SYSTEMD_UTF8=0 keeps the dump's arrows ASCII.
    result = subprocess.run(
        ["systemd-analyze", "verify", "--man=no", str(unit)],
        env={**os.environ, "SYSTEMD_LOG_LEVEL": "debug", "SYSTEMD_UTF8": "0"},
        capture_output=True,
        encoding="utf-8",
    )
    assert result.stdout, f"no unit dump (exit {result.returncode}):\n{result.stderr[-2000:]}"
    command_line = _unit_dump_command_line(result.stdout, directive)
    words: list[str] = []
    for word in re.finditer(r'"((?:[^"\\]|\\.)*)"|(\S+)', command_line):
        raw = word.group(1) if word.group(1) is not None else word.group(2)
        # Undo systemd's display quoting: C escapes plus backslash before " \ ` $.
        words.append(
            re.sub(
                r"\\(x[0-9a-fA-F]{2}|.)",
                lambda m: chr(int(m.group(1)[1:], 16))
                if m.group(1).startswith("x") and len(m.group(1)) == 3
                else {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1), m.group(1)),
                raw,
            )
        )
    return words


def _linux_redis_unit_script(tmp: Path, password_text: str) -> tuple[str, Path]:
    """The rendered unit's ExecStartPre shell script, retargeted at a temporary redis.conf."""
    secret_dir = tmp / "unit-secrets"
    secret_dir.mkdir()
    (secret_dir / "redis_password").write_text(password_text, encoding="utf-8")
    unit = tmp / "riskhub-redis.service"
    unit.write_text(
        subprocess.run(
            ["python3", str(RENDERER), "render-linux-redis-unit", "--secret-dir", str(secret_dir)],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout,
        encoding="utf-8",
    )
    argv = _systemd_command_line(unit, "ExecStartPre")
    assert argv[:2] == ["/bin/sh", "-c"] and len(argv) == 3
    script = argv[2]
    # systemd expands $NAME, ${NAME} and $$ when it executes the line; "$(" is left as is.
    assert re.findall(r"\$.", script) == ["$("] * script.count("$")
    conf_path = tmp / "redis.conf"
    assert script.count("/run/riskhub/redis.conf") == 1
    return script.replace("/run/riskhub/redis.conf", str(conf_path)), conf_path


needs_systemd_analyze = pytest.mark.skipif(
    shutil.which("systemd-analyze") is None, reason="systemd-analyze parses the unit as systemd does"
)


@needs_systemd_analyze
@pytest.mark.parametrize("password", HOSTILE_REDIS_PASSWORDS)
def test_linux_redis_unit_configures_the_password_the_rendered_url_sends(password: str) -> None:
    with tempfile.TemporaryDirectory(prefix="riskhub-redis-unit-") as td:
        tmp = Path(td)
        script, conf_path = _linux_redis_unit_script(tmp, password + "\n")
        subprocess.run(["sh", "-c", script], check=True)
        assert _requirepass(conf_path.read_text(encoding="utf-8")) == password
        assert _rendered_url_password(tmp, password, "linux") == password


@needs_systemd_analyze
def test_linux_redis_unit_refuses_an_empty_password_file() -> None:
    with tempfile.TemporaryDirectory(prefix="riskhub-redis-unit-empty-") as td:
        script, conf_path = _linux_redis_unit_script(Path(td), "\n")
        assert subprocess.run(["sh", "-c", script]).returncode != 0
        assert not conf_path.exists()


# The unit dump systemd-analyze verify prints at debug level, as systemd 255 renders it.
# systemd 256+ draws the arrows with glyph(GLYPH_ARROW_RIGHT): "→" unless $SYSTEMD_UTF8 is
# false or an explicitly set locale is not UTF-8 (R3-CI-2; the ubuntu-26.04 runner has 259).
_UNIT_DUMP_COMMAND_LINE = (
    r"""/bin/sh -c "umask 0077 && test -n \"\$(tr -d '\\r\\n' < /s/redis_password)\" && cat > /run/x <<EOF"""
    r'''\nrequirepass \"\$(tr -d '\\r\\n' < /s/redis_password | sed 's/[\\\\\"]/\\\\&/g')\"\nEOF"'''
)
_UNIT_DUMP_ARGV = [
    "/bin/sh",
    "-c",
    "umask 0077 && test -n \"$(tr -d '\\r\\n' < /s/redis_password)\" && cat > /run/x <<EOF\n"
    "requirepass \"$(tr -d '\\r\\n' < /s/redis_password | sed 's/[\\\\\"]/\\\\&/g')\"\nEOF",
]
_UNIT_DUMP_255 = (
    "\t-> Unit riskhub-redis.service:\n"
    "\t\tDescription: RiskHub Local Redis\n"
    "\t\tUser: riskhub\n"
    "\t\t-> ExecStartPre:\n"
    f"\t\t\tCommand Line: {_UNIT_DUMP_COMMAND_LINE}\n"
    "\t\t-> ExecStart:\n"
    "\t\t\tCommand Line: redis-server /run/riskhub/redis.conf\n"
    "\t\tMemoryAccounting: yes\n"
)
# Debug and job lines a real-systemd host interleaves on stderr (hosted run 49353437153).
_SYSTEMD_HOST_STDERR = (
    "Starting manager...\n"
    "cryptsetup.target: Installed new job cryptsetup.target/start as 68\n"
    "first-boot-complete.target: Installed new job first-boot-complete.target/start as 31\n"
    "systemd-journald.service: Installed new job systemd-journald.service/start as 90\n"
    "riskhub-redis.service: Enqueued job riskhub-redis.service/start as 1\n"
    "riskhub-redis.service: Command redis-server is not executable: No such file or directory\n"
)


def _fake_systemd_analyze(bin_dir: Path, version: int) -> None:
    """A systemd-analyze that prints the verify output of ``version`` on a real-systemd host."""
    bin_dir.mkdir()
    fake = bin_dir / "systemd-analyze"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "assert sys.argv[1] == 'verify', sys.argv\n"
        f"dump = {_UNIT_DUMP_255!r}\n"
        "utf8 = os.environ.get('SYSTEMD_UTF8', '').lower() not in ('0', 'no', 'n', 'false', 'f', 'off')\n"
        f"if {version} >= 256 and utf8:\n"
        "    dump = dump.replace('-> ', '\\u2192 ')\n"
        f"sys.stderr.write({_SYSTEMD_HOST_STDERR!r})\n"
        "if os.environ.get('SYSTEMD_LOG_LEVEL') == 'debug':\n"
        "    sys.stdout.buffer.write(dump.encode('utf-8'))\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)


@pytest.mark.parametrize("version", [255, 259])
def test_systemd_command_line_reads_the_unit_dump_of_a_real_systemd_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    # R3-CI-2: the hosted runner's systemd 259 printed "→ ExecStartPre:", which the
    # "-> ExecStartPre:" pattern never matched; the job lines on stderr were only the tail.
    _fake_systemd_analyze(tmp_path / "bin", version)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.delenv("SYSTEMD_UTF8", raising=False)
    unit = tmp_path / "riskhub-redis.service"
    unit.write_text("[Service]\n", encoding="utf-8")
    assert _systemd_command_line(unit, "ExecStartPre") == _UNIT_DUMP_ARGV
    assert _systemd_command_line(unit, "ExecStart") == ["redis-server", "/run/riskhub/redis.conf"]


@pytest.mark.parametrize("arrow", ["->", "→"])
def test_unit_dump_command_line_accepts_either_arrow_glyph(arrow: str) -> None:
    dump = _UNIT_DUMP_255.replace("-> ", f"{arrow} ")
    assert _unit_dump_command_line(dump, "ExecStartPre") == _UNIT_DUMP_COMMAND_LINE
    assert _unit_dump_command_line(dump, "ExecStart") == "redis-server /run/riskhub/redis.conf"


def test_unit_dump_command_line_refuses_a_dump_without_exactly_one_command() -> None:
    with pytest.raises(AssertionError):
        _unit_dump_command_line(_UNIT_DUMP_255, "ExecStartPost")
    two_commands = _UNIT_DUMP_255.replace("\t\t-> ExecStart:\n", "\t\t\tCommand Line: /bin/true\n\t\t-> ExecStart:\n")
    with pytest.raises(AssertionError):
        _unit_dump_command_line(two_commands, "ExecStartPre")


@pytest.mark.parametrize("password_text", ["first\nsecond\n", "first\rsecond\n", "pw\n\n"])
def test_renderer_refuses_a_redis_password_the_config_writers_cannot_carry(password_text: str) -> None:
    # The redis.conf writers delete every CR/LF; the URL would keep them percent-encoded.
    with tempfile.TemporaryDirectory(prefix="riskhub-redis-multiline-") as td:
        tmp = Path(td)
        _write_config(tmp / "riskhub.env")
        _write_secrets(tmp / "secrets", redis_password=password_text)
        result = subprocess.run(
            [
                "python3",
                str(RENDERER),
                "write-runtime",
                "--config",
                str(tmp / "riskhub.env"),
                "--target",
                "docker",
                "--secret-dir",
                str(tmp / "secrets"),
                "--runtime-dir",
                str(tmp / "runtime"),
                "--out-dir",
                str(tmp / "out"),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0
        assert "redis_password must be a single line" in result.stderr
        assert "first" not in result.stderr + result.stdout
        assert not (tmp / "out" / "redis_url").exists()


def _render_module():
    """render.py loaded in-process, so a test can drive ``main`` and patch its collaborators."""
    name = "riskhub_deploy_render_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, RENDERER)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # dataclasses resolve their module while it executes
        spec.loader.exec_module(module)
    return sys.modules[name]


def _render_in_process(render, argv: list[str], capsys) -> tuple[int, str, str]:
    try:
        rc = render.main(argv)
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


# R3-3: validate() judges the URL redis_url() actually renders with the startup rule,
# so a future redis_url() (a configurable host, a dropped quote()) cannot render a
# REDIS_URL that startup refuses. Pinned here because today's quote() keeps it valid.
def test_validate_refuses_a_rendered_redis_url_that_startup_would_refuse(tmp_path, monkeypatch, capsys) -> None:
    render = _render_module()
    _write_config(tmp_path / "riskhub.env")
    _write_secrets(tmp_path / "secrets")
    argv = ["validate-profile", "--config", str(tmp_path / "riskhub.env"), "--secret-dir", str(tmp_path / "secrets")]
    assert _render_in_process(render, argv, capsys)[0] == 0

    monkeypatch.setattr(render.DeployConfig, "redis_url", lambda self, target, secrets: "redis://:a#b@redis:6379/0")
    rc, out, err = _render_in_process(render, argv, capsys)
    assert rc == 1
    assert "redis_password does not render a valid REDIS_URL" in err
    assert "a#b" not in out + err


# R3-4: paths and unit names substituted into the Linux systemd units and nginx site.
# systemd expands '%' specifiers and splits on whitespace, and the redis unit's
# ExecStartPre shell reads __REDIS_PASSWORD_FILE__ unquoted, so such a value is refused.
_TEMPLATE_UNSAFE_CHARACTERS = (
    "%", " ", "\t", "\n", "\r", "'", '"', "$", "\\", "`", "\x00", "\x01", "\x1b", "\x7f", "\x85",
    ";", "|", "&", "<", ">", "(", "*", "?", "[", "#", "~", " ", " ",
)


def _template_render_argv(tmp: Path, option: str, value: str) -> list[str]:
    config = str(tmp / "riskhub.env")
    defaults = {"--current-link": "/opt/riskhub/current", "--runtime-dir": "/etc/riskhub/runtime",
                "--redis-service": "riskhub-redis", "--log-dir": "/var/log/riskhub",
                "--release-root": "/opt/riskhub/current", "--secret-dir": "/etc/riskhub/secrets"}
    values = {**defaults, option: value}
    commands = {
        "--secret-dir": ["render-linux-redis-unit", "--secret-dir", values["--secret-dir"]],
        "--release-root": ["render-linux-site", "--config", config, "--release-root", values["--release-root"]],
    }
    unit_options = [opt for key in ("--current-link", "--runtime-dir", "--redis-service", "--log-dir")
                    for opt in (key, values[key])]
    return commands.get(option) or ["render-linux-backend-unit", "--config", config, *unit_options]


_TEMPLATE_OPTIONS = (
    "--secret-dir", "--current-link", "--runtime-dir", "--redis-service", "--log-dir", "--release-root",
)


@pytest.mark.parametrize("character", _TEMPLATE_UNSAFE_CHARACTERS, ids=lambda c: f"U+{ord(c):04X}")
@pytest.mark.parametrize("option", _TEMPLATE_OPTIONS)
def test_linux_templates_refuse_a_path_systemd_or_the_unit_shell_would_reinterpret(
    tmp_path, capsys, option: str, character: str
) -> None:
    render = _render_module()
    _write_config(tmp_path / "riskhub.env")
    value = f"/srv/riskhub/sec{character}dir" if option != "--redis-service" else f"riskhub{character}redis"
    rc, out, err = _render_in_process(render, _template_render_argv(tmp_path, option, value), capsys)
    assert rc == 1
    assert f"ERROR: {option} " in err
    assert value not in err and out == ""


@pytest.mark.parametrize("command", ["render-linux-scheduler-unit", "render-linux-nginx-full"])
def test_linux_scheduler_unit_and_full_nginx_refuse_an_unsafe_path_too(tmp_path, capsys, command: str) -> None:
    render = _render_module()
    _write_config(tmp_path / "riskhub.env")
    argv = (
        [command, "--current-link", "/opt/risk%nhub"]
        if command == "render-linux-scheduler-unit"
        else [command, "--config", str(tmp_path / "riskhub.env"), "--release-root", "/opt/risk hub"]
    )
    rc, _, err = _render_in_process(render, argv, capsys)
    assert rc == 1 and "ERROR: --" in err


@pytest.mark.parametrize("option", _TEMPLATE_OPTIONS)
def test_linux_templates_accept_an_ordinary_path(tmp_path, capsys, option: str) -> None:
    render = _render_module()
    _write_config(tmp_path / "riskhub.env")
    value = "/srv/riskhub-2.1/sec_dir+v1@site:a" if option != "--redis-service" else "riskhub-redis@blue"
    rc, out, err = _render_in_process(render, _template_render_argv(tmp_path, option, value), capsys)
    assert rc == 0, err
    assert value in out


def test_linux_templates_include_hardening_log_dir_redis_maxmemory_and_nginx_keepalive(tmp_path: Path) -> None:
    render = _render_module()
    config = tmp_path / "riskhub.env"
    secret_dir = tmp_path / "secrets"
    _write_config(config, API_WORKERS="6")
    _write_secrets(secret_dir)

    backend_unit = render._render_backend_unit(config, "/opt/riskhub/current", tmp_path / "runtime", "riskhub-redis")
    scheduler_unit = render._render_scheduler_unit("/opt/riskhub/current", tmp_path / "runtime", "riskhub-redis")
    custom_backend_unit = render._render_backend_unit(
        config, "/opt/riskhub/current", tmp_path / "runtime", "riskhub-redis", "/srv/logs/riskhub"
    )
    custom_scheduler_unit = render._render_scheduler_unit(
        "/opt/riskhub/current", tmp_path / "runtime", "riskhub-redis", "/srv/logs/riskhub"
    )
    redis_unit = render._render_redis_unit(secret_dir)
    nginx_site = render._render_linux_site(config, "/opt/riskhub/current")
    frontend_nginx = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")

    for unit_text in (backend_unit, scheduler_unit, redis_unit):
        assert "NoNewPrivileges=yes" in unit_text
        assert "PrivateTmp=yes" in unit_text
        assert "TimeoutStopSec=35" in unit_text

    for unit_text in (backend_unit, scheduler_unit):
        assert "Environment=RISKHUB_LOG_DIR=/var/log/riskhub" in unit_text
        assert "LogsDirectory=riskhub" in unit_text

    for unit_text in (custom_backend_unit, custom_scheduler_unit):
        assert "Environment=RISKHUB_LOG_DIR=/srv/logs/riskhub" in unit_text

    assert "Environment=WEB_CONCURRENCY=6" in backend_unit
    assert "Environment=API_WORKERS=1" in scheduler_unit
    assert "Environment=WEB_CONCURRENCY=1" in scheduler_unit
    assert "--maxmemory ${REDIS_MAXMEMORY}" in redis_unit
    assert "--maxmemory-policy ${REDIS_MAXMEMORY_POLICY}" in redis_unit
    assert "Environment=REDIS_MAXMEMORY=256mb" in redis_unit
    assert "Environment=REDIS_MAXMEMORY_POLICY=volatile-ttl" in redis_unit

    for nginx_text in (nginx_site, frontend_nginx):
        assert "upstream riskhub_backend" in nginx_text
        assert "keepalive 32;" in nginx_text
        assert "keepalive_timeout 4s;" in nginx_text
        assert "location ^~ /api/ {" in nginx_text
        assert "proxy_pass http://riskhub_backend;" in nginx_text
        assert 'proxy_set_header Connection "";' in nginx_text
        assert "gzip on;" in nginx_text
    assert "expires 1y;" in nginx_site
    assert "public, immutable, max-age=31536000" in frontend_nginx


@pytest.mark.parametrize(
    ("target_line", "mutated_line", "expected_error"),
    [
        ("DEBUG=false", "DEBUG=false ", "Expected DEBUG=false"),
        ("DEBUG=false", "DEBUG= false", "Expected DEBUG=false"),
        (
            "ACCESS_TOKEN_EXPIRE_MINUTES=30",
            "ACCESS_TOKEN_EXPIRE_MINUTES=30 ",
            "Expected ACCESS_TOKEN_EXPIRE_MINUTES=30",
        ),
    ],
)
def test_preflight_env_rejects_unstripped_value_spaces_while_accepting_crlf(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    target_line: str,
    mutated_line: str,
    expected_error: str,
) -> None:
    render = _render_module()
    config = tmp_path / "riskhub.env"
    secret_dir = tmp_path / "secrets"
    runtime_dir = tmp_path / "runtime"
    out_dir = tmp_path / "out"
    _write_config(config)
    _write_secrets(secret_dir)

    rc, _, err = _render_in_process(
        render,
        [
            "write-runtime",
            "--config",
            str(config),
            "--target",
            "docker",
            "--secret-dir",
            str(secret_dir),
            "--runtime-dir",
            str(runtime_dir),
            "--out-dir",
            str(out_dir),
        ],
        capsys,
    )
    assert rc == 0, err

    backend_env = out_dir / "backend.env"
    base_text = backend_env.read_text(encoding="utf-8")
    assert f"{target_line}\n" in base_text

    # CRLF line endings are accepted (only trailing \r is stripped, matching docker --env-file).
    backend_env.write_bytes(base_text.replace("\n", "\r\n").encode("utf-8"))
    rc, _, err = _render_in_process(
        render,
        ["preflight-env", "--config", str(backend_env), "--secret-dir", str(secret_dir)],
        capsys,
    )
    assert rc == 0, err

    # Leading/trailing spaces on values must fail fast in preflight instead of at container start.
    backend_env.write_text(
        base_text.replace(f"{target_line}\n", f"{mutated_line}\n", 1),
        encoding="utf-8",
    )
    rc, _, err = _render_in_process(
        render,
        ["preflight-env", "--config", str(backend_env), "--secret-dir", str(secret_dir)],
        capsys,
    )
    assert rc == 1
    assert expected_error in err
