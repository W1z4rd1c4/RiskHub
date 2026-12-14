# scripts/release

## Purpose

Release packaging helpers for supported production distribution artifacts.

## Contents

- `build_linux_bundle.sh`: stages the Linux release bundle with `backend/`, `backend_db/`, frontend `dist`, deploy templates, and the shared Python wheelhouse

## Notes

- The Linux bundle layout now mirrors the Wave 2 split:
  - `backend/` for the runtime lane
  - `backend_db/` for DB/bootstrap tasks
  - shared wheels used to create `venv` and `db-venv` during install
- Keep this README updated when responsibilities or structure in this folder change.

## Identity DB tasks

Release DB artifacts include the operator-only `scripts.identity_installation` module.
Fresh bootstrap initializes/verifies an empty installation before Entra users are
created. Populated unbound installations require explicit maintenance adoption;
managed upgrades stop API/scheduler writers before migrations. Follow
[identity foundations](../../docs/security/identity-foundations.md) for adoption, failure recovery and replica draining.
The shared renderer resolves `entra`/`custom` selection without importing web Settings. Entra and native are separate deployment methods (ADR-019): the renderer refuses another method's keys or secret files, and native production admission requires the complete secure profile (`render.py admit-release`). The Linux bundle ships both `riskhub.env.example` and `riskhub-native.env.example`; `deploy.sh init` requires `--user-management entra|custom` for a new installation.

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
