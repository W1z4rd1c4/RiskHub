#!/bin/sh
set -eu

password_file="${RISKHUB_REDIS_PASSWORD_FILE:-/etc/riskhub/secrets/redis_password}"
case "${1:-redis-server}" in
  redis-server|--healthcheck) ;;
  *) exec "$@" ;;
esac

if [ ! -f "${password_file}" ]; then
  echo "Missing redis password file: ${password_file}" >&2
  exit 1
fi

password="$(tr -d '\r\n' < "${password_file}")"
if [ -z "${password}" ]; then
  echo "Empty redis password file: ${password_file}" >&2
  exit 1
fi

if [ "${1:-}" = "--healthcheck" ]; then
  # redis-cli can print an AUTH error and then PONG with exit code zero.
  # Keep the password out of argv and capture both streams without logging them.
  reply="$(REDISCLI_AUTH="$password" redis-cli --raw PING 2>&1)" || exit 1
  [ "$reply" = PONG ] || exit 1
  exit 0
fi

runtime_dir="/run/riskhub"
config_path="${runtime_dir}/redis.conf"
mkdir -p "${runtime_dir}"
# redis.conf splits unquoted values on whitespace and refuses stray quotes, so the
# operator-chosen password is written as a double-quoted string with \ and " escaped.
quoted_password="$(printf '%s' "${password}" | sed 's/[\\"]/\\&/g')"

umask 077
cat >"${config_path}" <<EOF
bind 0.0.0.0
port 6379
appendonly yes
dir /data
requirepass "${quoted_password}"
EOF

exec redis-server "${config_path}" \
  --maxmemory "${REDIS_MAXMEMORY:-256mb}" \
  --maxmemory-policy "${REDIS_MAXMEMORY_POLICY:-volatile-ttl}"
