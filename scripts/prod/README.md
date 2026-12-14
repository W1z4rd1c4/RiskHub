# Production Script Internals

`scripts/prod/` is now an internal implementation layer for the public deployment CLI:

```bash
./scripts/deploy.sh <init|preflight|deploy|upgrade|status|logs|smoke|rollback> --target docker|linux
```

Admins should use [`docs/deployment/production.md`](../../docs/deployment/production.md) and `./scripts/deploy.sh`.

## Retained Internal Helpers

- Docker-target component installs for backend, frontend, redis, migrations, and bootstrap flows.
- Internal runtime contracts consumed by `./scripts/deploy.sh --target docker`.
- Maintainer diagnostics such as `verify_runtime.sh`.

## Important Contract Change

- These scripts no longer accept raw secret values in `backend.env`.
- `backend.env` must contain only non-secret settings plus file references such as:
  - `DATABASE_URL_FILE`
  - `SECRET_KEY_FILE`
  - `ENTRA_CLIENT_SECRET_FILE`
  - `REDIS_URL_FILE`
- Secret material lives outside this directory under the host-managed secret/runtime paths selected by `./scripts/deploy.sh`.

## Common Flags

Retained internal helper scripts still commonly support:

- `--backend-env /path/backend.env`
- `--frontend-env /path/frontend.env`
- `--dry-run`
- `--yes`
- `--verbose`

## Internal Notes

- Rollbacks do not downgrade the database. Use forward-fix migrations plus backups/PITR.
- Scheduler stays a dedicated backend container with `ENABLE_SCHEDULER=true` and `--workers 1`.
- Docker containers mount host secret and runtime directories instead of receiving secret values through container environment metadata.
- `smoke_test.sh` now validates reliability runtime invariants in addition to basic health:
  - `scheduler_job_runs` and `app_outbox_events` exist
  - exactly one active scheduler runtime row exists
  - dead-letter outbox count is zero

## Identity DB tasks

Release DB artifacts include the operator-only `scripts.identity_installation` module.
Fresh bootstrap initializes/verifies an empty installation before Entra users are
created. Populated unbound installations require explicit maintenance adoption;
managed upgrades stop API/scheduler writers before migrations. Follow
[identity foundations](../../docs/security/identity-foundations.md) for adoption, failure recovery and replica draining.
Native identity selection and secret mounts use the shared renderer. Bootstrap selects protected native invitations or Entra-linked users. Preflight checks each identity deployment method against its own invariants and refuses the other method's keys (ADR-019).
