#!/usr/bin/env bash
set -euo pipefail

linux_python_bin() {
  printf '%s\n' "${RISKHUB_PYTHON_BIN:-python3.13}"
}

linux_require_prerequisites() {
  require_cmd python3
  require_cmd tar
  require_cmd systemctl
  require_cmd nginx
  require_cmd curl
  require_cmd redis-server
  local pybin
  pybin="$(linux_python_bin)"
  require_cmd "$pybin"
  run "$pybin" --version >/dev/null
}

linux_preflight() (
  set -e
  local config_path="$1"
  local allow_port_in_use="${2:-false}"
  linux_require_prerequisites
  runtime_dir=""
  runtime_dir="$(make_runtime_dir "$config_path" "linux")" || exit $?
  trap 'cleanup_runtime_dir "$runtime_dir"' EXIT

  source_metadata_env "$runtime_dir" || exit $?
  check_bind_port "$FRONTEND_BIND_PORT" "$allow_port_in_use" || exit $?
  warn_if_path_not_encrypted_mount "$SECRET_DIR"
)

linux_install_release() (
  set -e
  local bundle_path="$1"
  local bundle_sha256="$2"
  local release_version="$3"
  local release_dir="${LINUX_RELEASES_DIR}/${release_version}"
  extract_root="$(mktemp -d "${TMPDIR:-/tmp}/riskhub-linux-release.XXXXXX")"
  trap 'rm -rf "$extract_root"' EXIT

  run python3 "$RELEASE_BUNDLE_TOOL" extract \
    --bundle "$bundle_path" \
    --sha256 "$bundle_sha256" \
    --destination "$extract_root" \
    --expected-version "$release_version"

  if [[ "$DRY_RUN" == "true" ]]; then
    run_privileged cp -a "${extract_root}/riskhub-linux-${release_version}/." "$release_dir"
    ensure_linux_user
    run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "$release_dir"
  else
    local extracted_dir="${extract_root}/riskhub-linux-${release_version}"
    require_file "${extracted_dir}/manifest.json"
    run_privileged cp -a "${extracted_dir}/." "$release_dir"
    ensure_linux_user
    run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "$release_dir"
  fi
)

linux_install_venvs() {
  local release_dir="$1"
  local pybin
  pybin="$(linux_python_bin)"
  run_privileged_sh \
    "$pybin -m venv ${release_dir}/venv" \
    "$(printf '%q' "$pybin") -m venv $(printf '%q' "${release_dir}/venv")"
  run_privileged_sh \
    "$pybin -m venv ${release_dir}/db-venv" \
    "$(printf '%q' "$pybin") -m venv $(printf '%q' "${release_dir}/db-venv")"

  local runtime_pip_bin="${release_dir}/venv/bin/pip"
  local db_pip_bin="${release_dir}/db-venv/bin/pip"
  local runtime_requirements_file="${release_dir}/backend/requirements-runtime.txt"
  local db_requirements_file="${release_dir}/backend_db/requirements-db.txt"
  local wheel_dir="${release_dir}/backend/wheels"
  run_privileged_sh \
    "${runtime_pip_bin} install --no-index --find-links ${wheel_dir} -r ${runtime_requirements_file}" \
    "$(printf '%q' "$runtime_pip_bin") install --no-index --find-links $(printf '%q' "$wheel_dir") -r $(printf '%q' "$runtime_requirements_file")"
  run_privileged_sh \
    "${db_pip_bin} install --no-index --find-links ${wheel_dir} -r ${db_requirements_file}" \
    "$(printf '%q' "$db_pip_bin") install --no-index --find-links $(printf '%q' "$wheel_dir") -r $(printf '%q' "$db_requirements_file")"
  run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "${release_dir}/venv"
  run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "${release_dir}/db-venv"
}

linux_ensure_log_dir() {
  ensure_dir "$LINUX_LOG_DIR"
  ensure_linux_user
  run_privileged chown "${LINUX_USER}:${LINUX_GROUP}" "$LINUX_LOG_DIR"
  run_privileged chmod 750 "$LINUX_LOG_DIR"
}

linux_render_runtime_files() (
  set -e
  local config_path="$1"
  local runtime_dir="$2"
  local redis_changed_marker="${3:-}"
  tmp_runtime="$(make_temp_dir_in_parent_dir "$(dirname "$runtime_dir")" "riskhub-linux-runtime")"
  trap 'cleanup_temp_dir "$tmp_runtime"' EXIT

  render_runtime_dir "$config_path" "linux" "$tmp_runtime"
  copy_runtime_file "${tmp_runtime}/backend.env" "$LINUX_BACKEND_ENV" 640
  copy_runtime_file "${tmp_runtime}/frontend.env" "${runtime_dir}/frontend.env" 640
  copy_runtime_file "${tmp_runtime}/metadata.env" "${runtime_dir}/metadata.env" 640
  copy_runtime_file "${tmp_runtime}/redis_url" "${runtime_dir}/redis_url" 440

  local backend_unit_tmp="${tmp_runtime}/riskhub-backend.service"
  local scheduler_unit_tmp="${tmp_runtime}/riskhub-scheduler.service"
  local redis_unit_tmp="${tmp_runtime}/riskhub-redis.service"
  local nginx_site_tmp="${tmp_runtime}/riskhub.conf"
  local nginx_full_tmp="${tmp_runtime}/nginx-full.conf"
  render_linux_backend_unit "$config_path" "$backend_unit_tmp"
  render_linux_scheduler_unit "$config_path" "$scheduler_unit_tmp"
  render_linux_redis_unit "$redis_unit_tmp"
  render_linux_site "$config_path" "$nginx_site_tmp"
  render_linux_nginx_full "$config_path" "$nginx_full_tmp"

  run nginx -t -c "$nginx_full_tmp" -p "$tmp_runtime"

  local redis_unit_dest="/etc/systemd/system/${LINUX_REDIS_SERVICE}.service"
  if [[ -n "$redis_changed_marker" ]]; then
    if [[ ! -f "$redis_unit_dest" ]] || ! cmp -s "$redis_unit_tmp" "$redis_unit_dest"; then
      printf 'true\n' >"$redis_changed_marker"
    fi
  fi

  linux_ensure_log_dir
  copy_file "$backend_unit_tmp" "/etc/systemd/system/${LINUX_BACKEND_SERVICE}.service" 644
  copy_file "$scheduler_unit_tmp" "/etc/systemd/system/${LINUX_SCHEDULER_SERVICE}.service" 644
  copy_file "$redis_unit_tmp" "$redis_unit_dest" 644
  copy_file "$nginx_site_tmp" "$LINUX_NGINX_SITE" 644
)

linux_run_release_command() {
  local workdir="$1"
  local display="$2"
  local command_body="$3"
  local command_env="${4:-$LINUX_BACKEND_ENV}"
  local env_loader
  env_loader="$(envfile_loader_snippet "$command_env")"
  log "$display" >&2
  run_privileged runuser -u "$LINUX_USER" -- bash -lc \
    "$(cat <<EOF
set -euo pipefail
${env_loader}
cd $(printf '%q' "$workdir")
${command_body}
EOF
)"
}

linux_run_db_tasks() {
  local release_dir="$1"
  local identity_config="${2:-$LINUX_BACKEND_ENV}"
  local runtime_workdir="${release_dir}/backend"
  local db_workdir="${release_dir}/backend_db"
  local python_bin="${release_dir}/db-venv/bin/python"
  local alembic_bin="${release_dir}/db-venv/bin/alembic"
  local pythonpath="${release_dir}/backend:${release_dir}/backend_db"

  linux_run_release_command \
    "$runtime_workdir" \
    "cd ${runtime_workdir} && PYTHONPATH=${pythonpath} ${alembic_bin} upgrade head" \
    "export PYTHONPATH=$(printf '%q' "$pythonpath"); $(printf '%q' "$alembic_bin") upgrade head"

  linux_run_release_command \
    "$db_workdir" \
    "Initialize or verify installation identity before user bootstrap" \
    "export PYTHONPATH=$(printf '%q' "$pythonpath"); $(printf '%q' "$python_bin") -m scripts.identity_installation initialize --maintenance-confirmed --source linux-bootstrap; $(printf '%q' "$python_bin") -m scripts.identity_installation verify"

  local auth_mode
  auth_mode="$(python3 "$RENDERER" identity-choice --config "$identity_config")"
  if [[ "$auth_mode" == "custom" ]]; then
    local handoff_dir
    # shellcheck disable=SC2153 # RUNTIME_DIR is the shared persistent deployment path.
    handoff_dir="$(dirname "$RUNTIME_DIR")/handoff"
    linux_run_release_command \
      "$db_workdir" "Create or resume protected native enrollment handoffs" \
      "export PYTHONPATH=$(printf '%q' "$pythonpath"); $(printf '%q' "$python_bin") -m scripts.bootstrap_local_users --maintenance-confirmed install --admin-email \"\$BOOTSTRAP_ADMIN_EMAIL\" --cro-email \"\$BOOTSTRAP_CRO_EMAIL\" --handoff-dir $(printf '%q' "$handoff_dir")"
    return
  fi

  linux_run_release_command \
    "$db_workdir" \
    "cd ${db_workdir} && PYTHONPATH=${pythonpath} ${python_bin} -m scripts.seed_roles_permissions" \
    "export PYTHONPATH=$(printf '%q' "$pythonpath"); $(printf '%q' "$python_bin") -m scripts.seed_roles_permissions"

  linux_run_release_command \
    "$db_workdir" \
    "cd ${db_workdir} && PYTHONPATH=${pythonpath} ${python_bin} -m scripts.seed_departments" \
    "export PYTHONPATH=$(printf '%q' "$pythonpath"); $(printf '%q' "$python_bin") -m scripts.seed_departments"

  linux_run_release_command \
    "$db_workdir" \
    "cd ${db_workdir} && PYTHONPATH=${pythonpath} ${python_bin} -m scripts.bootstrap_sso_user --email <admin> --role admin --access-scope global (pre-link)" \
    "export PYTHONPATH=$(printf '%q' "$pythonpath"); admin_args=($(printf '%q' "$python_bin") -m scripts.bootstrap_sso_user --email \"\$BOOTSTRAP_ADMIN_EMAIL\" --role admin --access-scope global); if [[ -n \"\${BOOTSTRAP_ADMIN_EXTERNAL_ID:-}\" ]]; then admin_args+=(--external-id \"\$BOOTSTRAP_ADMIN_EXTERNAL_ID\"); fi; \"\${admin_args[@]}\""

  linux_run_release_command \
    "$db_workdir" \
    "cd ${db_workdir} && PYTHONPATH=${pythonpath} ${python_bin} -m scripts.bootstrap_sso_user --email <cro> --role cro --access-scope global (pre-link)" \
    "export PYTHONPATH=$(printf '%q' "$pythonpath"); cro_args=($(printf '%q' "$python_bin") -m scripts.bootstrap_sso_user --email \"\$BOOTSTRAP_CRO_EMAIL\" --role cro --access-scope global); if [[ -n \"\${BOOTSTRAP_CRO_EXTERNAL_ID:-}\" ]]; then cro_args+=(--external-id \"\$BOOTSTRAP_CRO_EXTERNAL_ID\"); fi; \"\${cro_args[@]}\""
}

linux_identity_preflight() {
  local release_dir="$1" config_path="$2" candidate_dir
  candidate_dir="$(make_runtime_dir "$config_path" linux)"
  local rc=0
  (
    set -e
    run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "$candidate_dir" || exit $?
    linux_run_release_command "${release_dir}/backend" \
      "Check candidate identity, schema and keys before replacing services" \
      "export PYTHONPATH=$(printf '%q' "${release_dir}/backend:${release_dir}/backend_db"); export REDIS_URL_FILE=$(printf '%q' "${candidate_dir}/redis_url"); $(printf '%q' "${release_dir}/db-venv/bin/python") -m scripts.identity_preflight --restore-contract 1" \
      "${candidate_dir}/backend.env"
  ) || rc=$?
  cleanup_runtime_dir "$candidate_dir"
  return "$rc"
}

linux_enable_and_start_or_restart() {
  local unit="$1"
  local restart_if_active="${2:-true}"
  run_privileged systemctl enable "$unit"
  if [[ "$DRY_RUN" == "true" ]]; then
    if [[ "$restart_if_active" == "true" ]]; then
      run_privileged systemctl restart "$unit"
    else
      run_privileged systemctl start "$unit"
    fi
    return 0
  fi
  if systemctl is-active --quiet "$unit" 2>/dev/null; then
    if [[ "$restart_if_active" == "true" ]]; then
      run_privileged systemctl restart "$unit"
    fi
  else
    run_privileged systemctl start "$unit"
  fi
}

linux_reload_services() {
  local restart_redis="${1:-false}"
  run_privileged systemctl daemon-reload
  linux_enable_and_start_or_restart "$LINUX_REDIS_SERVICE" "$restart_redis"
  linux_enable_and_start_or_restart "$LINUX_BACKEND_SERVICE" "true"
  linux_enable_and_start_or_restart "$LINUX_SCHEDULER_SERVICE" "true"
  run_privileged systemctl restart nginx
}

linux_deploy_or_upgrade() (
  set -e
  local action="$1"
  local config_path="$2"
  local bundle_path="$3"
  local bundle_sha256="$4"
  require_file "$bundle_path"
  [[ "$bundle_sha256" =~ ^(sha256:)?[0-9a-fA-F]{64}$ ]] || die "--bundle-sha256 must be a SHA-256 digest"

  local verified_root
  verified_root="$(mktemp -d "${TMPDIR:-/tmp}/riskhub-linux-verified.XXXXXX")"
  local verified_bundle="${verified_root}/bundle.tar.gz"
  local release_dir=""
  local candidate_owned="false"
  trap '
    rc=$?
    rm -rf -- "$verified_root"
    if [[ "$rc" -ne 0 && "$candidate_owned" == "true" && "$DRY_RUN" != "true" && "$(readlink "$LINUX_CURRENT_LINK" || true)" != "$release_dir" && "$(readlink "$LINUX_PREVIOUS_LINK" || true)" != "$release_dir" ]]; then
      run_privileged rm -rf -- "$release_dir"
    fi
    exit "$rc"
  ' EXIT
  cp -- "$bundle_path" "$verified_bundle"

  local release_version
  release_version="$(bundle_version "$verified_bundle" "$bundle_sha256")"
  [[ "$release_version" =~ ^[a-zA-Z0-9][a-zA-Z0-9._+-]*$ ]] || die "Invalid release version"

  local allow_port_in_use="false"
  if [[ "$action" == "upgrade" ]]; then
    allow_port_in_use="true"
    [[ -L "$LINUX_CURRENT_LINK" || -f "$LINUX_BACKEND_ENV" ]] || die "Current linux deployment not found. Use deploy for first install."
  else
    [[ ! -L "$LINUX_CURRENT_LINK" ]] || die "Existing linux deployment detected. Use upgrade instead of deploy."
  fi

  linux_preflight "$config_path" "$allow_port_in_use"
  confirm_or_die "Run linux ${action} using the SHA-256 verified release bundle?"

  release_dir="${LINUX_RELEASES_DIR}/${release_version}"
  [[ ! -e "$release_dir" && ! -L "$release_dir" ]] || die "Release directory already exists: ${release_dir}"
  ensure_dir "$LINUX_RELEASES_DIR"
  # mkdir reserves the candidate atomically. Register cleanup only after success,
  # so an overlapping attempt cannot remove another installer's directory.
  run_privileged mkdir "$release_dir" || exit $?
  candidate_owned="true"
  local previous_target=""
  if [[ -L "$LINUX_CURRENT_LINK" ]]; then
    previous_target="$(readlink "$LINUX_CURRENT_LINK")"
  fi

  linux_install_release "$verified_bundle" "$bundle_sha256" "$release_version"
  linux_install_venvs "$release_dir"
  linux_identity_preflight "$release_dir" "$config_path"
  # shellcheck disable=SC2153 # RUNTIME_DIR is a sourced global from deploy/lib/common.sh.
  if [[ -n "$previous_target" ]]; then
    log "Stopping API and scheduler writers before schema and identity changes..."
    run_privileged systemctl stop "$LINUX_BACKEND_SERVICE" "$LINUX_SCHEDULER_SERVICE"
  fi
  local redis_was_active="false"
  if [[ "$DRY_RUN" != "true" ]] && systemctl is-active --quiet "$LINUX_REDIS_SERVICE" 2>/dev/null; then
    redis_was_active="true"
  fi
  local redis_changed_marker="${verified_root}/redis-unit-changed"
  linux_render_runtime_files "$config_path" "$RUNTIME_DIR" "$redis_changed_marker"
  local redis_restart_needed="false"
  if [[ "$redis_was_active" == "true" && -f "$redis_changed_marker" ]]; then
    redis_restart_needed="true"
  fi
  if [[ "$(python3 "$RENDERER" identity-choice --config "$config_path")" == "custom" ]]; then
    prepare_native_handoff_directory
    run_privileged systemctl daemon-reload
    linux_enable_and_start_or_restart "$LINUX_REDIS_SERVICE" "$redis_restart_needed"
    redis_restart_needed="false"
  fi
  linux_run_db_tasks "$release_dir" "$config_path"

  if [[ -n "$previous_target" ]]; then
    run_privileged ln -sfn "$previous_target" "$LINUX_PREVIOUS_LINK"
  fi
  run_privileged ln -sfn "$release_dir" "$LINUX_CURRENT_LINK"
  linux_reload_services "$redis_restart_needed"
  linux_smoke "$config_path"
)

linux_status() {
  printf '%s\n' "COMPONENT	STATUS"
  for unit in "$LINUX_BACKEND_SERVICE" "$LINUX_SCHEDULER_SERVICE" "nginx" "$LINUX_REDIS_SERVICE"; do
    local status
    status="$(systemctl is-active "$unit" 2>/dev/null || true)"
    printf '%s\t%s\n' "$unit" "${status:-unknown}"
  done
  if [[ -L "$LINUX_CURRENT_LINK" ]]; then
    printf '%s\t%s\n' "current-release" "$(readlink "$LINUX_CURRENT_LINK")"
  else
    printf '%s\t%s\n' "current-release" "missing"
  fi
  if [[ -L "$LINUX_PREVIOUS_LINK" ]]; then
    printf '%s\t%s\n' "previous-release" "$(readlink "$LINUX_PREVIOUS_LINK")"
  else
    printf '%s\t%s\n' "previous-release" "missing"
  fi
}

linux_logs() {
  local service="$1"
  local follow="$2"
  local tail_lines="$3"
  local follow_args=()
  if [[ "$follow" == "true" ]]; then
    follow_args=(-f)
  fi

  case "$service" in
    backend) run_privileged journalctl -u "$LINUX_BACKEND_SERVICE" -n "$tail_lines" "${follow_args[@]}" ;;
    scheduler) run_privileged journalctl -u "$LINUX_SCHEDULER_SERVICE" -n "$tail_lines" "${follow_args[@]}" ;;
    frontend) run_privileged journalctl -u nginx -n "$tail_lines" "${follow_args[@]}" ;;
    redis) run_privileged journalctl -u "$LINUX_REDIS_SERVICE" -n "$tail_lines" "${follow_args[@]}" ;;
    all)
      run_privileged journalctl -u "$LINUX_BACKEND_SERVICE" -u "$LINUX_SCHEDULER_SERVICE" -u nginx -u "$LINUX_REDIS_SERVICE" -n "$tail_lines" "${follow_args[@]}"
      ;;
    *)
      die "Invalid --service for linux logs (expected all|backend|scheduler|frontend|redis)"
      ;;
  esac
}

linux_body_excerpt() {
  local raw="$1"
  local compact
  compact="$(printf '%s' "$raw" | tr '\r\n' ' ' | sed -E 's/[[:space:]]+/ /g')"
  printf '%.200s' "$compact"
}

linux_smoke() {
  local config_path="$1"
  local retries="${RISKHUB_SMOKE_RETRIES:-30}"
  local sleep_seconds="${RISKHUB_SMOKE_SLEEP_SECONDS:-2}"
  local runtime_dir=""
  runtime_dir="$(make_runtime_dir "$config_path" "linux")" || exit $?
  local rc=0
  (
    set -e
    source_metadata_env "$runtime_dir" || exit $?

    local frontend_url="http://127.0.0.1:${FRONTEND_BIND_PORT}"
    local backend_url="http://127.0.0.1:8000"

    if [[ "$DRY_RUN" == "true" ]]; then
      run curl -fsS -H "Host: ${SERVER_NAME}" "${frontend_url}/" || exit $?
      run curl -fsS -H "Host: ${SERVER_NAME}" "${frontend_url}/api/v1/readyz" || exit $?
      run curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/docs" || exit $?
      run curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/openapi.json" || exit $?
    else
      local attempt=1
      local last_frontend_status=""
      local last_frontend_body=""
      local last_readyz_status=""
      local last_readyz_body=""
      local frontend_probe=""
      local readyz_probe=""
      while [[ "$attempt" -le "$retries" ]]; do
        frontend_probe="$(curl -sS -H "Host: ${SERVER_NAME}" -w $'\n%{http_code}' "${frontend_url}/" 2>/dev/null || true)"
        last_frontend_status="$(printf '%s' "$frontend_probe" | tail -n 1 | tr -d '\r')"
        last_frontend_body="$(printf '%s' "$frontend_probe" | sed '$d')"

        readyz_probe="$(curl -sS -H "Host: ${SERVER_NAME}" -w $'\n%{http_code}' "${frontend_url}/api/v1/readyz" 2>/dev/null || true)"
        last_readyz_status="$(printf '%s' "$readyz_probe" | tail -n 1 | tr -d '\r')"
        last_readyz_body="$(printf '%s' "$readyz_probe" | sed '$d')"

        if [[ "$last_frontend_status" =~ ^[23][0-9][0-9]$ ]] && [[ "$last_readyz_status" == "200" ]]; then
          if [[ "$last_readyz_body" == *"\"ready\":true"* ]] && [[ "$last_readyz_body" == *"\"database\":\"connected\""* ]]; then
            break
          fi
        fi

        attempt=$((attempt + 1))
        if [[ "$attempt" -le "$retries" ]]; then
          sleep "$sleep_seconds"
        fi
      done

      if [[ "$attempt" -gt "$retries" ]]; then
        die "Smoke failed: frontend or /api/v1/readyz did not become ready (host=${SERVER_NAME} root_status=${last_frontend_status:-n/a} root_body='$(linux_body_excerpt "$last_frontend_body")' readyz_status=${last_readyz_status:-n/a} readyz_body='$(linux_body_excerpt "$last_readyz_body")')"
      fi

      local docs_code
      docs_code="$(curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/docs" 2>/dev/null || true)"
      local openapi_code
      openapi_code="$(curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/openapi.json" 2>/dev/null || true)"
      [[ "$docs_code" == "404" ]] || die "Expected /docs to be disabled in production, got HTTP ${docs_code}"
      [[ "$openapi_code" == "404" ]] || die "Expected /openapi.json to be disabled in production, got HTTP ${openapi_code}"

      [[ -L "$LINUX_CURRENT_LINK" ]] || die "Current linux deployment not found for reliability check"
      local release_dir
      release_dir="$(readlink "$LINUX_CURRENT_LINK")" || exit $?
      local python_bin="${release_dir}/venv/bin/python"
      local reliability_cmd
      reliability_cmd="$(cat <<EOF
$(printf '%q' "$python_bin") - <<'PY'
import asyncio
import json
import os
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REQUIRED_TABLES = {"scheduler_job_runs", "app_outbox_events"}


async def main() -> None:
    db_url = Path(os.environ["DATABASE_URL_FILE"]).read_text(encoding="utf-8").strip()
    engine = create_async_engine(db_url)
    try:
        async with engine.connect() as conn:
            table_names = set(
                (
                    await conn.execute(
                        text(
                            "SELECT tablename FROM pg_tables "
                            "WHERE schemaname = 'public' "
                            "AND tablename IN ('scheduler_job_runs', 'app_outbox_events')"
                        )
                    )
                ).scalars()
            )
            missing_tables = sorted(REQUIRED_TABLES - table_names)
            scheduler_runtime_rows = 0
            dead_letter_count = 0
            if not missing_tables:
                scheduler_runtime_rows = int(
                    (
                        await conn.execute(
                            text(
                                "SELECT COUNT(*) FROM scheduler_job_runs "
                                "WHERE job_name = '__scheduler_runtime__' AND status = 'running'"
                            )
                        )
                    ).scalar_one()
                )
                dead_letter_count = int(
                    (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM app_outbox_events WHERE status = 'dead_letter'")
                        )
                    ).scalar_one()
                )
    finally:
        await engine.dispose()

    payload = {
        "missing_tables": missing_tables,
        "scheduler_runtime_rows": scheduler_runtime_rows,
        "dead_letter_count": dead_letter_count,
    }
    print(json.dumps(payload, sort_keys=True))
    if missing_tables or dead_letter_count != 0:
        raise SystemExit(1)
    if scheduler_runtime_rows == 0:
        raise SystemExit(75)  # EX_TEMPFAIL: scheduler may still be starting.
    if scheduler_runtime_rows != 1:
        raise SystemExit(1)


asyncio.run(main())
PY
EOF
)"
      local reliability_attempt=1
      local reliability_report=""
      local reliability_status=0
      while [[ "$reliability_attempt" -le "$retries" ]]; do
        if reliability_report="$(
          linux_run_release_command \
            "${release_dir}/backend" \
            "cd ${release_dir}/backend && ${python_bin} reliability runtime check" \
            "$reliability_cmd"
        )"; then
          break
        else
          reliability_status=$?
        fi
        if [[ "$reliability_status" -ne 75 ]]; then
          die "Reliability runtime check failed: ${reliability_report:-no output}"
        fi
        reliability_attempt=$((reliability_attempt + 1))
        if [[ "$reliability_attempt" -le "$retries" ]]; then
          sleep "$sleep_seconds"
        fi
      done

      if [[ "$reliability_attempt" -gt "$retries" ]]; then
        die "Reliability runtime check failed: scheduler runtime evidence did not become ready (${reliability_report:-no output})"
      fi
      log "Smoke: reliability runtime OK ${reliability_report}"
    fi
  ) || rc=$?

  cleanup_runtime_dir "$runtime_dir"
  return "$rc"
}

linux_rollback() {
  local config_path="$1"
  [[ -L "$LINUX_CURRENT_LINK" ]] || die "Current linux deployment not found."
  [[ -L "$LINUX_PREVIOUS_LINK" ]] || die "Previous linux deployment not found."
  linux_preflight "$config_path" "true"
  confirm_or_die "Rollback linux deployment to the previous release? (DB will NOT be downgraded)"

  local current_target previous_target
  current_target="$(readlink "$LINUX_CURRENT_LINK")"
  previous_target="$(readlink "$LINUX_PREVIOUS_LINK")"
  linux_identity_preflight "$previous_target" "$config_path"
  run_privileged ln -sfn "$previous_target" "$LINUX_CURRENT_LINK"
  run_privileged ln -sfn "$current_target" "$LINUX_PREVIOUS_LINK"
  linux_reload_services "false"
  linux_smoke "$config_path"
}
