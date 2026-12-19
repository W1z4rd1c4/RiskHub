#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=scripts/prod/lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=scripts/prod/lib/preflight.sh
source "${SCRIPT_DIR}/lib/preflight.sh"

instance="api" # api|scheduler
backend_image=""
workers=""
publish_backend=""
previous_image=""

usage() {
  cat <<EOF
Usage: scripts/prod/install_backend.sh --backend-env PATH --backend-image IMAGE [options]

Installs backend containers:
- api:        $BACKEND_CONTAINER (network alias: backend, ENABLE_SCHEDULER=false)
- scheduler:  $SCHEDULER_CONTAINER (ENABLE_SCHEDULER=true, workers forced to 1)

Options:
  --backend-env PATH         Path to backend.env
  --backend-image IMAGE      Backend image ref (e.g. riskhub-backend:1.0.0)
  --instance api|scheduler   Which backend instance to install (default: api)
  --workers N                API worker count (default: 4). Ignored for scheduler (forced to 1)
  --publish-backend SPEC     Optional host publish for API only (e.g. 127.0.0.1:8000:8000)
  --previous-image IMAGE     Optional label value recorded for rollback (com.riskhub.previous_image)
  --dry-run                  Print commands without executing
  --yes                      Non-interactive confirmation
  --verbose                  More logging
EOF
}

parse_common_flags "$@"
if [[ ${#REMAINING_ARGS[@]} -gt 0 ]]; then
  set -- "${REMAINING_ARGS[@]}"
else
  set --
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backend-image)
      backend_image="${2:-}"
      shift 2
      ;;
    --instance)
      instance="${2:-}"
      shift 2
      ;;
    --workers)
      workers="${2:-}"
      shift 2
      ;;
    --publish-backend)
      publish_backend="${2:-}"
      shift 2
      ;;
    --previous-image)
      previous_image="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "Unknown argument: $1 (use --help)"
      ;;
  esac
done

docker_require_running

if [[ -z "$BACKEND_ENV" ]]; then
  die "Missing --backend-env"
fi
preflight_backend_env "$BACKEND_ENV"
identity_secret_mounts "$BACKEND_ENV"
if [[ "$DRY_RUN" != "true" ]]; then
  require_file "$(envfile_get "$BACKEND_ENV" "REDIS_URL_FILE")"
fi

if [[ -z "$backend_image" ]]; then
  die "Missing --backend-image"
fi

if [[ "$instance" != "api" && "$instance" != "scheduler" ]]; then
  die "Invalid --instance (expected api|scheduler)"
fi

network_subnet="$(envfile_get "$BACKEND_ENV" "DOCKER_NETWORK_SUBNET" || true)"
ensure_network "$NETWORK_NAME" "$network_subnet"
ensure_volume "$BACKEND_LOGS_VOLUME"
require_dir "$SECRET_DIR"
require_dir "$RUNTIME_DIR"

container_name="$BACKEND_CONTAINER"
network_alias_args=(--network "$NETWORK_NAME")
enable_scheduler="false"
role_label="backend-api"

if [[ "$instance" == "scheduler" ]]; then
  container_name="$SCHEDULER_CONTAINER"
  enable_scheduler="true"
  role_label="backend-scheduler"
  # Force single worker for scheduler safety.
  workers="1"
  if [[ -n "$publish_backend" ]]; then
    die "--publish-backend is not supported for scheduler instance"
  fi
else
  # API instance
  if [[ -z "$workers" ]]; then
    workers="$(envfile_get "$BACKEND_ENV" "API_WORKERS" || true)"
  fi
  if [[ -z "$workers" ]]; then
    workers="4"
  fi
  network_alias_args+=(--network-alias backend)
fi

if ! [[ "$workers" =~ ^[1-9][0-9]*$ ]]; then
  die "Invalid --workers (must be a positive integer without leading zeros)"
fi
if [[ "$instance" == "scheduler" && "$workers" != "1" ]]; then
  die "Scheduler instance must run with --workers 1"
fi

memory_limit="${RISKHUB_BACKEND_MEMORY_LIMIT:-4g}"
if [[ "$instance" == "scheduler" ]]; then
  memory_limit="${RISKHUB_SCHEDULER_MEMORY_LIMIT:-1g}"
  default_pids_limit=128
else
  default_pids_limit=$(( 10#$workers * 96 ))
  if (( default_pids_limit < 512 )); then
    default_pids_limit=512
  fi
fi
pids_limit="${RISKHUB_BACKEND_PIDS_LIMIT:-$default_pids_limit}"
if ! [[ "$pids_limit" =~ ^[1-9][0-9]*$ ]] || (( 10#$pids_limit < 64 )); then
  die "Invalid RISKHUB_BACKEND_PIDS_LIMIT (must be an integer >= 64 without leading zeros)"
fi

rm_container_if_exists "$container_name"

publish_args=()
if [[ -n "$publish_backend" ]]; then
  publish_args=(-p "$publish_backend")
fi

label_args=(
  --label "com.riskhub.managed_by=scripts/prod"
  --label "com.riskhub.role=${role_label}"
)
if [[ -n "$previous_image" ]]; then
  label_args+=(--label "com.riskhub.previous_image=${previous_image}")
fi

log "Installing backend container: $container_name (instance=$instance workers=$workers scheduler=$enable_scheduler pids_limit=$pids_limit)"

docker_run_args=(
  docker run --platform linux/amd64 -d
  --name "$container_name"
  --restart unless-stopped
  --security-opt no-new-privileges
  --cap-drop ALL
  --read-only
  --tmpfs "/tmp:rw,noexec,nosuid,nodev,size=128m"
  --pids-limit "$pids_limit"
  --memory "$memory_limit"
  --log-driver json-file
  --log-opt max-size=50m
  --log-opt max-file=5
  --add-host host.docker.internal:host-gateway
  "${label_args[@]}"
  "${network_alias_args[@]}"
)
if [[ ${#publish_args[@]} -gt 0 ]]; then
  docker_run_args+=("${publish_args[@]}")
fi
docker_run_args+=(
  -v "${BACKEND_LOGS_VOLUME}:/app/logs"
  "${SECRET_MOUNT_ARGS[@]}"
  -v "${RUNTIME_DIR}:${RUNTIME_DIR}:ro"
  --env-file "$BACKEND_ENV"
  -e "ENABLE_SCHEDULER=${enable_scheduler}"
  "$backend_image"
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers "$workers"
)

run_redacted \
  "docker run --platform linux/amd64 -d --name $container_name ... --env-file $BACKEND_ENV -e ENABLE_SCHEDULER=$enable_scheduler $backend_image uvicorn ... --workers $workers" \
  "${docker_run_args[@]}"

log "Backend install: OK ($container_name)"
