# scripts/deploy/templates/linux

## Purpose

Linux-target service and nginx templates rendered by `./scripts/deploy.sh --target linux`.

## Contents

- `nginx-full.conf.tmpl`
- `nginx-site.conf.tmpl`
- `riskhub-backend.service.tmpl`
- `riskhub-redis.service.tmpl`
- `riskhub-scheduler.service.tmpl`

## Notes

`scripts/deploy/lib/render.py` substitutes paths and unit names into these templates
only when they use letters, digits and `. _ / + @ : -`; anything else (`%`, whitespace,
quotes, `$`, backslash, backtick, shell metacharacters, control characters) is refused
with an error naming the option (`--secret-dir`, `--current-link`, `--runtime-dir`,
`--redis-service`, `--release-root`), because systemd expands `%` specifiers and splits
on whitespace, and the redis unit's `ExecStartPre` shell reads the password file path
unquoted.

Keep this README updated when responsibilities or structure in this folder change.

