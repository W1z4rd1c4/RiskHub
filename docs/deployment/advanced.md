# Deployment Advanced Notes

> **Last Updated**: 2026-09-12
> **Audience**: Maintainers / release engineering

## Internal Script Mapping

The public production surface is `./scripts/install.sh production --target docker|linux`.

The advanced/manual admin interface underneath it is `./scripts/deploy.sh`.

Internal implementation details:

- Docker executor wraps the existing `scripts/prod/*` lifecycle:
  - `preflight.sh`
  - `install_redis.sh`
  - `run_migrations.sh`
  - `bootstrap_db.sh`
  - `install_backend.sh`
  - `install_frontend.sh`
  - `smoke_test.sh`
  - `rollback.sh`
  - `status.sh`
  - `logs.sh`
  - `verify_runtime.sh`
  - runtime image for API/scheduler plus DB image for preflight, migrations, and bootstrap
- Linux executor manages:
  - release unpack under `/opt/riskhub/releases/<version>`
  - runtime `venv` plus DB-task `db-venv` creation from the bundled wheelhouse
  - nginx render + validation
  - systemd unit render + install
  - read-only identity preflight, migrations, installation binding and profile-specific bootstrap from `backend_db/`

## Release Artifacts

The release workflow publishes:

- `ghcr.io/<owner>/riskhub-backend:<version>`
- `ghcr.io/<owner>/riskhub-backend-db:<version>`
- `ghcr.io/<owner>/riskhub-frontend:<version>`
- `ghcr.io/<owner>/riskhub-redis:<version>`
- `riskhub-linux-<version>.tar.gz`

Linux bundle contents:

- `backend/` runtime lane with app source, Alembic files, and runtime requirements
- `backend_db/` DB/bootstrap lane with the retained bootstrap scripts and DB requirements
- shared offline Python wheelhouse
- `venv` and `db-venv` are created at install time from that shared wheelhouse
- frontend `dist`
- deploy templates
- manifest with version, source commit, declared root, and a SHA-256 file inventory

Builder:

```bash
scripts/release/build_linux_bundle.sh --version v1.2.3
```

The builder is Linux-only so the bundled wheelhouse matches the Linux deployment target.
Production installation additionally requires the archive SHA-256 from an
independently authenticated release channel; the archive's own manifest is not
used as its authenticity proof.

Maintainer note:

- rendered `metadata.env` is intentionally shell-sourced by deploy helpers and must remain safe to `source`, including when paths contain spaces
- `install-state.json` is the public-wrapper lifecycle state file and should stay JSON-only, additive, and safe for machine reads

## Linux Runtime Topology

- nginx serves the SPA and proxies `/api` to `127.0.0.1:8000`
- `riskhub-backend.service` runs the API on `127.0.0.1:8000`
- `riskhub-scheduler.service` runs a separate singleton app instance on `127.0.0.1:8001`
- `riskhub-redis.service` runs local Redis using the host secret file
- the runtime service lane reads from `current/backend` with `current/venv`
- DB lifecycle tasks run from `current/backend_db` with `current/db-venv`

## Identity DB tasks

Release DB artifacts include the operator-only `scripts.identity_installation` module.
Fresh bootstrap initializes/verifies an empty installation before Entra users are
created. Populated unbound installations require explicit maintenance adoption;
managed upgrades stop API/scheduler writers before migrations. Follow
[identity foundations](../security/identity-foundations.md) for adoption, failure recovery and replica draining.
Native identity selection uses the shared renderer; preserve the per-method admission checks (ADR-019).

## Native bootstrap command

The DB-task image and Linux DB-task package include `scripts.bootstrap_local_users`
for distinct initial Admin/CRO invitations. Follow the [native bootstrap operator
contract](../security/identity-bootstrap.md) for key registration, protected file
ownership, dry-run, handoff/resume, explicit reissue and abort. Recipients choose
passwords; MFA is required by default and explicit optional policy supports
password-only enrollment. Completed accounts can never be reset or have access
restored by bootstrap. The managed installer selects this bootstrap for native configuration.

## Shared identity rendering

The renderer imports the lightweight `production_contract` and native security-file
validators without importing web Settings. `--user-management entra|custom` is an
operator choice mapped to `AUTH_MODE`/`DIRECTORY_PROVIDER`; no separate persisted
provider setting exists. The candidate preflight checks bound profile/schema/hash/
key compatibility before replacing services. Native DB bootstrap runs under the
service UID and resumes persisted handoff paths; runtime diagnostics never mutate
identity state. `production_contract.IDENTITY_METHOD_CONFIG_KEYS` and
`IDENTITY_METHOD_SECRET_FILES` own each method's keys and secret files: the renderer
refuses another method's populated keys or present secret files before output, emits
only the selected method's keys, and `admit-release`/`validate-profile` apply the same
secure native profile as startup ([ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md)).
