from __future__ import annotations

import shlex
from dataclasses import dataclass

from prod_readiness_audit.commands import ProdReadinessCommand
from prod_readiness_audit.run_state import ProdReadinessRunState

TRIVY_IMAGE = "aquasec/trivy:0.57.1@sha256:5c59e08f980b5d4d503329773480fcea2c9bdad7e381d846fbf9f2ecb8050f6b"
SYFT_IMAGE = "anchore/syft:v1.57.2@sha256:e97e20b6e6d1699c60296b66ab337941724f9bd06ac279d893eda89601fc4b2a"
GRYPE_IMAGE = "anchore/grype:v0.122.1@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c"
GITLEAKS_IMAGE = "zricethezav/gitleaks:v8.24.3@sha256:e1b35e12a8c6fa8901f060459cfb6b2fc4c484d3afbe3b029733a3bbfab07055"
POSTGRES_AUDIT_IMAGE = "postgres:16@sha256:ca0bd484cb98bf4b24eb1010e73fb3fcbd6714d240fbc1a10eea5b7dbecb641d"
REGISTRY_AUDIT_IMAGE = "registry:2@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"


@dataclass(frozen=True)
class ProdReadinessPhase:
    name: str
    commands: tuple[ProdReadinessCommand, ...]


def _trivy_image_command(image: str, audit_python: str, report_path: str) -> str:
    # Stream results to the host so the raw image environment never reaches the
    # artifact directory. A scanner failure must propagate through the pipeline.
    return (
        "set -o pipefail; docker run --rm -v /var/run/docker.sock:/var/run/docker.sock "
        f"{TRIVY_IMAGE} image --severity HIGH,CRITICAL --scanners vuln,secret "
        f"--image-config-scanners secret --exit-code 1 --format json {image} | "
        f"{audit_python} scripts/security/prod_readiness_audit/trivy_report.py > {report_path}"
    )


def _graceful_container_cleanup(container: str) -> str:
    return (
        f"docker stop --time 30 {container} >/dev/null 2>&1 || true; "
        f"docker rm {container}"
    )


def _postgres_fixture_command(state: ProdReadinessRunState) -> str:
    # CI can bind only the disposable Docker bridge while preserving the
    # host.docker.internal external-database seam used by installer containers.
    # Existing local Docker Desktop invocations retain their default mapping.
    validate_override = (
        "import ipaddress,os,sys;"
        "ip=ipaddress.ip_address(os.environ['RISKHUB_AUDIT_POSTGRES_BIND_HOST']);"
        "valid=ip.version == 4 and ip.is_private and not "
        "(ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_link_local);"
        "sys.exit(0 if valid else 'audit PostgreSQL binding must be a private Docker bridge IPv4 address')"
    )
    return (
        "set -euo pipefail; "
        "if [[ -v RISKHUB_AUDIT_POSTGRES_BIND_HOST ]]; then "
        f'"$RISKHUB_AUDIT_PYTHON" -c {shlex.quote(validate_override)}; fi; '
        'bind_host="${RISKHUB_AUDIT_POSTGRES_BIND_HOST:-0.0.0.0}"; '
        f"docker run -d --name {shlex.quote(state.postgres_container)} "
        "-e POSTGRES_USER=riskhub -e POSTGRES_PASSWORD=riskhub_audit "
        f'-e POSTGRES_DB=riskhub -p "${{bind_host}}:{state.postgres_port}:5432" {POSTGRES_AUDIT_IMAGE}'
    )


def _repo_digest_resolution_command(images: tuple[tuple[str, str], ...]) -> str:
    resolver = (
        "set -euo pipefail; "
        "resolve_repo_digest() { "
        'tag="$1"; output="$2"; repo="${tag%:*}"; '
        'docker pull "$tag" >/dev/null; '
        "digest=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' \"$tag\" "
        "| awk -v prefix=\"${repo}@sha256:\" 'index($0, prefix) == 1 && length($0) == length(prefix) + 64 {print}' "
        "| sort -u); "
        "test \"$(printf '%s\\n' \"$digest\" | sed '/^$/d' | wc -l | tr -d ' ')\" = 1; "
        'printf \'%s\\n\' "$digest" > "$output"; '
        "}; "
    )
    calls = " ".join(
        f"resolve_repo_digest {shlex.quote(image)} {shlex.quote(output)};"
        for image, output in images
    )
    return resolver + calls


def _backend_http_code_command(path: str) -> str:
    probe = (
        "import sys,urllib.request;"
        "no_raise=type('NoRaise',(urllib.request.HTTPErrorProcessor,),"
        "{'http_response':lambda self,request,response:response,"
        "'https_response':lambda self,request,response:response})();"
        "opener=urllib.request.build_opener(no_raise);"
        "request=urllib.request.Request(f'http://localhost:8000{sys.argv[1]}',"
        "headers={'Host':sys.argv[2]});"
        "print(opener.open(request,timeout=10).status)"
    )
    return (
        "docker exec riskhub-backend python -c "
        f"{shlex.quote(probe)} {shlex.quote(path)} riskhub.example.com"
    )


def _security_contract_probe_command(state: ProdReadinessRunState) -> str:
    audit_python = shlex.quote(str(state.audit_python))
    database_path = state.tmp_dir / "security-probe.sqlite3"
    database_url = f"sqlite+aiosqlite:///{database_path}"
    schema_setup = (
        "from alembic.config import Config;"
        "from alembic.script import ScriptDirectory;"
        "from sqlalchemy import create_engine,text;import sys;"
        "from app.db.base import Base;"
        "import app.models;"
        "engine=create_engine(sys.argv[1]);"
        "Base.metadata.create_all(engine);"
        "head=ScriptDirectory.from_config(Config('alembic.ini')).get_current_head();"
        "conn=engine.connect();tx=conn.begin();"
        "conn.execute(text('CREATE TABLE IF NOT EXISTS alembic_version "
        "(version_num VARCHAR(32) NOT NULL)'));"
        "conn.execute(text('DELETE FROM alembic_version'));"
        "conn.execute(text('INSERT INTO alembic_version (version_num) VALUES (:head)'),"
        "{'head':head});tx.commit();conn.close();engine.dispose()"
    )
    base_url = f"http://127.0.0.1:{state.security_probe_port}"
    runtime_log = shlex.quote(str(state.log_dir / "p2_security_probe_runtime.log"))
    runtime_env = (
        "DEBUG=true MOCK_AUTH_ENABLED=true AUTH_MODE=hybrid_dev "
        "DIRECTORY_PROVIDER=ad_emulator "
        "ENTRA_JIT_PROVISIONING_ENABLED=true AUTH_SSO_ALLOW_EMAIL_LINK=true "
        'SECRET_KEY="$probe_key" '
        f"DATABASE_URL={shlex.quote(database_url)} "
        f"TEST_DATABASE_URL={shlex.quote(database_url)}"
    )
    return (
        "set -euo pipefail; runtime_pid=''; watchdog_pid=''; parent_pid=$$; "
        "cleanup() { "
        "if [[ -n \"$watchdog_pid\" ]] && kill -0 \"$watchdog_pid\" 2>/dev/null; then "
        "kill \"$watchdog_pid\"; wait \"$watchdog_pid\" 2>/dev/null || :; fi; "
        "if [[ -n \"$runtime_pid\" ]] && kill -0 \"$runtime_pid\" 2>/dev/null; then "
        "kill \"$runtime_pid\"; wait \"$runtime_pid\" 2>/dev/null || :; fi; "
        "}; trap cleanup EXIT INT TERM; "
        f"cd backend; probe_key=$({audit_python} -c 'import secrets; print(secrets.token_hex(32))'); "
        f"env {runtime_env} {audit_python} -c {shlex.quote(schema_setup)} "
        f"{shlex.quote('sqlite:///' + str(database_path))}; "
        f"env {runtime_env} {audit_python} -m app.db.seed; "
        f"env {runtime_env} {audit_python} -m uvicorn app.main:app "
        f"--host 127.0.0.1 --port {state.security_probe_port} > {runtime_log} 2>&1 & "
        "runtime_pid=$!; "
        "( while kill -0 \"$parent_pid\" 2>/dev/null; do sleep 1; done; "
        "if kill -0 \"$runtime_pid\" 2>/dev/null; then kill \"$runtime_pid\"; fi ) & "
        "watchdog_pid=$!; cd ..; ready=false; "
        "for attempt in {1..60}; do "
        f"if curl -fsS {shlex.quote(base_url + '/api/v1/health')} >/dev/null 2>&1; "
        "then ready=true; break; fi; "
        "kill -0 \"$runtime_pid\" 2>/dev/null; sleep 1; done; "
        "[[ \"$ready\" == true ]]; "
        f"LOCAL_BASE_URL={shlex.quote(base_url)} INCLUDE_STAGING_SIM=false "
        f"PYTHON_BIN={audit_python} make -f scripts/Makefile security-contract-probe"
    )


def _image_args(refs: dict[str, str]) -> str:
    return (
        f"--backend-image {refs['backend']} --backend-db-image {refs['backend_db']} "
        f"--frontend-image {refs['frontend']} --redis-image {refs['redis']}"
    )


def _storage(state: ProdReadinessRunState, action: str) -> str:
    return f'"$RISKHUB_AUDIT_PYTHON" -m prod_readiness_audit.docker_storage {action} {state.run_fragment}'


def _native_operator_id(state: ProdReadinessRunState) -> str:
    # Only address the disposable container that docker run actually created.
    cidfile = shlex.quote(str(state.native_operator_id))
    return f'"$(grep -Ex "[0-9a-f]{{64}}" {cidfile})"'


def _native_lifecycle(
    state: ProdReadinessRunState, deploy_refs: dict[str, str], upgrade_refs: dict[str, str]
) -> ProdReadinessPhase:
    # Let the real CLI create root:10001 shared and 10001:10001 owner-only files
    # without creating a service account on the runner. The operator is disposable.
    # The volume's daemon path must match across the operator's nested bind mounts.
    operator = _native_operator_id(state)
    volume_file = shlex.quote(str(state.tmp_dir / "native-volume.id"))
    scripts = shlex.quote(str(state.root_dir / "scripts"))
    command = f"docker exec {operator}"
    cli = f"{command} ./scripts/deploy.sh"
    common = '--target docker --config "$root/riskhub.env" --secret-dir "$root/secrets" --yes'
    root = f'set -euo pipefail; root="$({command} printenv RISKHUB_RUNTIME_DIR)"; root="${{root%/runtime}}"; '
    helper = f"{command} python -m prod_readiness_audit.native_operator"
    # The security contract probe has already released its loopback listener.
    ports = f"--tls-port {state.security_probe_port} --frontend-port {state.frontend_host_port}"
    release, upgrade = _image_args(deploy_refs), _image_args(upgrade_refs)

    def probe(stage: str, refs: dict[str, str]) -> str:
        return (
            f"{helper} probe --tls-port {state.security_probe_port} "
            f"--stage {stage} --backend-image {refs['backend']} "
            f"--frontend-image {refs['frontend']} --redis-image {refs['redis']}"
        )

    return ProdReadinessPhase(
        "native_operator_lifecycle",
        (
            # The installer owns four fixed container names. Retire the Entra
            # installation first and give native its own *empty* database.
            *(
                ProdReadinessCommand(
                    f"p3_native_retire_{container}", _graceful_container_cleanup(container)
                )
                for container in ("riskhub-frontend", "riskhub-backend", "riskhub-backend-scheduler", "riskhub-redis")
            ),
            ProdReadinessCommand(
                "p3_native_storage", _storage(state, "native"), stop_on_failure=True
            ),
            ProdReadinessCommand(
                "p3_native_database",
                f"docker exec {shlex.quote(state.postgres_container)} createdb -U riskhub riskhub_native",
            ),
            ProdReadinessCommand(
                "p3_native_operator",
                "set -euo pipefail; "
                f"docker volume create --label riskhub.native-audit={state.run_fragment} > {volume_file}; "
                f'volume="$(cat {volume_file})"; '
                'root="$(docker volume inspect --format \'{{.Mountpoint}}\' "$volume")"; '
                f"docker run -d --init --cidfile {shlex.quote(str(state.native_operator_id))} "
                "--user 0:0 --network host "
                "--security-opt no-new-privileges -v /var/run/docker.sock:/var/run/docker.sock "
                f"-v {scripts}:/work/scripts:ro -w /work "
                '-v "$volume:$root" -e RISKHUB_RUNTIME_DIR="$root/runtime" '
                "-e PYTHONPATH=/app:/work/scripts/security -e PYTHONUSERBASE=/home/riskhub/.local "
                "--entrypoint /bin/sleep riskhub-backend-db:verify-prod-install-scripts 10800; "
                # Alpine's nginx installer assumes BusyBox adduser/addgroup.
                # Prepare a locked worker identity only in the disposable operator.
                f"{command} apk add --no-cache bash curl docker-cli openssl shadow; "
                f"{command} groupadd --system nginx; "
                f"{command} useradd --system --gid nginx --no-create-home "
                "--home-dir /var/lib/nginx --shell /bin/false nginx; "
                f"{command} apk add --no-cache nginx",
                timeout_sec=600,
            ),
            ProdReadinessCommand(
                "p3_native_init", f"{root}{cli} init {common} --user-management custom"
            ),
            ProdReadinessCommand(
                "p3_native_secrets_init", f"{root}{cli} secrets-init {common}"
            ),
            ProdReadinessCommand(
                "p3_native_config",
                f"{helper} configure {ports} --postgres-port {state.postgres_port}",
            ),
            ProdReadinessCommand(
                "p3_native_preflight", f"{root}{cli} preflight {common}", timeout_sec=600
            ),
            ProdReadinessCommand(
                "p3_native_dry_run", f"{root}{cli} deploy {common} --dry-run {release}", timeout_sec=600
            ),
            ProdReadinessCommand(
                "p3_native_deploy", f"{root}{cli} deploy {common} {release}", timeout_sec=3600
            ),
            ProdReadinessCommand("p3_native_edge", f"{helper} edge {ports}"),
            ProdReadinessCommand("p3_native_proxy_after_deploy", probe("deploy", deploy_refs)),
            ProdReadinessCommand(
                "p3_native_upgrade", f"{root}{cli} upgrade {common} {upgrade}", timeout_sec=3600
            ),
            ProdReadinessCommand("p3_native_proxy_after_upgrade", probe("upgrade", upgrade_refs)),
            # Native Docker rollback MUST re-preflight the complete prior release.
            # The single-service rollback subcommand is intentionally forbidden.
            ProdReadinessCommand(
                "p3_native_rollback", f"{root}{cli} upgrade {common} {release}", timeout_sec=3600
            ),
            ProdReadinessCommand("p3_native_proxy_after_rollback", probe("rollback", deploy_refs)),
        ),
    )


def _native_fixture_cleanup(state: ProdReadinessRunState) -> str:
    volume_file = shlex.quote(str(state.tmp_dir / "native-volume.id"))
    return (
        _graceful_container_cleanup(_native_operator_id(state))
        + "; removed=$?; set -euo pipefail; "
        f'volume="$(cat {volume_file})"; '
        '[[ "$volume" =~ ^[0-9a-f]{64}$ ]]; '
        'label="$(docker volume inspect --format \'{{index .Labels "riskhub.native-audit"}}\' "$volume")"; '
        f'[[ "$label" == {state.run_fragment} ]]; '
        'docker volume rm "$volume"; exit "$removed"'
    )


def build_prod_readiness_phases(
    state: ProdReadinessRunState,
) -> list[ProdReadinessPhase]:
    meta_dir = shlex.quote(str(state.meta_dir))
    runtime_dir = shlex.quote(str(state.runtime_dir))
    config_path = shlex.quote(str(state.config_path))
    secret_dir = shlex.quote(str(state.secret_dir))
    backend_valid_env = shlex.quote(str(state.tmp_dir / "backend_valid.env"))
    frontend_invalid_host_env = shlex.quote(
        str(state.tmp_dir / "frontend_invalid_host.env")
    )
    frontend_invalid_container_env = shlex.quote(
        str(state.tmp_dir / "frontend_invalid_container.env")
    )
    reports_dir = shlex.quote(str(state.reports_dir))
    root_dir = shlex.quote(str(state.root_dir))
    postgres_container = shlex.quote(state.postgres_container)
    registry_container = shlex.quote(state.registry_container)
    runtime_env = f"RISKHUB_RUNTIME_DIR={runtime_dir}"
    audit_paths_env = f"RISKHUB_DEFAULT_SECRET_DIR={secret_dir} {runtime_env}"
    deploy_common = f"--config {config_path} --secret-dir {secret_dir} --yes"
    backend_image_deploy = shlex.quote(state.backend_image_deploy)
    backend_db_image_deploy = shlex.quote(state.backend_db_image_deploy)
    frontend_image_deploy = shlex.quote(state.frontend_image_deploy)
    redis_image_deploy = shlex.quote(state.redis_image_deploy)
    backend_image_upgrade = shlex.quote(state.backend_image_upgrade)
    backend_db_image_upgrade = shlex.quote(state.backend_db_image_upgrade)
    frontend_image_upgrade = shlex.quote(state.frontend_image_upgrade)
    redis_image_upgrade = shlex.quote(state.redis_image_upgrade)
    deploy_ref_paths = {
        "backend": state.tmp_dir / "backend-image-deploy.ref",
        "backend_db": state.tmp_dir / "backend-db-image-deploy.ref",
        "frontend": state.tmp_dir / "frontend-image-deploy.ref",
        "redis": state.tmp_dir / "redis-image-deploy.ref",
    }
    upgrade_ref_paths = {
        "backend": state.tmp_dir / "backend-image-upgrade.ref",
        "backend_db": state.tmp_dir / "backend-db-image-upgrade.ref",
        "frontend": state.tmp_dir / "frontend-image-upgrade.ref",
        "redis": state.tmp_dir / "redis-image-upgrade.ref",
    }
    deploy_refs = {
        name: f'"$(cat {shlex.quote(str(path))})"'
        for name, path in deploy_ref_paths.items()
    }
    upgrade_refs = {
        name: f'"$(cat {shlex.quote(str(path))})"'
        for name, path in upgrade_ref_paths.items()
    }
    audit_venv = shlex.quote(str(state.audit_venv))
    audit_python = shlex.quote(str(state.audit_python))
    source_python = '"$RISKHUB_AUDIT_PYTHON"'
    backend_tests = (
        f"cd backend && {audit_python} -m pytest "
        "../tests/backend/pytest/test_production_hardening.py "
        "../tests/backend/pytest/test_security_headers.py "
        "../tests/backend/pytest/test_phase500_script_contracts.py "
        "../tests/backend/pytest/test_phase500_script_runtime_contracts.py "
        "../tests/backend/pytest/test_prod_readiness_grype_policy.py "
        "../tests/backend/pytest/test_prod_readiness_native.py -q"
    )
    populate_audit_config = (
        f"{source_python} -m prod_readiness_audit.audit_inputs "
        f"--config-path {config_path} "
        f"--secret-dir {secret_dir} "
        f"--runtime-dir {runtime_dir} "
        f"--postgres-port {state.postgres_port} "
        f"--frontend-host-port {state.frontend_host_port}"
    )
    normalize_audit_permissions = (
        "if ! docker info --format '{{.OperatingSystem}}' | grep -Fq 'Docker Desktop'; then "
        "docker run --rm --entrypoint /bin/sh --user 0:0 "
        f"-v {secret_dir}:/audit-secrets "
        f"-v {runtime_dir}:/audit-runtime "
        "riskhub-backend-db:verify-prod-install-scripts -euc "
        + shlex.quote(
            "chgrp -R 10001 /audit-secrets /audit-runtime; chmod 2750 /audit-runtime"
        )
        + "; fi && docker run --rm --entrypoint /bin/sh --user 0:0 "
        f"-v {secret_dir}:/audit-secrets:ro "
        f"-v {runtime_dir}:/audit-runtime:ro "
        "riskhub-backend-db:verify-prod-install-scripts -euc "
        + shlex.quote(
            'test -z "$(find /audit-secrets -type d ! -perm 0750 -print -quit)"; '
            'test -z "$(find /audit-runtime -mindepth 1 -type d ! -perm 0750 -print -quit)"; '
            "case $(stat -c %a /audit-runtime) in 750|2750) ;; *) exit 1;; esac; "
            'test -z "$(find /audit-secrets /audit-runtime -type f ! -perm 0440 -print -quit)"; '
            'test -z "$(find /audit-secrets /audit-runtime -perm -0007 -print -quit)"'
        )
        + " && docker run --rm "
        f"-v {secret_dir}:/audit-secrets:ro "
        f"-v {runtime_dir}:/audit-runtime:ro "
        "riskhub-backend-db:verify-prod-install-scripts sh -euc "
        + shlex.quote(
            'for path in /audit-secrets/* /audit-runtime/*; do test -r "$path"; done'
        )
    )
    deploy_images = (
        ProdReadinessCommand(
            "p3_build_push_backend_deploy",
            f"docker build --target runtime -t {backend_image_deploy} backend && docker push {backend_image_deploy}",
            timeout_sec=3600,
        ),
        ProdReadinessCommand(
            "p3_build_push_backend_db_deploy",
            (
                f"docker build --target dbtasks -t {backend_db_image_deploy} backend "
                f"&& docker push {backend_db_image_deploy}"
            ),
            timeout_sec=3600,
        ),
        ProdReadinessCommand(
            "p3_build_push_frontend_deploy",
            f"docker build -t {frontend_image_deploy} frontend && docker push {frontend_image_deploy}",
            timeout_sec=3600,
        ),
        ProdReadinessCommand(
            "p3_build_push_redis_deploy",
            (
                f"docker build -t {redis_image_deploy} -f docker/redis/Dockerfile docker/redis "
                f"&& docker push {redis_image_deploy}"
            ),
            timeout_sec=3600,
        ),
    )
    upgrade_images = (
        ProdReadinessCommand(
            "p3_build_push_backend_upgrade",
            f"docker build --target runtime -t {backend_image_upgrade} backend && docker push {backend_image_upgrade}",
            timeout_sec=3600,
        ),
        ProdReadinessCommand(
            "p3_build_push_backend_db_upgrade",
            (
                f"docker build --target dbtasks -t {backend_db_image_upgrade} backend "
                f"&& docker push {backend_db_image_upgrade}"
            ),
            timeout_sec=3600,
        ),
        ProdReadinessCommand(
            "p3_build_push_frontend_upgrade",
            f"docker build -t {frontend_image_upgrade} frontend && docker push {frontend_image_upgrade}",
            timeout_sec=3600,
        ),
        ProdReadinessCommand(
            "p3_build_push_redis_upgrade",
            (
                # Exercise a genuine digest change with the same Redis data format.
                f"docker build --label riskhub.audit=upgrade -t {redis_image_upgrade} "
                "-f docker/redis/Dockerfile docker/redis "
                f"&& docker push {redis_image_upgrade}"
            ),
            timeout_sec=3600,
        ),
    )
    return [
        ProdReadinessPhase(
            "metadata",
            (
                ProdReadinessCommand(
                    "meta_git_head", f"git rev-parse HEAD > {meta_dir}/git_head.txt"
                ),
                ProdReadinessCommand(
                    "meta_git_status_short",
                    f"git status --short > {meta_dir}/git_status_short.txt",
                ),
                ProdReadinessCommand(
                    "meta_python_version",
                    (
                        'if [ ! -x "$RISKHUB_AUDIT_PYTHON" ]; then '
                        "echo 'RISKHUB_PYTHON313_UNAVAILABLE' >&2; exit 1; fi; "
                        f"if ! {source_python} -c "
                        + shlex.quote(
                            "import sys; print(sys.executable); print(sys.version); "
                            "raise SystemExit(0 if sys.version_info[:2] == (3, 13) else 1)"
                        )
                        + f" > {meta_dir}/python_version.txt; then "
                        f"{source_python} --version >&2 || true; "
                        "echo 'RISKHUB_PYTHON313_VERSION_UNSUPPORTED' >&2; exit 1; fi"
                    ),
                ),
                ProdReadinessCommand(
                    "meta_node_version", f"node --version > {meta_dir}/node_version.txt"
                ),
                ProdReadinessCommand(
                    "meta_npm_version", f"npm --version > {meta_dir}/npm_version.txt"
                ),
            ),
        ),
        ProdReadinessPhase(
            "dependencies",
            (
                ProdReadinessCommand(
                    "bootstrap_backend_audit_venv",
                    (
                        f"{source_python} -m venv {audit_venv} && "
                        f"{audit_python} -m pip install "
                        "-c backend/requirements-prod-readiness-audit-constraints.txt "
                        "-r backend/requirements-dev.txt "
                        "'pip-audit==2.10.1'"
                    ),
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "bootstrap_frontend_dependencies",
                    "cd frontend && npm ci --include=dev",
                    timeout_sec=1800,
                ),
            ),
        ),
        ProdReadinessPhase(
            "script_contracts",
            (
                ProdReadinessCommand(
                    "p2_verify_prod_install_scripts",
                    f"BACKEND_PYTHON={audit_python} make -f scripts/Makefile verify-prod-install-scripts",
                    timeout_sec=3600,
                ),
                ProdReadinessCommand(
                    "p2_security_contract_probe",
                    _security_contract_probe_command(state),
                    timeout_sec=1200,
                ),
                ProdReadinessCommand(
                    "p2_security_gap_round5",
                    f"BACKEND_PYTHON={audit_python} make -f scripts/Makefile security-gap-round5",
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "p2_prod_guard_pytests", backend_tests, timeout_sec=1200
                ),
            ),
        ),
        ProdReadinessPhase(
            "operator_lifecycle",
            (
                # A fresh init must name its identity deployment method (ADR-019);
                # audit_inputs then writes the Entra profile this lifecycle deploys.
                ProdReadinessCommand(
                    "p2_deploy_cli_init",
                    f"{runtime_env} ./scripts/deploy.sh init --target docker "
                    f"--user-management entra {deploy_common}",
                    timeout_sec=600,
                ),
                ProdReadinessCommand(
                    "p2_populate_audit_config", populate_audit_config, timeout_sec=120
                ),
                ProdReadinessCommand(
                    "p2_normalize_audit_runtime_permissions",
                    normalize_audit_permissions,
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p2_unsupported_prod_artifacts_absent",
                    (
                        "test ! -e 'docs/deployment/docker-compose-prod.md' "
                        "&& test ! -e 'docs/deployment/kubernetes.md' "
                        "&& test ! -e 'docs/deployment/installation-manual.md' "
                        "&& test ! -e 'docs/deployment/external-postgres-install-scripts.md' "
                        "&& test ! -e 'docs/deployment/component-runtime-entrypoints.md' "
                        "&& test ! -e 'scripts/prod/setup.sh' "
                        "&& test ! -e 'scripts/prod/deploy.sh' "
                        "&& test ! -e 'scripts/prod/upgrade.sh' "
                        "&& test ! -e 'scripts/prod/stop.sh' "
                        "&& test ! -e 'docker-compose.prod.yml'"
                    ),
                    required=False,
                ),
                ProdReadinessCommand(
                    "p2_preflight_invalid_host_range",
                    (
                        f"{audit_paths_env} scripts/prod/preflight.sh "
                        f"--backend-env {backend_valid_env} "
                        f"--frontend-env {frontend_invalid_host_env} --yes"
                    ),
                    required=False,
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p2_preflight_invalid_container_port",
                    (
                        f"{audit_paths_env} scripts/prod/preflight.sh "
                        f"--backend-env {backend_valid_env} "
                        f"--frontend-env {frontend_invalid_container_env} --yes"
                    ),
                    required=False,
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p3_disposable_host", _storage(state, "guard"), stop_on_failure=True
                ),
                ProdReadinessCommand(
                    "p3_start_postgres",
                    _postgres_fixture_command(state),
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p3_wait_postgres",
                    (
                        "bash -lc "
                        + shlex.quote(
                            (
                                "for i in {1..60}; do "
                                f"docker exec {state.postgres_container} pg_isready -U riskhub >/dev/null 2>&1 "
                                "&& exit 0; sleep 1; done; exit 1"
                            )
                        )
                    ),
                ),
                ProdReadinessCommand(
                    "p3_start_registry",
                    f"docker run -d --name {registry_container} -p 127.0.0.1:{state.registry_port}:5000 {REGISTRY_AUDIT_IMAGE}",
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p3_wait_registry",
                    (
                        "bash -lc "
                        + shlex.quote(
                            (
                                "for i in {1..30}; do "
                                f"curl -fsS http://{state.local_registry}/v2/ >/dev/null 2>&1 "
                                "&& exit 0; sleep 1; done; exit 1"
                            )
                        )
                    ),
                ),
                *deploy_images,
                ProdReadinessCommand(
                    "p3_resolve_deploy_image_digests",
                    _repo_digest_resolution_command(
                        (
                            (
                                state.backend_image_deploy,
                                str(deploy_ref_paths["backend"]),
                            ),
                            (
                                state.backend_db_image_deploy,
                                str(deploy_ref_paths["backend_db"]),
                            ),
                            (
                                state.frontend_image_deploy,
                                str(deploy_ref_paths["frontend"]),
                            ),
                            (state.redis_image_deploy, str(deploy_ref_paths["redis"])),
                        )
                    ),
                    timeout_sec=600,
                ),
                ProdReadinessCommand(
                    "p3_entra_storage", _storage(state, "entra"), stop_on_failure=True
                ),
                ProdReadinessCommand(
                    "p3_cli_preflight",
                    f"{runtime_env} ./scripts/deploy.sh preflight --target docker {deploy_common}",
                    timeout_sec=600,
                ),
                ProdReadinessCommand(
                    "p3_cli_deploy",
                    (
                        f"{runtime_env} ./scripts/deploy.sh deploy --target docker {deploy_common} "
                        f"{_image_args(deploy_refs)}"
                    ),
                    timeout_sec=3600,
                ),
                ProdReadinessCommand(
                    "p3_status_after_deploy",
                    "./scripts/deploy.sh status --target docker",
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p3_verify_runtime",
                    "scripts/prod/verify_runtime.sh",
                    timeout_sec=300,
                ),
                ProdReadinessCommand(
                    "p3_cli_smoke_after_deploy",
                    f"{runtime_env} ./scripts/deploy.sh smoke --target docker {deploy_common}",
                    timeout_sec=600,
                ),
                *upgrade_images,
                ProdReadinessCommand(
                    "p3_resolve_upgrade_image_digests",
                    _repo_digest_resolution_command(
                        (
                            (
                                state.backend_image_upgrade,
                                str(upgrade_ref_paths["backend"]),
                            ),
                            (
                                state.backend_db_image_upgrade,
                                str(upgrade_ref_paths["backend_db"]),
                            ),
                            (
                                state.frontend_image_upgrade,
                                str(upgrade_ref_paths["frontend"]),
                            ),
                            (
                                state.redis_image_upgrade,
                                str(upgrade_ref_paths["redis"]),
                            ),
                        )
                    ),
                    timeout_sec=600,
                ),
                ProdReadinessCommand(
                    "p3_cli_upgrade",
                    (
                        f"{runtime_env} ./scripts/deploy.sh upgrade --target docker {deploy_common} "
                        f"{_image_args(upgrade_refs)}"
                    ),
                    timeout_sec=3600,
                ),
                ProdReadinessCommand(
                    "p3_cli_rollback",
                    f"{runtime_env} ./scripts/deploy.sh rollback --target docker {deploy_common} --service all",
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "p3_cli_smoke_after_rollback",
                    f"{runtime_env} ./scripts/deploy.sh smoke --target docker {deploy_common}",
                    timeout_sec=600,
                ),
                ProdReadinessCommand(
                    "p3_backend_docs_code",
                    _backend_http_code_command("/docs"),
                ),
                ProdReadinessCommand(
                    "p3_backend_openapi_code",
                    _backend_http_code_command("/openapi.json"),
                ),
                ProdReadinessCommand(
                    "p3_scheduler_ps",
                    # Inspect actual processes without requiring ps in the image.
                    "set -o pipefail; docker top riskhub-backend-scheduler -eo pid,comm,args "
                    "| grep -F 'uvicorn app.main:app'",
                ),
                ProdReadinessCommand(
                    "p3_frontend_uid", "docker exec riskhub-frontend id -u"
                ),
                ProdReadinessCommand(
                    "p3_postgres_logs",
                    f"docker logs {postgres_container}",
                    required=False,
                ),
            ),
        ),
        _native_lifecycle(state, deploy_refs, upgrade_refs),
        ProdReadinessPhase(
            "supply_chain",
            (
                ProdReadinessCommand(
                    "p4_bandit_high_gate",
                    (
                        f"cd backend && {audit_python} -m bandit --ini .bandit -r app -f json "
                        f"-o {reports_dir}/bandit.json --severity-level high"
                    ),
                    timeout_sec=1200,
                ),
                ProdReadinessCommand(
                    "p4_pip_audit",
                    (
                        f"cd backend && {audit_python} -m pip_audit -r requirements.txt --format json "
                        f"--output {reports_dir}/pip-audit.json"
                    ),
                    timeout_sec=1200,
                ),
                ProdReadinessCommand(
                    "p4_npm_audit_high",
                    (
                        f"set +e; (cd frontend && npm audit --audit-level=high --json "
                        f"> {reports_dir}/npm-audit.json); audit_rc=$?; set -e; "
                        'test "$audit_rc" -le 1; '
                        f"{audit_python} scripts/security/prod_readiness_audit/npm_audit_policy.py "
                        f"--raw-report {reports_dir}/npm-audit.json "
                        "--policy scripts/security/prod_readiness_audit/npm-audit-policy.json "
                        f"--filtered-report {reports_dir}/npm-audit-filtered.json"
                    ),
                    timeout_sec=1200,
                ),
                ProdReadinessCommand(
                    "p4_trivy_backend",
                    _trivy_image_command(
                        backend_image_upgrade, audit_python, f"{reports_dir}/trivy-backend.json"
                    ),
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "p4_trivy_frontend",
                    _trivy_image_command(
                        frontend_image_upgrade, audit_python, f"{reports_dir}/trivy-frontend.json"
                    ),
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "p4_syft_backend",
                    (
                        "image_id=$(docker image inspect --format '{{.Id}}' "
                        f"{backend_image_upgrade}) && "
                        'docker image tag "$image_id" "riskhub-cpython:${image_id#sha256:}" && '
                        "docker run --rm -v /var/run/docker.sock:/var/run/docker.sock "
                        f"-v {reports_dir}:/out {SYFT_IMAGE} "
                        '"riskhub-cpython:${image_id#sha256:}" -o json=/out/sbom-backend.json && '
                        f'{audit_python} scripts/security/cpython_vex.py "$image_id" '
                        f"{reports_dir}/sbom-backend.json {reports_dir}/cpython-backend.vex.json"
                    ),
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "p4_validate_grype_policy",
                    (
                        f"{audit_python} -m prod_readiness_audit.grype_policy "
                        "--policy backend/security/grype-ignore.yaml"
                    ),
                ),
                ProdReadinessCommand(
                    "p4_grype_backend",
                    (
                        f"docker run --rm -v {root_dir}:/repo -v {reports_dir}:/out -w /repo "
                        f"{GRYPE_IMAGE} sbom:/out/sbom-backend.json "
                        "--vex /out/cpython-backend.vex.json --show-suppressed "
                        "--config /repo/backend/security/grype-ignore.yaml "
                        "-o json=/out/grype-backend.json"
                    ),
                    timeout_sec=1800,
                ),
                ProdReadinessCommand(
                    "p4_gitleaks_parse_gate",
                    (
                        f"docker run --rm -v {root_dir}:/repo -w /repo --entrypoint /bin/sh "
                        f"{GITLEAKS_IMAGE} -lc "
                        + shlex.quote(
                            "mkdir -p /tmp/gitleaks-empty && "
                            "gitleaks detect --source /tmp/gitleaks-empty --no-git --config .gitleaks.toml "
                            "--report-format json --report-path /tmp/gitleaks-parse.json --exit-code 0"
                        )
                    ),
                    timeout_sec=600,
                ),
                ProdReadinessCommand(
                    "p4_gitleaks_scan",
                    (
                        f"docker run --rm -v {root_dir}:/repo:ro -v {reports_dir}:/out -w /repo --entrypoint /bin/sh "
                        f"{GITLEAKS_IMAGE} -lc "
                        + shlex.quote(
                            "gitleaks detect --source . --no-git --config .gitleaks.toml "
                            "--redact=100 --report-format json --report-path /out/gitleaks-report.json --exit-code 1"
                        )
                    ),
                    timeout_sec=1200,
                ),
            ),
        ),
        ProdReadinessPhase(
            "cleanup",
            (
                ProdReadinessCommand(
                    "cleanup_final_riskhub-frontend",
                    _graceful_container_cleanup("riskhub-frontend"),
                ),
                ProdReadinessCommand(
                    "cleanup_final_riskhub-backend",
                    _graceful_container_cleanup("riskhub-backend"),
                ),
                ProdReadinessCommand(
                    "cleanup_final_riskhub-backend-scheduler",
                    _graceful_container_cleanup("riskhub-backend-scheduler"),
                ),
                ProdReadinessCommand(
                    "cleanup_final_riskhub-redis",
                    _graceful_container_cleanup("riskhub-redis")
                    + "; removed=$?; "
                    + _storage(state, "cleanup")
                    + ' || exit $?; exit "$removed"',
                ),
                ProdReadinessCommand("cleanup_final_native_fixture", _native_fixture_cleanup(state)),
                ProdReadinessCommand(
                    f"cleanup_final_{state.postgres_container}",
                    _graceful_container_cleanup(postgres_container),
                ),
                ProdReadinessCommand(
                    f"cleanup_final_{state.registry_container}",
                    _graceful_container_cleanup(registry_container),
                ),
            ),
        ),
        ProdReadinessPhase(
            "non_blocking_environment_probes",
            (
                ProdReadinessCommand(
                    "meta_docker_version", "docker version", required=False
                ),
                ProdReadinessCommand("meta_docker_info", "docker info", required=False),
            ),
        ),
    ]
