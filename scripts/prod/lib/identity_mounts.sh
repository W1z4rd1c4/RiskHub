#!/usr/bin/env bash

# Mount only files selected by the validated profile; unused operator files stay on the host.
identity_secret_mounts() {
  local backend_env="$1" renderer paths path
  renderer="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../deploy/lib" && pwd)/render.py"
  paths="$(python3 "$renderer" secret-mount-paths --config "$backend_env")" || return 1
  SECRET_MOUNT_ARGS=()
  while IFS= read -r path; do
    if [[ -n "$path" ]]; then
      SECRET_MOUNT_ARGS+=(-v "${path}:${path}:ro")
    fi
  done <<<"$paths"
}

# Atomic replacement of a password file can leave a running container bound
# to its old inode. Compare digests without sending the host password into an
# existing container. redis-cli can exit 0 with AUTH failed on stderr and PONG
# on stdout when Redis has authentication disabled, so require a clean reply.
redis_password_ready() {
  local container="$1" credential="$2" expected mounted
  [[ -f "$credential" && ! -L "$credential" ]] || return 1
  expected="$(sha256sum < "$credential")" || return 1
  # shellcheck disable=SC2016
  mounted="$(docker exec "$container" sh -ec '
    file="${RISKHUB_REDIS_PASSWORD_FILE:-/etc/riskhub/secrets/redis_password}"
    REDISCLI_AUTH="$(tr -d "\r\n" < "$file")"
    [ -n "$REDISCLI_AUTH" ]
    export REDISCLI_AUTH
    reply="$(redis-cli --raw PING 2>&1)"
    [ "$reply" = PONG ]
    sha256sum < "$file"
  ' 2>/dev/null)" || return 1
  [[ "${expected%% *}" == "${mounted%% *}" ]]
}
