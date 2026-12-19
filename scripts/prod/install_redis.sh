#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=scripts/prod/lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=scripts/prod/lib/preflight.sh
source "${SCRIPT_DIR}/lib/preflight.sh"

replace=false
redis_image=""

usage() {
  cat <<EOF
Usage: scripts/prod/install_redis.sh --backend-env PATH --redis-image IMAGE [options]

Installs/ensures the Phase 500 Redis container (required for production mode).

Options:
  --backend-env PATH   Path to backend.env (validates the rendered runtime contract)
  --redis-image IMAGE  Redis wrapper image ref (for example ghcr.io/<owner>/riskhub-redis:v1.2.3)
  --replace            Force recreate container even if it exists
  --dry-run            Print commands without executing
  --yes                Non-interactive confirmation
  --verbose            More logging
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
    --redis-image)
      redis_image="${2:-}"
      shift 2
      ;;
    --replace)
      replace=true
      shift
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
if [[ -z "$redis_image" ]]; then
  die "Missing --redis-image"
fi

network_subnet="$(envfile_get "$BACKEND_ENV" "DOCKER_NETWORK_SUBNET" || true)"
ensure_network "$NETWORK_NAME" "$network_subnet"
ensure_volume "$REDIS_DATA_VOLUME"
require_dir "$SECRET_DIR"
require_file "${SECRET_DIR}/redis_password"

wait_for_redis() {
  [[ "$DRY_RUN" != "true" ]] || return 0
  for _ in {1..30}; do
    if redis_password_ready "$REDIS_CONTAINER" "${SECRET_DIR}/redis_password"; then
      log "Redis install: OK"
      return 0
    fi
    sleep 1
  done
  die "Redis failed its authenticated readiness check before migrations"
}

if container_exists "$REDIS_CONTAINER"; then
  if [[ "$replace" != "true" ]]; then
    log "Checking existing Redis container: $REDIS_CONTAINER"
    wait_for_redis
    exit 0
  fi
  rm_container_if_exists "$REDIS_CONTAINER"
fi

log "Installing redis container: $REDIS_CONTAINER"
run_redacted \
  "docker run -d --name $REDIS_CONTAINER -e RISKHUB_REDIS_PASSWORD_FILE=${SECRET_DIR}/redis_password ... $redis_image" \
  docker run -d \
  --name "$REDIS_CONTAINER" \
  --restart unless-stopped \
  --security-opt no-new-privileges \
  --cap-drop ALL \
  --read-only \
  --tmpfs /run/riskhub:rw,noexec,nosuid,nodev,uid=10001,gid=10001,mode=0700,size=16m \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m \
  --pids-limit 128 \
  --memory "${RISKHUB_REDIS_MEMORY_LIMIT:-512m}" \
  --log-driver json-file \
  --log-opt max-size=20m \
  --log-opt max-file=5 \
  --label com.riskhub.managed_by=scripts/prod \
  --label com.riskhub.role=redis \
  --network "$NETWORK_NAME" \
  --network-alias redis \
  -e "RISKHUB_REDIS_PASSWORD_FILE=${SECRET_DIR}/redis_password" \
  -v "${SECRET_DIR}/redis_password:${SECRET_DIR}/redis_password:ro" \
  -v "${REDIS_DATA_VOLUME}:/data" \
  "$redis_image"

wait_for_redis
