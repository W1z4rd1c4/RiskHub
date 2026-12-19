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
  trap 'rc=$?; set +e; cleanup_runtime_dir "${runtime_dir:-}" || true; exit "$rc"' EXIT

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
  trap 'rc=$?; set +e; rm -rf -- "${extract_root:-}" || true; exit "$rc"' EXIT

  run python3 "$RELEASE_BUNDLE_TOOL" extract \
    --bundle "$bundle_path" \
    --sha256 "$bundle_sha256" \
    --destination "$extract_root" \
    --expected-version "$release_version"

  if [[ "$DRY_RUN" == "true" ]]; then
    run_privileged cp -a "${extract_root}/riskhub-linux-${release_version}/." "$release_dir"
    run_privileged mkdir -p "${release_dir}/backend/logs"
    ensure_linux_user
    run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "$release_dir"
  else
    local extracted_dir="${extract_root}/riskhub-linux-${release_version}"
    require_file "${extracted_dir}/manifest.json"
    run_privileged cp -a "${extracted_dir}/." "$release_dir"
    run_privileged mkdir -p "${release_dir}/backend/logs"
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
  local constraints_file="${release_dir}/backend/requirements-constraints.txt"
  local wheel_dir="${release_dir}/backend/wheels"
  local constraint_display=""
  local constraint_cmd=""
  if [[ -f "$constraints_file" ]]; then
    constraint_display=" -c ${constraints_file}"
    constraint_cmd=" -c $(printf '%q' "$constraints_file")"
  fi
  run_privileged_sh \
    "${runtime_pip_bin} install --no-index --only-binary=:all: --find-links ${wheel_dir}${constraint_display} -r ${runtime_requirements_file}" \
    "$(printf '%q' "$runtime_pip_bin") install --no-index --only-binary=:all: --find-links $(printf '%q' "$wheel_dir")${constraint_cmd} -r $(printf '%q' "$runtime_requirements_file")"
  run_privileged_sh \
    "${db_pip_bin} install --no-index --only-binary=:all: --find-links ${wheel_dir}${constraint_display} -r ${db_requirements_file}" \
    "$(printf '%q' "$db_pip_bin") install --no-index --only-binary=:all: --find-links $(printf '%q' "$wheel_dir")${constraint_cmd} -r $(printf '%q' "$db_requirements_file")"
  run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "${release_dir}/venv"
  run_privileged chown -R "${LINUX_USER}:${LINUX_GROUP}" "${release_dir}/db-venv"
}

linux_render_runtime_files() (
  set -e
  local config_path="$1"
  local runtime_dir="$2"
  tmp_runtime="$(make_temp_dir_in_parent_dir "$(dirname "$runtime_dir")" "riskhub-linux-runtime")"
  trap 'rc=$?; set +e; cleanup_temp_dir "${tmp_runtime:-}" || true; exit "$rc"' EXIT

  render_runtime_dir "$config_path" "linux" "$tmp_runtime"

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

  # Validate rendered nginx config completely before mutating persistent runtime or system files.
  run nginx -t -c "$nginx_full_tmp" -p "$tmp_runtime"

  copy_runtime_file "${tmp_runtime}/backend.env" "$LINUX_BACKEND_ENV" 640
  copy_runtime_file "${tmp_runtime}/frontend.env" "${runtime_dir}/frontend.env" 640
  copy_runtime_file "${tmp_runtime}/metadata.env" "${runtime_dir}/metadata.env" 640
  copy_runtime_file "${tmp_runtime}/redis_url" "${runtime_dir}/redis_url" 440

  copy_file "$backend_unit_tmp" "/etc/systemd/system/${LINUX_BACKEND_SERVICE}.service" 644
  copy_file "$scheduler_unit_tmp" "/etc/systemd/system/${LINUX_SCHEDULER_SERVICE}.service" 644
  copy_file "$redis_unit_tmp" "/etc/systemd/system/${LINUX_REDIS_SERVICE}.service" 644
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

linux_reload_services() {
  run_privileged systemctl daemon-reload
  run_privileged systemctl enable --now "$LINUX_REDIS_SERVICE"
  run_privileged systemctl enable --now "$LINUX_BACKEND_SERVICE"
  run_privileged systemctl enable --now "$LINUX_SCHEDULER_SERVICE"
  run_privileged systemctl restart "$LINUX_REDIS_SERVICE"
  run_privileged systemctl restart "$LINUX_BACKEND_SERVICE"
  run_privileged systemctl restart "$LINUX_SCHEDULER_SERVICE"
  run_privileged systemctl restart nginx
}

LINUX_DEPLOY_LOCK_DIR=""
LINUX_DEPLOY_LOCK_TOKEN=""
LINUX_DEPLOY_RECLAIM_DIR=""
LINUX_DEPLOY_RECLAIM_TOKEN=""

_linux_lock_run() {
  local lock_parent="$1"
  shift
  if [[ "$EUID" -eq 0 || -w "$lock_parent" ]]; then
    "$@"
  else
    run_privileged "$@"
  fi
}

_linux_lock_write_owner() {
  local lock_parent="$1"
  local lock_dir="$2"
  local holder_pid="$3"
  local token="$4"
  _linux_lock_run "$lock_parent" python3 -c '
import os, sys, time
from pathlib import Path

lock_dir = Path(sys.argv[1])
pid = int(sys.argv[2])
token = sys.argv[3]
start_time = ""
try:
    raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    rparen = raw.rfind(")")
    if rparen != -1:
        fields = raw[rparen + 2 :].split()
        if len(fields) >= 20:
            start_time = fields[19]
except OSError:
    pass

os.chmod(lock_dir, 0o755)
tmp = lock_dir / f".owner.{pid}.tmp"
tmp.write_text(
    f"pid={pid}\nstart_time={start_time}\ntoken={token}\ntimestamp={int(time.time())}\n",
    encoding="utf-8",
)
os.chmod(tmp, 0o644)
os.replace(tmp, lock_dir / "owner")
' "$lock_dir" "$holder_pid" "$token"
}

_linux_lock_probe_owner() {
  local lock_parent="$1"
  local lock_dir="$2"
  local -a cmd=(python3 -c '
import errno, os, sys, time
from pathlib import Path

lock_dir = Path(sys.argv[1])
owner_file = lock_dir / "owner"

def read_proc_stat(pid: int) -> tuple[str | None, str | None]:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None, None
    rparen = raw.rfind(")")
    if rparen == -1:
        return None, None
    fields = raw[rparen + 2 :].split()
    if len(fields) < 20:
        return None, None
    return fields[0], fields[19]

ready = False
for attempt in range(4):
    if owner_file.is_file():
        ready = True
        break
    if attempt < 3:
        time.sleep(0.05)

if not ready:
    try:
        age = time.time() - lock_dir.stat().st_mtime
    except FileNotFoundError:
        print("MISSING")
        raise SystemExit(0)
    except OSError:
        print("ALIVE unknown")
        raise SystemExit(0)
    print("STALE missing-owner" if age > 30 else "ALIVE initializing")
    raise SystemExit(0)

meta: dict[str, str] = {}
try:
    for line in owner_file.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            meta[k.strip()] = v.strip()
except OSError:
    print("ALIVE unreadable-owner")
    raise SystemExit(0)

try:
    pid = int(meta.get("pid", ""))
    if pid <= 0:
        raise ValueError("non-positive pid")
except ValueError:
    print("ALIVE invalid-pid")
    raise SystemExit(0)

recorded_start = meta.get("start_time", "")
token = meta.get("token", "")
alive = False
try:
    os.kill(pid, 0)
    alive = True
except ProcessLookupError:
    alive = False
except PermissionError:
    alive = True
except OSError as exc:
    alive = exc.errno != errno.ESRCH

if alive:
    state, current_start = read_proc_stat(pid)
    if state == "Z":
        alive = False
    elif recorded_start and current_start and current_start != recorded_start:
        alive = False

if alive:
    print(f"ALIVE {pid}")
else:
    print(f"STALE {pid} {recorded_start} {token}")
' "$lock_dir")
  if [[ "$EUID" -eq 0 || ( -w "$lock_parent" && ( ! -d "$lock_dir" || -r "$lock_dir" ) ) ]]; then
    "${cmd[@]}"
  else
    run_privileged "${cmd[@]}"
  fi
}

_linux_lock_acquire_reclaim() {
  local lock_parent="$1"
  local reclaim_dir="$2"
  local holder_pid="$3"
  local reclaim_token="$4"
  _linux_lock_run "$lock_parent" python3 -c '
import errno, fcntl, os, shutil, sys, time
from pathlib import Path

reclaim_dir = Path(sys.argv[1])
holder_pid = int(sys.argv[2])
reclaim_token = sys.argv[3]


def read_proc_stat(pid: int) -> tuple[str | None, str | None]:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None, None
    rparen = raw.rfind(")")
    if rparen == -1:
        return None, None
    fields = raw[rparen + 2 :].split()
    if len(fields) < 20:
        return None, None
    return fields[0], fields[19]


def write_owner(target_dir: Path, pid: int, token: str) -> None:
    _, start_time = read_proc_stat(pid)
    start_str = start_time or ""
    os.chmod(target_dir, 0o755)
    tmp = target_dir / f".owner.{pid}.tmp"
    tmp.write_text(
        f"pid={pid}\nstart_time={start_str}\ntoken={token}\ntimestamp={int(time.time())}\n",
        encoding="utf-8",
    )
    os.chmod(tmp, 0o644)
    os.replace(tmp, target_dir / "owner")


def probe_reclaim_state(target_dir: Path) -> str:
    owner_file = target_dir / "owner"
    ready = False
    for attempt in range(4):
        if owner_file.is_file():
            ready = True
            break
        if attempt < 3:
            time.sleep(0.05)

    if not ready:
        try:
            age = time.time() - target_dir.stat().st_mtime
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "alive"
        return "stale" if age > 30 else "alive"

    meta: dict[str, str] = {}
    try:
        for line in owner_file.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                meta[k.strip()] = v.strip()
    except OSError:
        try:
            age = time.time() - target_dir.stat().st_mtime
        except OSError:
            return "alive"
        return "stale" if age > 30 else "alive"

    try:
        pid = int(meta.get("pid", ""))
        if pid <= 0:
            raise ValueError("non-positive pid")
    except ValueError:
        try:
            age = time.time() - target_dir.stat().st_mtime
        except OSError:
            return "alive"
        return "stale" if age > 30 else "alive"

    recorded_start = meta.get("start_time", "")
    alive = False
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    except PermissionError:
        alive = True
    except OSError as exc:
        alive = exc.errno != errno.ESRCH

    if alive:
        state, current_start = read_proc_stat(pid)
        if state == "Z":
            alive = False
        elif recorded_start and current_start and current_start != recorded_start:
            alive = False

    return "alive" if alive else "stale"


for _ in range(3):
    try:
        os.mkdir(reclaim_dir, 0o755)
    except FileExistsError:
        try:
            fd = os.open(reclaim_dir, os.O_RDONLY | os.O_DIRECTORY)
        except FileNotFoundError:
            continue
        except OSError:
            raise SystemExit(1)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit(1)
            try:
                st_fd = os.fstat(fd)
                st_path = os.stat(reclaim_dir)
            except FileNotFoundError:
                continue
            if (st_fd.st_dev, st_fd.st_ino) != (st_path.st_dev, st_path.st_ino):
                continue
            state = probe_reclaim_state(reclaim_dir)
            if state == "missing":
                continue
            if state != "stale":
                raise SystemExit(1)
            tomb = reclaim_dir.parent / f"{reclaim_dir.name}.stale.{holder_pid}.{time.time_ns()}"
            try:
                os.rename(reclaim_dir, tomb)
            except FileNotFoundError:
                continue
            shutil.rmtree(tomb, ignore_errors=True)
        finally:
            os.close(fd)
    else:
        write_owner(reclaim_dir, holder_pid, reclaim_token)
        raise SystemExit(0)

raise SystemExit(1)
' "$reclaim_dir" "$holder_pid" "$reclaim_token"
}

_linux_lock_release_dir() {
  local lock_parent="$1"
  local target_dir="$2"
  local lock_token="${3:-}"
  local require_owner="${4:-0}"
  local -a cmd=(python3 -c '
import shutil, sys
from pathlib import Path

target_dir = Path(sys.argv[1])
expected_token = sys.argv[2]
require_owner = sys.argv[3] == "1"

if not target_dir.is_dir():
    raise SystemExit(0)

owner_file = target_dir / "owner"
if expected_token:
    if owner_file.is_file():
        try:
            lines = owner_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            raise SystemExit(0)
        if f"token={expected_token}" not in lines:
            raise SystemExit(0)
    elif require_owner:
        raise SystemExit(0)

shutil.rmtree(target_dir, ignore_errors=True)
' "$target_dir" "$lock_token" "$require_owner")
  if [[ "$EUID" -eq 0 || ( -w "$lock_parent" && ( ! -e "$target_dir" || ( -r "$target_dir" && -w "$target_dir" ) ) ) ]]; then
    _linux_lock_run "$lock_parent" "${cmd[@]}"
  else
    run_privileged "${cmd[@]}"
  fi
}

linux_acquire_deploy_lock() {
  if [[ "$DRY_RUN" == "true" ]]; then
    return 0
  fi
  local lock_parent
  lock_parent="$(dirname "$LINUX_RELEASES_DIR")"
  ensure_dir "$lock_parent"

  local lock_dir="${lock_parent}/.riskhub-linux-deploy.lock.d"
  local holder_pid="${BASHPID:-$$}"
  local token=""
  token="${holder_pid}-$(date +%s%N 2>/dev/null || date +%s)-${RANDOM}"

  if _linux_lock_run "$lock_parent" mkdir "$lock_dir" 2>/dev/null; then
    LINUX_DEPLOY_LOCK_DIR="$lock_dir"
    LINUX_DEPLOY_LOCK_TOKEN="$token"
    _linux_lock_write_owner "$lock_parent" "$lock_dir" "$holder_pid" "$token"
    return 0
  fi

  local probe_out=""
  probe_out="$(_linux_lock_probe_owner "$lock_parent" "$lock_dir" 2>/dev/null || printf 'ALIVE unknown\n')"
  if [[ "$probe_out" == "MISSING" ]]; then
    if _linux_lock_run "$lock_parent" mkdir "$lock_dir" 2>/dev/null; then
      LINUX_DEPLOY_LOCK_DIR="$lock_dir"
      LINUX_DEPLOY_LOCK_TOKEN="$token"
      _linux_lock_write_owner "$lock_parent" "$lock_dir" "$holder_pid" "$token"
      return 0
    fi
  elif [[ "$probe_out" == STALE\ * ]]; then
    local stale_sig="${probe_out#STALE }"
    local reclaim_dir="${lock_dir}.reclaim"
    local reclaim_token="reclaim-${token}"
    LINUX_DEPLOY_RECLAIM_DIR="$reclaim_dir"
    LINUX_DEPLOY_RECLAIM_TOKEN="$reclaim_token"
    if _linux_lock_acquire_reclaim "$lock_parent" "$reclaim_dir" "$holder_pid" "$reclaim_token" 2>/dev/null; then
      local probe_recheck=""
      probe_recheck="$(_linux_lock_probe_owner "$lock_parent" "$lock_dir" 2>/dev/null || printf 'ALIVE unknown\n')"
      if [[ "$probe_recheck" == "STALE ${stale_sig}" ]]; then
        warn "Recovering stale Linux deployment lock (${lock_dir}; ${stale_sig})"
        _linux_lock_run "$lock_parent" rm -rf -- "$lock_dir"
      fi
      _linux_lock_release_dir "$lock_parent" "$reclaim_dir" "$reclaim_token" 1 || true
      LINUX_DEPLOY_RECLAIM_DIR=""
      LINUX_DEPLOY_RECLAIM_TOKEN=""
      if _linux_lock_run "$lock_parent" mkdir "$lock_dir" 2>/dev/null; then
        LINUX_DEPLOY_LOCK_DIR="$lock_dir"
        LINUX_DEPLOY_LOCK_TOKEN="$token"
        _linux_lock_write_owner "$lock_parent" "$lock_dir" "$holder_pid" "$token"
        return 0
      fi
    else
      LINUX_DEPLOY_RECLAIM_DIR=""
      LINUX_DEPLOY_RECLAIM_TOKEN=""
    fi
  fi

  die "Another Linux deployment or rollback is already in progress (lock: ${lock_dir})"
}

linux_release_deploy_lock() {
  if [[ -n "${LINUX_DEPLOY_RECLAIM_DIR:-}" ]]; then
    local reclaim_dir="$LINUX_DEPLOY_RECLAIM_DIR"
    local reclaim_token="${LINUX_DEPLOY_RECLAIM_TOKEN:-}"
    local reclaim_parent
    reclaim_parent="$(dirname "$reclaim_dir")"
    LINUX_DEPLOY_RECLAIM_DIR=""
    LINUX_DEPLOY_RECLAIM_TOKEN=""
    _linux_lock_release_dir "$reclaim_parent" "$reclaim_dir" "$reclaim_token" 1 || true
  fi
  if [[ -z "${LINUX_DEPLOY_LOCK_DIR:-}" ]]; then
    return 0
  fi
  local lock_dir="$LINUX_DEPLOY_LOCK_DIR"
  local lock_token="${LINUX_DEPLOY_LOCK_TOKEN:-}"
  local lock_parent
  lock_parent="$(dirname "$lock_dir")"
  LINUX_DEPLOY_LOCK_DIR=""
  LINUX_DEPLOY_LOCK_TOKEN=""
  _linux_lock_release_dir "$lock_parent" "$lock_dir" "$lock_token" 0 || true
}

_linux_probe_config_path() {
  local src="$1"
  python3 -c '
import os, stat, sys

path = sys.argv[1]
try:
    st = os.stat(path)
except FileNotFoundError:
    print("missing")
except NotADirectoryError:
    print("missing")
except PermissionError:
    print("privileged_unknown")
else:
    if not stat.S_ISREG(st.st_mode):
        print("missing")
    elif os.access(path, os.R_OK):
        print("readable")
    else:
        print("privileged_exists")
' "$src"
}

linux_snapshot_active_config() {
  local snapshot_dir="$1"
  mkdir -p "${snapshot_dir}/files"
  chmod 700 "${snapshot_dir}/files"
  : >"${snapshot_dir}/manifest.tsv"
  chmod 600 "${snapshot_dir}/manifest.tsv"

  local idx=0 entry kind mode src state backup
  # shellcheck disable=SC2153 # RUNTIME_DIR is a sourced global from deploy/lib/common.sh.
  local -a entries=(
    "runtime|640|${LINUX_BACKEND_ENV}"
    "runtime|640|${RUNTIME_DIR}/frontend.env"
    "runtime|640|${RUNTIME_DIR}/metadata.env"
    "runtime|440|${RUNTIME_DIR}/redis_url"
    "system|644|/etc/systemd/system/${LINUX_BACKEND_SERVICE}.service"
    "system|644|/etc/systemd/system/${LINUX_SCHEDULER_SERVICE}.service"
    "system|644|/etc/systemd/system/${LINUX_REDIS_SERVICE}.service"
    "system|644|${LINUX_NGINX_SITE}"
  )
  for entry in "${entries[@]}"; do
    IFS='|' read -r kind mode src <<<"$entry"
    state="$(_linux_probe_config_path "$src")"
    case "$state" in
      readable)
        idx=$((idx + 1))
        backup="${snapshot_dir}/files/${idx}"
        cp -- "$src" "$backup"
        chmod 600 "$backup"
        printf '%s\t%s\t%s\t%s\n' "${idx}" "${kind}" "${mode}" "${src}" >>"${snapshot_dir}/manifest.tsv"
        ;;
      privileged_exists)
        idx=$((idx + 1))
        backup="${snapshot_dir}/files/${idx}"
        run_privileged cp -- "$src" "$backup"
        run_privileged chown "${EUID}:$(id -g)" "$backup"
        run_privileged chmod 600 "$backup"
        printf '%s\t%s\t%s\t%s\n' "${idx}" "${kind}" "${mode}" "${src}" >>"${snapshot_dir}/manifest.tsv"
        ;;
      privileged_unknown)
        if run_privileged test -f "$src"; then
          idx=$((idx + 1))
          backup="${snapshot_dir}/files/${idx}"
          run_privileged cp -- "$src" "$backup"
          run_privileged chown "${EUID}:$(id -g)" "$backup"
          run_privileged chmod 600 "$backup"
          printf '%s\t%s\t%s\t%s\n' "${idx}" "${kind}" "${mode}" "${src}" >>"${snapshot_dir}/manifest.tsv"
        fi
        ;;
      missing)
        ;;
    esac
  done
}

linux_restore_active_config() {
  local snapshot_dir="$1"
  [[ -n "$snapshot_dir" && -f "${snapshot_dir}/manifest.tsv" ]] || return 0
  local idx kind mode dest backup
  while IFS=$'\t' read -r idx kind mode dest; do
    [[ -n "$idx" && -n "$kind" && -n "$mode" && -n "$dest" ]] || continue
    backup="${snapshot_dir}/files/${idx}"
    [[ -f "$backup" ]] || continue
    if [[ "$kind" == "runtime" ]]; then
      copy_runtime_file "$backup" "$dest" "$mode" || true
    else
      copy_file "$backup" "$dest" "$mode" || true
    fi
  done <"${snapshot_dir}/manifest.tsv"
}

linux_deploy_or_upgrade() (
  set -e
  local action="$1"
  local config_path="$2"
  local bundle_path="$3"
  local bundle_sha256="$4"
  require_file "$bundle_path"
  [[ "$bundle_sha256" =~ ^(sha256:)?[0-9a-fA-F]{64}$ ]] || die "--bundle-sha256 must be a SHA-256 digest"

  verified_root=""
  config_snapshot=""
  release_dir=""
  candidate_owned="false"
  snapshot_taken="false"
  services_stopped="false"
  activated="false"
  trap '
    rc=$?
    set +e
    if [[ "$rc" -ne 0 && "$DRY_RUN" != "true" && "$activated" != "true" ]]; then
      if [[ "$snapshot_taken" == "true" ]]; then
        linux_restore_active_config "${config_snapshot:-}" || true
      fi
      if [[ "$services_stopped" == "true" ]]; then
        run_privileged systemctl daemon-reload || true
        run_privileged systemctl start "$LINUX_BACKEND_SERVICE" "$LINUX_SCHEDULER_SERVICE" || true
      fi
    fi
    cleanup_temp_dir "${config_snapshot:-}" || true
    if [[ -n "${verified_root:-}" && -d "$verified_root" ]]; then
      rm -rf -- "$verified_root" || true
    fi
    if [[ "$rc" -ne 0 && "$candidate_owned" == "true" && "$DRY_RUN" != "true" && "$(readlink "$LINUX_CURRENT_LINK" 2>/dev/null || true)" != "$release_dir" && "$(readlink "$LINUX_PREVIOUS_LINK" 2>/dev/null || true)" != "$release_dir" ]]; then
      run_privileged rm -rf -- "$release_dir" || true
    fi
    linux_release_deploy_lock || true
    exit "$rc"
  ' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP

  verified_root="$(mktemp -d "${TMPDIR:-/tmp}/riskhub-linux-verified.XXXXXX")"
  local verified_bundle="${verified_root}/bundle.tar.gz"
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
  linux_acquire_deploy_lock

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
  if [[ -n "$previous_target" ]]; then
    if [[ "$DRY_RUN" != "true" ]]; then
      config_snapshot="$(make_temp_dir_in_parent_dir "$(runtime_parent_dir)" "riskhub-linux-snapshot")"
      linux_snapshot_active_config "$config_snapshot"
      snapshot_taken="true"
    fi
    log "Stopping API and scheduler writers before schema and identity changes..."
    run_privileged systemctl stop "$LINUX_BACKEND_SERVICE" "$LINUX_SCHEDULER_SERVICE"
    services_stopped="true"
  fi
  # shellcheck disable=SC2153 # RUNTIME_DIR is a sourced global from deploy/lib/common.sh.
  linux_render_runtime_files "$config_path" "$RUNTIME_DIR"
  if [[ "$(python3 "$RENDERER" identity-choice --config "$config_path")" == "custom" ]]; then
    prepare_native_handoff_directory
    run_privileged systemctl daemon-reload
    run_privileged systemctl enable --now "$LINUX_REDIS_SERVICE"
  fi
  linux_run_db_tasks "$release_dir" "$config_path"

  if [[ -n "$previous_target" ]]; then
    run_privileged ln -sfn "$previous_target" "$LINUX_PREVIOUS_LINK"
  fi
  run_privileged ln -sfn "$release_dir" "$LINUX_CURRENT_LINK"
  activated="true"
  linux_reload_services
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

linux_smoke() {
  local config_path="$1"
  local runtime_dir=""
  runtime_dir="$(make_runtime_dir "$config_path" "linux")" || exit $?
  local rc=0
  {
    source_metadata_env "$runtime_dir"

    local frontend_url="http://127.0.0.1:${FRONTEND_BIND_PORT}"
    local backend_url="http://127.0.0.1:8000"

    if [[ "$DRY_RUN" == "true" ]]; then
      run curl -fsS -H "Host: ${SERVER_NAME}" "${frontend_url}/"
      run curl -fsS -H "Host: ${SERVER_NAME}" "${frontend_url}/api/v1/readyz"
      run curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/docs"
      run curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/openapi.json"
    else
      curl -fsS -H "Host: ${SERVER_NAME}" "${frontend_url}/" >/dev/null
      curl -fsS -H "Host: ${SERVER_NAME}" "${frontend_url}/api/v1/readyz" >/dev/null

      local docs_code
      docs_code="$(curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/docs" 2>/dev/null || true)"
      local openapi_code
      openapi_code="$(curl -sS -H "Host: ${SERVER_NAME}" -o /dev/null -w "%{http_code}" "${backend_url}/openapi.json" 2>/dev/null || true)"
      [[ "$docs_code" == "404" ]] || die "Expected /docs to be disabled in production, got HTTP ${docs_code}"
      [[ "$openapi_code" == "404" ]] || die "Expected /openapi.json to be disabled in production, got HTTP ${openapi_code}"

      [[ -L "$LINUX_CURRENT_LINK" ]] || die "Current linux deployment not found for reliability check"
      local release_dir
      release_dir="$(readlink "$LINUX_CURRENT_LINK")"
      local python_bin="${release_dir}/venv/bin/python"
      local db_probe="${REPO_ROOT}/scripts/prod/lib/db_probe.py"
      require_file "$db_probe"
      local reliability_report=""
      local reliability_attempt=1
      local reliability_retries=15
      local reliability_status=0
      while [[ "$reliability_attempt" -le "$reliability_retries" ]]; do
        if reliability_report="$(
          linux_run_release_command \
            "${release_dir}/backend" \
            "cd ${release_dir}/backend && ${python_bin} reliability runtime check" \
            "$(printf '%q' "$python_bin") - --mode smoke" \
            <"$db_probe"
        )"; then
          reliability_status=0
          break
        else
          reliability_status=$?
        fi
        if [[ "$reliability_status" -ne 75 ]]; then
          die "Smoke: reliability runtime check failed (${reliability_report:-no output})"
        fi
        reliability_attempt=$((reliability_attempt + 1))
        if [[ "$reliability_attempt" -le "$reliability_retries" ]]; then
          sleep 2
        fi
      done
      if [[ "$reliability_status" -ne 0 ]]; then
        die "Smoke: reliability runtime check did not become ready (${reliability_report:-no output})"
      fi
      log "Smoke: reliability runtime OK ${reliability_report}"
    fi
  } || rc=$?

  cleanup_runtime_dir "$runtime_dir"
  return "$rc"
}

linux_rollback() (
  set -e
  local config_path="$1"
  config_snapshot=""
  snapshot_taken="false"
  switched="false"
  trap '
    rc=$?
    set +e
    if [[ "$rc" -ne 0 && "$DRY_RUN" != "true" && "$switched" != "true" && "$snapshot_taken" == "true" ]]; then
      linux_restore_active_config "${config_snapshot:-}" || true
    fi
    cleanup_temp_dir "${config_snapshot:-}" || true
    linux_release_deploy_lock || true
    exit "$rc"
  ' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP

  [[ -L "$LINUX_CURRENT_LINK" ]] || die "Current linux deployment not found."
  [[ -L "$LINUX_PREVIOUS_LINK" ]] || die "Previous linux deployment not found."
  linux_preflight "$config_path" "true"
  confirm_or_die "Rollback linux deployment to the previous release? (DB will NOT be downgraded)"
  linux_acquire_deploy_lock

  local current_target previous_target
  current_target="$(readlink "$LINUX_CURRENT_LINK")"
  previous_target="$(readlink "$LINUX_PREVIOUS_LINK")"
  linux_identity_preflight "$previous_target" "$config_path"
  if [[ "$DRY_RUN" != "true" ]]; then
    config_snapshot="$(make_temp_dir_in_parent_dir "$(runtime_parent_dir)" "riskhub-linux-snapshot")"
    linux_snapshot_active_config "$config_snapshot"
    snapshot_taken="true"
  fi
  # Re-render runtime config, systemd units, and nginx site before flipping links
  # so a rollback also reverts runtime/unit/nginx configuration cleanly.
  # shellcheck disable=SC2153 # RUNTIME_DIR is a sourced global from deploy/lib/common.sh.
  linux_render_runtime_files "$config_path" "$RUNTIME_DIR"
  run_privileged ln -sfn "$previous_target" "$LINUX_CURRENT_LINK"
  run_privileged ln -sfn "$current_target" "$LINUX_PREVIOUS_LINK"
  switched="true"
  linux_reload_services
  linux_smoke "$config_path"
)
