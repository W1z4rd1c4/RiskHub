#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"

VERSION=""
OUTPUT_DIR="${REPO_ROOT}/dist/releases"

usage() {
  cat <<EOF
Usage: scripts/release/build_linux_bundle.sh --version VERSION [options]

Builds the RiskHub linux release bundle for the non-Docker production target.

Options:
  --version VERSION      Release version embedded in the bundle manifest
  --output-dir PATH      Directory for the resulting tar.gz (default: ${OUTPUT_DIR})
  -h, --help             Show this help text
EOF
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:-}"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage
      die "Unknown argument: $1"
      ;;
  esac
done

[[ -n "$VERSION" ]] || {
  usage
  die "Missing --version"
}

[[ "$(uname -s)" == "Linux" ]] || die "Build the linux release bundle on Linux so the wheelhouse matches the deployment target."

require_cmd python3
require_cmd tar
require_cmd npm

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/riskhub-linux-bundle.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

STAGE_ROOT="${TMP_ROOT}/riskhub-linux-${VERSION}"
BACKEND_STAGE="${STAGE_ROOT}/backend"
BACKEND_DB_STAGE="${STAGE_ROOT}/backend_db"
FRONTEND_STAGE="${STAGE_ROOT}/frontend"
DEPLOY_STAGE="${STAGE_ROOT}/deploy"
mkdir -p "${BACKEND_STAGE}" "${BACKEND_STAGE}/wheels" "${BACKEND_DB_STAGE}/scripts" "${FRONTEND_STAGE}" "${DEPLOY_STAGE}/lib" "${DEPLOY_STAGE}/templates"

printf 'Building frontend dist for release %s\n' "$VERSION"
(
  cd "${REPO_ROOT}/frontend"
  npm ci
  npm run build
)

printf 'Downloading backend wheelhouse for release %s\n' "$VERSION"
python3 -m pip download \
  --only-binary=:all: \
  --dest "${BACKEND_STAGE}/wheels" \
  -c "${REPO_ROOT}/backend/requirements-dev-constraints.txt" \
  -r "${REPO_ROOT}/backend/requirements-db.txt"

cp -R "${REPO_ROOT}/backend/app" "${BACKEND_STAGE}/app"
cp -R "${REPO_ROOT}/backend/alembic" "${BACKEND_STAGE}/alembic"
cp "${REPO_ROOT}/backend/alembic.ini" "${BACKEND_STAGE}/alembic.ini"
cp "${REPO_ROOT}/backend/requirements-runtime.txt" "${BACKEND_STAGE}/requirements-runtime.txt"
cp "${REPO_ROOT}/backend/requirements-dev-constraints.txt" "${BACKEND_STAGE}/requirements-constraints.txt"

cp "${REPO_ROOT}/backend/scripts/__init__.py" "${BACKEND_DB_STAGE}/scripts/__init__.py"
cp "${REPO_ROOT}/backend/scripts/seed_roles_permissions.py" "${BACKEND_DB_STAGE}/scripts/seed_roles_permissions.py"
cp "${REPO_ROOT}/backend/scripts/seed_departments.py" "${BACKEND_DB_STAGE}/scripts/seed_departments.py"
cp "${REPO_ROOT}/backend/scripts/bootstrap_sso_user.py" "${BACKEND_DB_STAGE}/scripts/bootstrap_sso_user.py"
cp "${REPO_ROOT}/backend/scripts/bootstrap_local_users.py" "${BACKEND_DB_STAGE}/scripts/bootstrap_local_users.py"
cp "${REPO_ROOT}/backend/scripts/identity_preflight.py" "${BACKEND_DB_STAGE}/scripts/identity_preflight.py"
cp "${REPO_ROOT}/backend/scripts/identity_restore.py" "${BACKEND_DB_STAGE}/scripts/identity_restore.py"
cp "${REPO_ROOT}/backend/scripts/identity_installation.py" "${BACKEND_DB_STAGE}/scripts/identity_installation.py"
cp "${REPO_ROOT}/backend/scripts/local_recovery.py" "${BACKEND_DB_STAGE}/scripts/local_recovery.py"
cp "${REPO_ROOT}/backend/scripts/local_auth_keys.py" "${BACKEND_DB_STAGE}/scripts/local_auth_keys.py"
cp "${REPO_ROOT}/backend/scripts/revoke_refresh_sessions.py" "${BACKEND_DB_STAGE}/scripts/revoke_refresh_sessions.py"
python3 - <<'PY' "${REPO_ROOT}/backend/requirements-db.txt" "${BACKEND_DB_STAGE}/requirements-db.txt"
from pathlib import Path
import sys

source = Path(sys.argv[1]).read_text(encoding="utf-8")
target = Path(sys.argv[2])
rewritten = source.replace("-r requirements-runtime.txt", "-r ../backend/requirements-runtime.txt", 1)
target.write_text(rewritten, encoding="utf-8")
PY

find "${STAGE_ROOT}" -type d \( -name "__pycache__" -o -name ".pytest_cache" \) -prune -exec rm -rf {} +
find "${STAGE_ROOT}" -name ".DS_Store" -delete

cp -R "${REPO_ROOT}/frontend/dist" "${FRONTEND_STAGE}/dist"
cp "${REPO_ROOT}/scripts/deploy/lib/render.py" "${DEPLOY_STAGE}/lib/render.py"
cp -R "${REPO_ROOT}/scripts/deploy/templates/linux" "${DEPLOY_STAGE}/templates/linux"
cp "${REPO_ROOT}/scripts/deploy/templates/riskhub.env.example" "${DEPLOY_STAGE}/templates/riskhub.env.example"
cp "${REPO_ROOT}/scripts/deploy/templates/riskhub-native.env.example" "${DEPLOY_STAGE}/templates/riskhub-native.env.example"

python3 - <<'PY' "${STAGE_ROOT}/manifest.json" "${VERSION}" "${REPO_ROOT}" "${STAGE_ROOT}"
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

manifest_path = Path(sys.argv[1])
version = sys.argv[2]
repo_root = Path(sys.argv[3])
stage_root = Path(sys.argv[4])

def git_value(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo_root), *args], text=True).strip()

files = {}
for path in sorted(stage_root.rglob("*")):
    if path.is_symlink() or not (path.is_dir() or path.is_file()):
        raise SystemExit(f"Unsupported release bundle entry: {path}")
    if not path.is_file():
        continue
    relative = path.relative_to(stage_root).as_posix()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    files[relative] = {"sha256": digest.hexdigest(), "size": path.stat().st_size}

payload = {
    "schema_version": 1,
    "version": version,
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "git_commit": git_value("rev-parse", "HEAD"),
    "git_ref": git_value("rev-parse", "--abbrev-ref", "HEAD"),
    "bundle_root": f"riskhub-linux-{version}",
    "files": files,
}
manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY

mkdir -p "${OUTPUT_DIR}"
ARCHIVE_PATH="${OUTPUT_DIR}/riskhub-linux-${VERSION}.tar.gz"
tar -czf "${ARCHIVE_PATH}" -C "${TMP_ROOT}" "riskhub-linux-${VERSION}"
printf 'Built %s\n' "${ARCHIVE_PATH}"
