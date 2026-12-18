# RiskHub Deployment

> **Last Updated**: 2026-12-14
> **Audience**: IT / DevOps / Platform Engineering

Back to tree: [`../DOCUMENTATION_TREE.md`](../DOCUMENTATION_TREE.md)

See [private ChatGPT and Codex installation](riskhub-plugin.md) for the optional connection, evidence and recovery procedures.

Development Docker startup is documented separately in [`docs/development/README.md`](../development/README.md). This document remains production-only.

## Production Model

RiskHub has one production deployment model with two supported targets:

- `docker`: single Linux host with Docker, external PostgreSQL, Redis container, frontend/API same-origin on one host/domain
- `linux`: Azure Linux VM or generic Linux VM without Docker, external PostgreSQL, local Redis managed by `riskhub-redis.service`, nginx + systemd

Common rules across both targets:

- External PostgreSQL is mandatory.
- Operators edit `/etc/riskhub/riskhub.env` for non-secrets and `/etc/riskhub/secrets/` for secrets.
- The public guided installer is `./scripts/install.sh production --target docker|linux`.
- `./scripts/install.sh` remains the public surface, but the lifecycle control plane now runs through `scripts/install_cli.py` and `scripts/install_lib/`.
- The admin entrypoint underneath it is `./scripts/deploy.sh`.
- The frontend serves the SPA and proxies `/api` on the same origin.
- The scheduler runs as a separate singleton runtime.
- Scheduler ownership is enforced in-app with a Postgres advisory lock and recorded in `scheduler_job_runs`.
- Post-commit side effects are dispatched from the transactional outbox table `app_outbox_events`.
- Production runs with `DEBUG=false`, `MOCK_AUTH_ENABLED=false` and exactly one identity deployment method, Microsoft Entra or native RiskHub users, chosen explicitly at install time ([ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md)). Mixed methods fail closed; native admission requires the complete secure profile.
- Public `GET /api/v1/readyz` is the machine-facing readiness probe.
- Public `GET /api/v1/health` is the diagnostic probe with dependency state for dashboards and smoke checks.

## Identity preparation

Fresh installs bind the empty database before Entra user bootstrap. Existing unbound
installations require explicit maintenance adoption before the first upgrade of the
identity schema. Follow [identity foundations](../security/identity-foundations.md)
for the report, dry-run, adoption and verification procedure. Startup only validates.
Choose the identity deployment method before the first install and follow its
guide: [Microsoft Entra](./identity-entra.md) or [native RiskHub users](./identity-native.md)
(required or optional MFA). The methods have separate templates, secret files and
validation; switching later is a governed maintenance migration, not a flag.

## Read This First

| Doc | Purpose |
|---|---|
| [production.md](./production.md) | Operator quickstart for install, upgrade, smoke, logs, and rollback |
| [identity-entra.md](./identity-entra.md) | Microsoft Entra identity deployment method: selection, config, secrets, operations |
| [identity-native.md](./identity-native.md) | Native identity deployment method: selection, secure profile, bootstrap, operations |
| [two-host-installation.md](./two-host-installation.md) | Private-network setup for separate application and PostgreSQL hosts, with optional GitHub Actions |
| [reference.md](./reference.md) | Config keys, derived values, command reference, runtime defaults |
| [advanced.md](./advanced.md) | Maintainer details, release artifacts, and internal implementation mapping |
| [releasing.md](./releasing.md) | Tagging, changelog, and GitHub Release publication flow |
| [migrations.md](./migrations.md) | Migration strategy and rollback posture |
| [security-checklist.md](./security-checklist.md) | Hardening checklist before and after go-live |
| [runbooks/README.md](./runbooks/README.md) | Focused production runbooks subordinate to the main deployment guides |

## Public Interface

```bash
./scripts/install.sh production --target docker|linux
```

Day 2 lifecycle commands:

```bash
./scripts/install.sh status --mode production --target docker|linux
./scripts/install.sh logs --mode production --target docker|linux --tail 200 --follow
./scripts/install.sh doctor --mode production --target docker|linux [--repair]
./scripts/install.sh upgrade --target docker|linux
```

Advanced/manual admin interface:

```bash
./scripts/deploy.sh <init|secrets-init|secrets-edit|secrets-check|preflight|deploy|upgrade|status|logs|smoke|rollback> --target docker|linux
```

Release inputs:

- `docker`: pull versioned GHCR images (`riskhub-backend:<version>`, `riskhub-backend-db:<version>`, `riskhub-frontend:<version>`, `riskhub-redis:<version>`)
- `linux`: deploy `riskhub-linux-<version>.tar.gz`

## Runtime Notes

- Redis is required in production.
- Prometheus scraping is opt-in: set `METRICS_ENABLED=true` to expose `/metrics` on the API runtime. HTTP request metrics are labelled by route template; `/` and `/metrics` are not recorded.
- OpenTelemetry export is disabled by default. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP HTTP collector base URL (`http://otel-collector:4318`) or its `/v1/traces` endpoint, and optionally set `OTEL_SERVICE_NAME`, to export emitted spans. The value must be an absolute `http://` or `https://` URL with a host name or bracketed IPv6 address and an optional port from 1 to 65535; it may carry `user:password@` and a query string. RiskHub appends `/v1/traces` to a base URL, ignores trailing slashes and keeps the query. Any other value, including a path that ends in another spelling of `/v1/traces` such as `/V1/TRACES`, stops startup with an error that names `OTEL_EXPORTER_OTLP_ENDPOINT` without showing its value. Put collector credentials or tokens in `OTEL_EXPORTER_OTLP_HEADERS` (for example `Authorization=Bearer%20<token>`) rather than in the URL query, because the HTTP library logs the URL path and query when it cannot reach the collector; `scripts/deploy.sh` does not render that variable into `backend.env` yet. Automatic request tracing requires explicit instrumentation (FastAPI's built-in request telemetry is switched off).
- Production rate-limited API paths fail closed with `503` when Redis is unavailable unless operators explicitly disable `RATE_LIMIT_FAIL_CLOSED_ON_BACKEND_ERROR` as an emergency rollback.
- Production runtime requires an explicit `ALLOWED_HOSTS` value. Managed deploy/install tooling renders it from the configured public hostname for supported `docker` and `linux` targets, but operators must still verify it matches the real public host allowlist.
- `/docs` and `/openapi.json` must stay disabled in production.
- Cookie-authenticated auth endpoints (`/api/v1/auth/refresh`, refresh-cookie fallback logout) require allowed Origin/Referer plus double-submit CSRF.
- Production CSP is now strict enough to drop `style-src 'unsafe-inline'`; inline styles are not allowed in active frontend source.
- `Cross-Origin-Opener-Policy` and `Cross-Origin-Embedder-Policy` are intentionally not set in the current baseline because RiskHub does not require cross-origin isolated browser features today; reassess before enabling SharedArrayBuffer-style workloads.
- Explicit logout invalidates all RiskHub app sessions for the user, not only the current browser refresh session.
- The scheduler must run exactly once:
  - Docker target: dedicated scheduler container
  - Linux target: dedicated `riskhub-scheduler.service`
- `./scripts/deploy.sh smoke ...` validates frontend/API readiness, disabled docs endpoints, reliability tables, one active scheduler runtime row, and zero dead-letter outbox rows.
- `./scripts/install.sh upgrade ...` creates a timestamped non-secret backup under the runtime directory before it runs `preflight`, `upgrade`, `status`, and `smoke`.
- Secret files and the database remain operator-managed backup responsibilities before release changes.
- Before rolling out apply-time KRI approval validation, run `cd backend && ./venv/bin/python -m scripts.report_pending_kri_approval_preflight` and attach the JSON report to the deployment change record.

## Native installation and bootstrap

See the [native identity guide](./identity-native.md) for `--user-management custom`,
`LOCAL_MFA_POLICY=required` (default) or `LOCAL_MFA_POLICY=optional`, the secure-profile
admission check, secret ownership, handoff/resume, upgrades and diagnostics. The same
renderer supports Docker/Linux. Admin/CRO recipients choose passwords and completed
accounts cannot be reset by bootstrap.

## Identity backup and restore

The installed DB-task maintenance entrypoint is `python -m scripts.identity_restore`.
It provides `backup`, `verify-backup` (disposable validation DB), `restore`/`--resume`,
`review-status`, `reconcile-user`, and `verify-cutover`. Keep API/scheduler writers
stopped until the exact cutover and existing-admin recovery are verified. Managed
release compatibility requires `python -m scripts.identity_preflight --restore-contract 1`;
older releases refuse this protocol. See the
[operator procedure](https://github.com/W1z4rd1c4/RiskHub/blob/main/docs/security/identity-restore.md).
