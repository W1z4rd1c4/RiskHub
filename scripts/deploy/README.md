# scripts/deploy

## Purpose

Deploy CLI implementation assets behind the supported `./scripts/deploy.sh` admin interface.

## Contents

- `lib/`: deploy argument parsing, runtime file rendering, and target executors
- `templates/`: linux nginx/systemd templates consumed by the renderer

## Notes

- Docker deploys now have a four-image contract in explicit-image mode: runtime backend, backend DB, frontend, and redis.
- Linux release installs now consume a split artifact layout: `backend/` for long-running runtime content and `backend_db/` for DB/bootstrap tasks.
- `lib/render.py` writes `backend.env` and `frontend.env` as plain env files, and `metadata.env` as a shell-safe file intended to be `source`d by internal deploy helpers.
- Keep this README updated when responsibilities or structure in this folder change.

## Identity DB tasks

Release DB artifacts include the operator-only `scripts.identity_installation` module.
Fresh bootstrap initializes/verifies an empty installation before Entra users are
created. Populated unbound installations require explicit maintenance adoption;
managed upgrades stop API/scheduler writers before migrations. Follow
[identity foundations](../../docs/security/identity-foundations.md) for adoption, failure recovery and replica draining.
The shared renderer resolves `entra`/`custom` selection without importing web Settings. Each identity deployment method renders only its own keys; another method's populated keys or secret files fail closed before output, and native admission requires the complete secure profile (ADR-019).

Candidate DB artifacts include `scripts.identity_preflight` for read-only installed
schema/profile/hash/key compatibility before replacing services. Runtime artifacts
include `python -m app.services.identity_diagnostics` (optional `--probe-mail` for
verified SMTP TLS/login without sending mail). Native secret mounts select only
needed local files and shared DB/JWT inputs; preserve unused operator-owned Entra
files on the host. See the [deployment guide](../../docs/deployment/production.md#native-installation-preparation-and-release-boundary).

## Identity backup and restore

The installed DB-task maintenance entrypoint is `python -m scripts.identity_restore`.
It provides `backup`, `verify-backup` (disposable validation DB), `restore`/`--resume`,
`review-status`, `reconcile-user`, and `verify-cutover`. Keep API/scheduler writers
stopped until the exact cutover and existing-admin recovery are verified. Managed
release compatibility requires `python -m scripts.identity_preflight --restore-contract 1`;
older releases refuse this protocol. See the
[operator procedure](https://github.com/W1z4rd1c4/RiskHub/blob/main/docs/security/identity-restore.md).
