#!/bin/sh
set -eu

if [ "$(id -u)" = "0" ]; then
  echo "RiskHub refuses to start as root. Use the image's default user." >&2
  exit 1
fi

# Never change ownership of operator mounts from an application container.
# A permission check alone can succeed on a read-only Docker mount.
if ! mkdir -p /app/logs || ! probe="$(mktemp /app/logs/.write-test.XXXXXX)"; then
  echo "Prepare /app/logs for writes by UID/GID 10001 before starting RiskHub." >&2
  exit 1
fi
rm -f "$probe"
for log in /app/logs/app.json.log /app/logs/audit.json.log; do
  if [ ! -L "$log" ]; then
    [ -e "$log" ] || continue
    [ -f "$log" ] && [ -w "$log" ] && continue
  fi
  echo "Expected a writable regular log file for UID/GID 10001 at $log." >&2
  exit 1
done

exec "$@"
