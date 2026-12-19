#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=scripts/prod/lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=scripts/prod/lib/preflight.sh
source "${SCRIPT_DIR}/lib/preflight.sh"

backend_db_image=""
backend_image_alias=""
bootstrap_email=""
bootstrap_role=""
bootstrap_scope=""
bootstrap_department=""
bootstrap_external_id=""
cro_email=""
cro_scope=""
cro_external_id=""

usage() {
  cat <<EOF
Usage: scripts/prod/bootstrap_db.sh --backend-env PATH --backend-db-image IMAGE [options]

Runs RBAC/departments seeding. Omitted external IDs use exact email/UPN Graph lookup; supplied external IDs skip Graph lookup and are trusted operator assertions.

Options:
  --backend-env PATH         Path to backend.env
  --backend-db-image IMAGE   Preferred backend DB image ref (e.g. riskhub-backend-db:1.0.0)
  --backend-image IMAGE      Compatibility alias for --backend-db-image
  --email EMAIL              Override BOOTSTRAP_ADMIN_EMAIL
  --role ROLE                Override BOOTSTRAP_ADMIN_ROLE (admin|cro)
  --access-scope SCOPE       Override BOOTSTRAP_ADMIN_ACCESS_SCOPE (global|department|manager)
  --department DEPT          Optional department code or name
  --external-id ID           Optional Entra object ID for the admin pre-link
  --cro-email EMAIL          Optional override BOOTSTRAP_CRO_EMAIL (if set, CRO is bootstrapped)
  --cro-access-scope SCOPE   Optional override BOOTSTRAP_CRO_ACCESS_SCOPE (global|department|manager)
  --cro-external-id ID       Optional Entra object ID for the CRO pre-link
  --dry-run                  Print commands without executing them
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
    --backend-db-image)
      backend_db_image="${2:-}"
      shift 2
      ;;
    --backend-image)
      backend_image_alias="${2:-}"
      shift 2
      ;;
    --email)
      bootstrap_email="${2:-}"
      shift 2
      ;;
    --role)
      bootstrap_role="${2:-}"
      shift 2
      ;;
    --access-scope)
      bootstrap_scope="${2:-}"
      shift 2
      ;;
    --department)
      bootstrap_department="${2:-}"
      shift 2
      ;;
    --external-id)
      bootstrap_external_id="${2:-}"
      shift 2
      ;;
    --cro-email)
      cro_email="${2:-}"
      shift 2
      ;;
    --cro-access-scope)
      cro_scope="${2:-}"
      shift 2
      ;;
    --cro-external-id)
      cro_external_id="${2:-}"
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

if [[ -n "$backend_db_image" && -n "$backend_image_alias" && "$backend_db_image" != "$backend_image_alias" ]]; then
  die "--backend-db-image and --backend-image must match when both are provided"
fi
if [[ -z "$backend_db_image" ]]; then
  backend_db_image="$backend_image_alias"
fi

if [[ -z "$backend_db_image" ]]; then
  die "Missing --backend-db-image"
fi
require_dir "$SECRET_DIR"
require_dir "$RUNTIME_DIR"

if [[ -z "$bootstrap_email" ]]; then
  bootstrap_email="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_ADMIN_EMAIL" || true)"
fi
if [[ -z "$bootstrap_role" ]]; then
  bootstrap_role="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_ADMIN_ROLE" || true)"
fi
if [[ -z "$bootstrap_scope" ]]; then
  bootstrap_scope="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_ADMIN_ACCESS_SCOPE" || true)"
fi
if [[ -z "$bootstrap_external_id" ]]; then
  bootstrap_external_id="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_ADMIN_EXTERNAL_ID" || true)"
fi

if [[ -z "$bootstrap_email" || -z "$bootstrap_role" || -z "$bootstrap_scope" ]]; then
  die "Missing bootstrap admin config (BOOTSTRAP_ADMIN_EMAIL/ROLE/ACCESS_SCOPE) in backend env or flags."
fi

if [[ -z "$cro_email" ]]; then
  cro_email="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_CRO_EMAIL" || true)"
fi
if [[ -z "$cro_scope" ]]; then
  cro_scope="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_CRO_ACCESS_SCOPE" || true)"
fi
if [[ -z "$cro_external_id" ]]; then
  cro_external_id="$(envfile_get "$BACKEND_ENV" "BOOTSTRAP_CRO_EXTERNAL_ID" || true)"
fi

if [[ -n "$cro_email" ]]; then
  if [[ "$cro_email" != *"@"* ]]; then
    die "Invalid BOOTSTRAP_CRO_EMAIL (must be a valid email address)"
  fi
  if [[ -z "$cro_scope" ]]; then
    die "BOOTSTRAP_CRO_EMAIL is set but BOOTSTRAP_CRO_ACCESS_SCOPE is missing/empty."
  fi
  admin_email_lc="$(printf '%s' "$bootstrap_email" | tr '[:upper:]' '[:lower:]' | xargs)"
  cro_email_lc="$(printf '%s' "$cro_email" | tr '[:upper:]' '[:lower:]' | xargs)"
  if [[ -n "$admin_email_lc" && "$admin_email_lc" == "$cro_email_lc" ]]; then
    die "BOOTSTRAP_CRO_EMAIL must be different from BOOTSTRAP_ADMIN_EMAIL (got the same email for both)."
  fi
  if [[ -n "$bootstrap_external_id" && "$bootstrap_external_id" == "$cro_external_id" ]]; then
    die "BOOTSTRAP_ADMIN_EXTERNAL_ID and BOOTSTRAP_CRO_EXTERNAL_ID must be different when both are set."
  fi
else
  warn "BOOTSTRAP_CRO_EMAIL is not set; skipping CRO bootstrap."
fi

confirm_or_die "Run DB bootstrap (RBAC + departments + bootstrap privileged users) against external PostgreSQL?"

docker_common_args=(
  docker run --platform linux/amd64 --rm
  --security-opt no-new-privileges
  --cap-drop ALL
  --read-only
  --tmpfs "/tmp:rw,noexec,nosuid,nodev,size=64m"
  --tmpfs "/app/logs:rw,noexec,nosuid,nodev,uid=10001,gid=10001,mode=0750,size=16m"
  --pids-limit 128
  --add-host host.docker.internal:host-gateway
  "${SECRET_MOUNT_ARGS[@]}"
  -v "${RUNTIME_DIR}:${RUNTIME_DIR}:ro"
  --env-file "$BACKEND_ENV"
  "$backend_db_image"
)

# Empty databases can be bound during explicit installation; populated unbound
# databases must go through reviewed adopt-entra maintenance first.
log "Initializing or verifying installation identity before user bootstrap..."
run "${docker_common_args[@]}" python -m scripts.identity_installation initialize --maintenance-confirmed --source "docker-bootstrap"
run "${docker_common_args[@]}" python -m scripts.identity_installation verify

if [[ "$(envfile_get "$BACKEND_ENV" "AUTH_MODE")" == "password" ]]; then
  handoff_dir="$(dirname "$RUNTIME_DIR")/handoff"
  log "Creating or resuming protected native enrollment handoffs..."
  run docker run --platform linux/amd64 --rm \
    --security-opt no-new-privileges \
    --cap-drop ALL \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
    --tmpfs /app/logs:rw,noexec,nosuid,nodev,uid=10001,gid=10001,mode=0750,size=16m \
    --pids-limit 128 \
    --add-host host.docker.internal:host-gateway \
    --network "$NETWORK_NAME" \
    "${SECRET_MOUNT_ARGS[@]}" -v "${RUNTIME_DIR}:${RUNTIME_DIR}:ro" \
    -v "${handoff_dir}:${handoff_dir}:rw" --env-file "$BACKEND_ENV" "$backend_db_image" \
    python -m scripts.bootstrap_local_users --maintenance-confirmed install \
    --admin-email "$bootstrap_email" --cro-email "$cro_email" --handoff-dir "$handoff_dir"
  log "Native bootstrap command completed; inspect enrollment status before declaring onboarding complete."
  exit 0
fi

log "Seeding RBAC roles/permissions (canonical contract)..."
run "${docker_common_args[@]}" python -m scripts.seed_roles_permissions

log "Seeding departments..."
run "${docker_common_args[@]}" python -m scripts.seed_departments

log "Bootstrapping initial SSO user with pre-link (idempotent upsert)..."
bootstrap_args=(python -m scripts.bootstrap_sso_user --email "$bootstrap_email" --role "$bootstrap_role" --access-scope "$bootstrap_scope")
if [[ -n "$bootstrap_department" ]]; then
  bootstrap_args+=(--department "$bootstrap_department")
fi
if [[ -n "$bootstrap_external_id" ]]; then
  bootstrap_args+=(--external-id "$bootstrap_external_id")
fi
run "${docker_common_args[@]}" "${bootstrap_args[@]}"

if [[ -n "$cro_email" ]]; then
  log "Bootstrapping CRO SSO user with pre-link (idempotent upsert)..."
  cro_args=(python -m scripts.bootstrap_sso_user --email "$cro_email" --role "cro" --access-scope "$cro_scope")
  if [[ -n "$cro_external_id" ]]; then
    cro_args+=(--external-id "$cro_external_id")
  fi
  run "${docker_common_args[@]}" "${cro_args[@]}"
fi

log "DB bootstrap: OK"
