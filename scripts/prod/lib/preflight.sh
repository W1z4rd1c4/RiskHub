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

  local renderer method
  renderer="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../deploy/lib" && pwd)/render.py"
  method="$(python3 "$renderer" identity-choice --config "$backend_env")" || die "Invalid identity deployment method in $backend_env"

  # Production hardening invariants (mirror backend/app/main.py)
  envfile_require_exact "$backend_env" "DEBUG" "false"
  envfile_require_exact "$backend_env" "MOCK_AUTH_ENABLED" "false"
  if [[ "$method" == "entra" ]]; then
    # Entra-only invariants; the native runtime must not carry these keys at all
    # (ADR-019), which validate-profile below enforces by name.
    envfile_require_exact "$backend_env" "ENTRA_JIT_PROVISIONING_ENABLED" "false"
    envfile_require_exact "$backend_env" "AUTH_SSO_ALLOW_EMAIL_LINK" "false"
  fi
  envfile_require_exact "$backend_env" "REFRESH_TOKEN_MIGRATION_GRACE" "false"
  envfile_require_exact "$backend_env" "ACCESS_TOKEN_EXPIRE_MINUTES" "30"
  envfile_require_exact "$backend_env" "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES" "15"

  envfile_require_absent "$backend_env" "SECRET_KEY"
  envfile_require_absent "$backend_env" "DATABASE_URL"
  envfile_require_absent "$backend_env" "ENTRA_CLIENT_SECRET"
  envfile_require_absent "$backend_env" "ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY"
  envfile_require_absent "$backend_env" "REDIS_PASSWORD"
  envfile_require_absent "$backend_env" "REDIS_URL"

  envfile_require_nonempty "$backend_env" "SECRET_KEY_FILE"
  envfile_require_nonempty "$backend_env" "DATABASE_URL_FILE"
  envfile_require_nonempty "$backend_env" "REDIS_URL_FILE"

  local secret_key_file database_url_file redis_url_file
  secret_key_file="$(envfile_get "$backend_env" "SECRET_KEY_FILE" || true)"
  database_url_file="$(envfile_get "$backend_env" "DATABASE_URL_FILE" || true)"
  redis_url_file="$(envfile_get "$backend_env" "REDIS_URL_FILE" || true)"
  require_file "$secret_key_file"
  require_file "$database_url_file"

  local secret_key
  secret_key="$(cat "$secret_key_file")"
  if [[ ${#secret_key} -lt 32 ]]; then
    die "Expected SECRET_KEY_FILE value length >= 32 at $secret_key_file"
  fi

  local db_url
  db_url="$(cat "$database_url_file")"
  local default_db="postgresql+asyncpg://riskhub:riskhub@db:5432/riskhub"
  if [[ "$db_url" == "$default_db" ]]; then
    die "DATABASE_URL must be explicitly configured for production (refusing default placeholder)."
  fi
  if [[ "$db_url" == *"@db:"* ]]; then
    die "DATABASE_URL appears to target compose service host 'db'. Phase 500 requires external PostgreSQL."
  fi

  envfile_require_nonempty "$backend_env" "CORS_ORIGINS"
  envfile_require_not_contains "$backend_env" "CORS_ORIGINS" "*"

  local identity_choice
  identity_choice="$(python3 "$renderer" validate-profile --config "$backend_env" --secret-dir "$SECRET_DIR")" || die "Production identity profile validation failed"
  [[ "$identity_choice" == "$method" ]] || die "Validated identity deployment method differs from $backend_env"
  if [[ "$identity_choice" == "custom" ]]; then
    envfile_require_exact "$backend_env" "LOCAL_AUTH_KEYRING_FILE" "$SECRET_DIR/local_auth_keyring"
    envfile_require_exact "$backend_env" "LOCAL_RECOVERY_APPROVERS_FILE" "$SECRET_DIR/local_recovery_approvers"
    envfile_require_exact "$backend_env" "LOCAL_SMTP_PASSWORD_FILE" "$SECRET_DIR/local_smtp_password"
  elif [[ -z "$(envfile_get "$backend_env" "ENTRA_CLIENT_CERTIFICATE_THUMBPRINT" || true)" ]]; then
    warn "Production is using Entra client-secret mode; certificate mode is preferred unless explicitly waived."
  elif [[ -n "$(envfile_get "$backend_env" "ENTRA_CLIENT_SECRET_FILE" || true)" ]]; then
    warn "Both Entra credential references are configured; certificate mode is active."
  fi

  if [[ -f "$redis_url_file" ]]; then
    # Same REDIS_URL rule as startup (backend/app/core/production_contract.py).
    python3 "$renderer" validate-redis-url --file "$redis_url_file" >/dev/null 2>&1 \
      || die "REDIS_URL_FILE at ${redis_url_file} must hold a redis:// or rediss:// URL the runtime accepts"
  else
    warn "REDIS_URL_FILE does not exist yet at ${redis_url_file}; deploy/upgrade will materialize it into the runtime directory."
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

  local frontend_static_ip network_subnet
  frontend_static_ip="$(envfile_get "$frontend_env" "FRONTEND_STATIC_IP" || true)"
  network_subnet="$(envfile_get "$frontend_env" "DOCKER_NETWORK_SUBNET" || true)"
  if [[ -n "$frontend_static_ip" ]]; then
    python3 - <<'PY' "$frontend_static_ip" "$network_subnet"
import ipaddress
import sys

try:
    addr = ipaddress.ip_address(sys.argv[1])
except ValueError as exc:
    raise SystemExit(f"Invalid FRONTEND_STATIC_IP: {exc}") from exc

if sys.argv[2]:
    network = ipaddress.ip_network(sys.argv[2], strict=False)
    gateway = network.network_address + 1 if network.num_addresses > 2 else None
    if (
        addr not in network
        or addr == network.network_address
        or addr == network.broadcast_address
        or (gateway is not None and addr == gateway)
    ):
        raise SystemExit(
            f"FRONTEND_STATIC_IP ({addr}) must be a usable non-gateway host IP within DOCKER_NETWORK_SUBNET ({network})"
        )
PY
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
    --security-opt no-new-privileges \
    --cap-drop ALL \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
    --tmpfs /app/logs:rw,noexec,nosuid,nodev,uid=10001,gid=10001,mode=0750,size=16m \
    --pids-limit 128 \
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
