#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=scripts/prod/lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<EOF
Usage: scripts/prod/verify_runtime.sh [options]

Read-only diagnostics for Phase 500 deployments.

Options:
  --verbose   More logging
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

log "Containers:"
run docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}' | grep -E "(${REDIS_CONTAINER}|${BACKEND_CONTAINER}|${SCHEDULER_CONTAINER}|${FRONTEND_CONTAINER})" || true

log "Network attachment (riskhub-network):"
run docker network inspect "$NETWORK_NAME" --format '{{json .Containers}}' || true

log "Images (current):"
for c in "$REDIS_CONTAINER" "$BACKEND_CONTAINER" "$SCHEDULER_CONTAINER" "$FRONTEND_CONTAINER"; do
  if container_exists "$c"; then
    img="$(container_image "$c")"
    prev="$(container_label "$c" "com.riskhub.previous_image")"
    log "  $c image=$img previous_image=${prev:-}"
  fi
done

if container_exists "$BACKEND_CONTAINER"; then
  db_probe_script="${SCRIPT_DIR}/lib/db_probe.py"
  require_file "$db_probe_script"
  log "Reliability runtime:"
  run docker exec -i --user riskhub "$BACKEND_CONTAINER" python - --mode verify <"$db_probe_script"
fi
