#!/usr/bin/env bash
set -euo pipefail

# Env-file helpers

envfile_get() {
  local file="$1"
  local key="$2"
  local line
  line="$(grep -E "^[[:space:]]*${key}=" "$file" 2>/dev/null | tail -n 1 || true)"
  if [[ -z "$line" ]]; then
    return 1
  fi
  printf '%s' "${line#*=}"
}

envfile_require_nonempty() {
  local file="$1"
  local key="$2"
  local value
  value="$(envfile_get "$file" "$key" || true)"
  if [[ -z "$value" ]]; then
    die "Missing required env var '$key' in $file"
  fi
}

envfile_require_exact() {
  local file="$1"
  local key="$2"
  local expected="$3"
  local value
  value="$(envfile_get "$file" "$key" || true)"
  if [[ "$value" != "$expected" ]]; then
    die "Expected $key=$expected in $file"
  fi
}

envfile_require_min_len() {
  local file="$1"
  local key="$2"
  local min_len="$3"
  local value
  value="$(envfile_get "$file" "$key" || true)"
  if [[ ${#value} -lt "$min_len" ]]; then
    die "Expected $key length >= $min_len in $file"
  fi
}

envfile_require_absent() {
  local file="$1"
  local key="$2"
  if grep -qE "^[[:space:]]*${key}=" "$file"; then
    die "Raw secret env var '$key' must not be present in $file"
  fi
}

envfile_require_not_contains() {
  local file="$1"
  local key="$2"
  local needle="$3"
  local value
  value="$(envfile_get "$file" "$key" || true)"
  if [[ "$value" == *"$needle"* ]]; then
    die "Invalid $key in $file (must not contain '$needle')"
  fi
}

port_in_use() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "(:|\\])${port}$"
    return $?
  fi
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -q ":${port} "
    return $?
  fi
  return 2
}

preflight_backend_env() {
  local backend_env="$1"
  require_file "$backend_env"
  require_dir "$SECRET_DIR"

  local renderer warnings warning
  renderer="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../deploy/lib" && pwd)/render.py"
  if ! warnings="$(python3 "$renderer" preflight-env --config "$backend_env" --secret-dir "$SECRET_DIR")"; then
    die "Production backend preflight validation failed"
  fi
  if [[ -n "$warnings" ]]; then
    while IFS= read -r warning; do
      [[ -n "$warning" ]] && warn "$warning"
    done <<< "$warnings"
  fi
}

preflight_frontend_env() {
  local frontend_env="$1"
  local allow_port_in_use="${2:-false}" # true|false
  require_file "$frontend_env"

  # Reject names that nginx cannot use before replacing the running container.
  local server_name
  server_name="$(envfile_get "$frontend_env" "SERVER_NAME" || true)"
  if [[ -n "$server_name" ]]; then
    if [[ "$server_name" == *:* ]]; then
      [[ "$server_name" == *:*:* && "$server_name" =~ ^[0-9a-fA-F:]+$ ]] ||
        die "SERVER_NAME must be a hostname or IP address without a port"
    elif [[ ! "$server_name" =~ ^[a-zA-Z0-9-][a-zA-Z0-9.-]*$ || "$server_name" == *..* ]]; then
      die "SERVER_NAME must be an explicit hostname or IP address"
    fi
  fi

  envfile_require_nonempty "$frontend_env" "FRONTEND_HOST_PORT"
  local host_port
  host_port="$(envfile_get "$frontend_env" "FRONTEND_HOST_PORT" || true)"
  if ! [[ "$host_port" =~ ^[0-9]+$ ]]; then
    die "FRONTEND_HOST_PORT must be numeric in $frontend_env"
  fi
  if (( host_port < 1 || host_port > 65535 )); then
    die "FRONTEND_HOST_PORT must be between 1 and 65535 in $frontend_env"
  fi

  local container_port
  container_port="$(envfile_get "$frontend_env" "FRONTEND_CONTAINER_PORT" || true)"
  if [[ -n "$container_port" ]]; then
    if ! [[ "$container_port" =~ ^[0-9]+$ ]]; then
      die "FRONTEND_CONTAINER_PORT must be numeric in $frontend_env"
    fi
    if (( container_port < 1 || container_port > 65535 )); then
      die "FRONTEND_CONTAINER_PORT must be between 1 and 65535 in $frontend_env"
    fi
  fi

  local in_use_rc=0
  if port_in_use "$host_port"; then
    if [[ "$allow_port_in_use" == "true" ]]; then
      warn "FRONTEND_HOST_PORT=$host_port is already in use; continuing because replacement mode is enabled."
    else
      die "FRONTEND_HOST_PORT=$host_port appears to be in use on this host."
    fi
  else
    in_use_rc=$?
    if [[ "$in_use_rc" -eq 2 ]]; then
      warn "Could not determine whether port $host_port is in use (no ss/lsof)."
    fi
  fi
}

preflight_docker_network_contract() {
  local backend_env="$1"
  local frontend_env="$2"
  local backend_subnet frontend_subnet expected_subnet
  backend_subnet="$(envfile_get "$backend_env" "DOCKER_NETWORK_SUBNET" || true)"
  frontend_subnet="$(envfile_get "$frontend_env" "DOCKER_NETWORK_SUBNET" || true)"

  if [[ -z "$backend_subnet" && -z "$frontend_subnet" ]]; then
    return 0
  fi
  if [[ -z "$backend_subnet" || -z "$frontend_subnet" ]]; then
    die "Docker runtime env contract is incomplete: DOCKER_NETWORK_SUBNET must be present in both backend.env and frontend.env."
  fi
  if [[ "$backend_subnet" != "$frontend_subnet" ]]; then
    die "Docker runtime env contract mismatch: backend.env DOCKER_NETWORK_SUBNET ($backend_subnet) does not match frontend.env ($frontend_subnet)."
  fi

  expected_subnet="$backend_subnet"
  if ! docker_network_exists "$NETWORK_NAME"; then
    return 0
  fi

  local existing_subnets
  existing_subnets="$(docker_network_subnets "$NETWORK_NAME")"
  if [[ -z "$existing_subnets" ]]; then
    die "Existing docker network '$NETWORK_NAME' has no inspectable subnet. Recreate the network before deploy."
  fi
  if ! printf '%s\n' "$existing_subnets" | grep -Fxq "$expected_subnet"; then
    die "Existing docker network '$NETWORK_NAME' uses subnet(s) [$existing_subnets], expected '$expected_subnet'. Recreate the network or update DOCKER_NETWORK_SUBNET."
  fi
}

preflight_check_db_connectivity() {
  local backend_env="$1"
  local backend_image="$2"

  require_file "$backend_env"
  if [[ -z "$backend_image" ]]; then
    die "DB check requested but no backend DB image provided (--backend-db-image)."
  fi

  identity_secret_mounts "$backend_env"
  log "Checking external PostgreSQL connectivity (SELECT 1)..."
  run docker run --platform linux/amd64 --rm -i \
    --add-host host.docker.internal:host-gateway \
    "${SECRET_MOUNT_ARGS[@]}" \
    -v "${RUNTIME_DIR}:${RUNTIME_DIR}:ro" \
    --env-file "$backend_env" "$backend_image" python - <<'PY'
import asyncio
import os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

def resolve_setting(name: str) -> str:
    direct = os.environ.get(name)
    file_path = os.environ.get(f"{name}_FILE")
    if direct and file_path:
        raise SystemExit(f"{name} and {name}_FILE cannot both be set")
    if direct:
        return direct
    if file_path:
        with open(file_path, "r", encoding="utf-8") as handle:
            value = handle.read()
        return value.rstrip("\r\n")
    raise SystemExit(f"{name} is not set")

async def main() -> None:
    url = resolve_setting("DATABASE_URL")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    finally:
        await engine.dispose()

asyncio.run(main())
PY
  log "Database connectivity: OK"
}
