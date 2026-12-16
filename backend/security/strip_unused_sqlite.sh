#!/bin/sh
set -eu

# Work only with the packages installed by the pinned Python base image.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
/sbin/apk info --no-network --depends .python-rundeps > "$work/upstream"
python /tmp/strip_unused_sqlite.py < "$work/upstream" > "$work/retained"
set --
while IFS= read -r requirement; do
  set -- "$@" "$requirement"
done < "$work/retained"
test "$#" -gt 0
/sbin/apk add --no-cache --no-network --virtual .riskhub-python-rundeps "$@"
/sbin/apk del --no-network .python-rundeps
