#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=scripts/prod/lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=scripts/prod/lib/preflight.sh
source "${SCRIPT_DIR}/lib/preflight.sh"

frontend_image=""
previous_image=""

usage() {
  cat <<EOF
Usage: scripts/prod/install_frontend.sh --frontend-env PATH --frontend-image IMAGE [options]

Installs the frontend nginx container that serves the SPA and proxies /api to backend via docker alias 'backend'.

Options:
  --frontend-env PATH       Path to frontend.env (reads FRONTEND_HOST_PORT)
  --frontend-image IMAGE    Frontend image ref (e.g. riskhub-frontend:1.0.0)
  --previous-image IMAGE    Optional label value recorded for rollback (com.riskhub.previous_image)
  --dry-run                 Print commands without executing
  --yes                     Non-interactive confirmation
  --verbose                 More logging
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
    --frontend-image)
      frontend_image="${2:-}"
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

if [[ -z "$FRONTEND_ENV" ]]; then
  die "Missing --frontend-env"
fi

# Replacement flows (upgrade/rollback) can legitimately see the frontend host port in use.
allow_port_in_use="false"
if [[ -n "$previous_image" ]] && container_exists "$FRONTEND_CONTAINER"; then
  allow_port_in_use="true"
fi
preflight_frontend_env "$FRONTEND_ENV" "$allow_port_in_use"

if [[ -z "$frontend_image" ]]; then
  die "Missing --frontend-image"
fi

network_subnet="$(envfile_get "$FRONTEND_ENV" "DOCKER_NETWORK_SUBNET" || true)"
ensure_network "$NETWORK_NAME" "$network_subnet"

frontend_static_ip="$(envfile_get "$FRONTEND_ENV" "FRONTEND_STATIC_IP" || true)"
if [[ -z "$frontend_static_ip" && -n "$network_subnet" ]]; then
  frontend_static_ip="$(python3 - <<'PY' "$network_subnet"
import ipaddress
import sys

network = ipaddress.ip_network(sys.argv[1], strict=False)
if network.num_addresses < 8:
    raise SystemExit("DOCKER_NETWORK_SUBNET is too small for managed Docker containers")
print(network.broadcast_address - 1)
PY
)"
fi

server_name="$(envfile_get "$FRONTEND_ENV" "SERVER_NAME" || true)"
host_port="$(envfile_get "$FRONTEND_ENV" "FRONTEND_HOST_PORT" || true)"
container_port="$(envfile_get "$FRONTEND_ENV" "FRONTEND_CONTAINER_PORT" || true)"
if [[ -z "$container_port" ]]; then
  container_port="80"
fi

rm_container_if_exists "$FRONTEND_CONTAINER"

label_args=(
  --label "com.riskhub.managed_by=scripts/prod"
  --label "com.riskhub.role=frontend"
)
if [[ -n "$previous_image" ]]; then
  label_args+=(--label "com.riskhub.previous_image=${previous_image}")
fi

static_ip_args=()
if [[ -n "$frontend_static_ip" ]]; then
  if [[ "$frontend_static_ip" == *:* ]]; then
    static_ip_args=(--ip6 "$frontend_static_ip")
  else
    static_ip_args=(--ip "$frontend_static_ip")
  fi
fi

log "Installing frontend container: $FRONTEND_CONTAINER (host_port=$host_port container_port=$container_port ip=${frontend_static_ip:-dynamic})"
run docker run -d \
  --name "$FRONTEND_CONTAINER" \
  --restart unless-stopped \
  --security-opt no-new-privileges \
  --cap-drop ALL \
  --cap-add NET_BIND_SERVICE \
  --read-only \
  --tmpfs /var/cache/nginx:rw,noexec,nosuid,nodev,uid=1001,gid=1001,mode=0755,size=64m \
  --tmpfs /var/run:rw,noexec,nosuid,nodev,uid=1001,gid=1001,mode=0755,size=16m \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m \
  --pids-limit 128 \
  --memory "${RISKHUB_FRONTEND_MEMORY_LIMIT:-512m}" \
  --log-driver json-file \
  --log-opt max-size=20m \
  --log-opt max-file=5 \
  --env "RISKHUB_SERVER_NAME=${server_name}" \
  "${label_args[@]}" \
  --network "$NETWORK_NAME" \
  ${static_ip_args[@]+"${static_ip_args[@]}"} \
  -p "${host_port}:${container_port}" \
  "$frontend_image"

log "Frontend install: OK"
