# Deployment Reference

> **Last Updated**: 2026-10-15
> **Audience**: Operators and maintainers

## Operator Config

Non-secret path:

```bash
/etc/riskhub/riskhub.env
```

Each installation uses exactly one identity deployment method
([ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md)). Shared keys:

- `PUBLIC_URL` (HTTPS origin only)
- `AUTH_MODE` (`microsoft_sso` or `password`)
- `DIRECTORY_PROVIDER` (`graph` or `none`, matching `AUTH_MODE`)
- `ALLOWED_HOSTS`
- `BOOTSTRAP_ADMIN_EMAIL`
- `BOOTSTRAP_CRO_EMAIL`

Entra-method keys ([guide](identity-entra.md)); never present in a native config:

- `ENTRA_TENANT_ID`
- `ENTRA_CLIENT_ID`
- `ENTRA_JIT_PROVISIONING_ENABLED`
- `AUTH_SSO_ALLOW_EMAIL_LINK`
- every other `ENTRA_*`, `AUTH_SSO_*`, `AD_DEPROVISION_*` and `GRAPH_*` key, and `BOOTSTRAP_*_EXTERNAL_ID`

Native-method keys ([guide](identity-native.md)) are the `LOCAL_*` keys listed under
[Native installation and bootstrap](#native-installation-and-bootstrap); never present
in an Entra config. A populated key of the other method fails closed by name at
render, preflight and startup; an empty value counts as unset.

Optional keys:

- `API_WORKERS` default `4`
- `FRONTEND_BIND_PORT` default `80`
- `METRICS_ENABLED` default `false`; set `true` to expose API Prometheus metrics at `/metrics`
- `OTEL_EXPORTER_OTLP_ENDPOINT` unset by default; accepts an absolute `http://` or `https://` OTLP HTTP collector base URL or `/v1/traces` endpoint and normalizes base URLs for emitted spans; an invalid value stops startup
- `OTEL_SERVICE_NAME` default `riskhub-api`
- Managed `CORS_ORIGINS` and `ALLOWED_HOSTS` must agree exactly with `PUBLIC_URL`; conflicting explicit values are rejected
- `ENTRA_CLIENT_CERTIFICATE_THUMBPRINT` when using certificate credential mode
- `BOOTSTRAP_ADMIN_EXTERNAL_ID` trusted Entra object ID (`oid`) override for the bootstrap admin; omit it to use exact email/UPN Graph lookup
- `BOOTSTRAP_CRO_EXTERNAL_ID` trusted Entra object ID (`oid`) override for the bootstrap CRO; omit it to use exact email/UPN Graph lookup
- `DOCKER_NETWORK_SUBNET` default `172.31.255.0/24` for managed docker installs
- `TRUSTED_PROXIES` JSON array override when you need explicit proxy CIDRs beyond the target defaults

Secret directory:

```bash
/etc/riskhub/secrets/
```

Required files:

- `database_url`
- `secret_key`
- `redis_password`: one line of any characters, including spaces, quotes, `#`
  and backslashes; the renderer percent-encodes it into `REDIS_URL` and the Redis
  service writes it to `redis.conf` as a quoted string. A blank file or one with an
  interior line break is refused.

Entra confidential credential files (Entra method only):

- client secret mode: `entra_client_secret`
- certificate mode: `entra_client_certificate_private_key`

Native files (native method only): `local_auth_keyring`, `local_recovery_approvers`,
`local_smtp_password`, optional `local_password_blocklist` and `local_smtp_ca`. A
secret directory that contains the other method's files is refused before rendering.

The Entra profile requires one supported Graph credential mechanism:

- `ENTRA_CLIENT_SECRET_FILE`, or
- `ENTRA_CLIENT_CERTIFICATE_THUMBPRINT` + `ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE`

If both are configured, certificate mode is preferred and becomes the active runtime mode.

## Installation identity and native MFA policy

Production API/scheduler startup validates the persisted profile, tenant and contract
version. See [identity foundations](../security/identity-foundations.md) for the
operator-only `initialize`, `eligibility-report`, `adopt-entra` and `verify` commands.

`LOCAL_MFA_POLICY` accepts `required` (default) or `optional` for the native
`AUTH_MODE=password`, `DIRECTORY_PROVIDER=none` profile. Optional permits verified
password-only users and admins; enabled factors remain required. Native production
admission requires the complete secure profile (ADR-019 section 4); this key is not an
override and is refused in an Entra configuration.

## Managed / Installer-Rendered Values

These are rendered by the managed deploy tooling and are not operator-edited in the common guided-install path:

- `CORS_ORIGINS`
- `TRUSTED_PROXIES`
- `SERVER_NAME` comes from the hostname in `PUBLIC_URL`. The Docker installer
  passes it to nginx as `RISKHUB_SERVER_NAME`. An external proxy must send
  requests with that host, including API readiness probes. For a direct
  `scripts/prod/install_frontend.sh` installation, set the public hostname
  without a port in `frontend.env`. Omitting it selects the local demo hosts.
- `DATABASE_URL_FILE`
- `SECRET_KEY_FILE`
- `ENTRA_CLIENT_SECRET_FILE` or
- `ENTRA_CLIENT_CERTIFICATE_THUMBPRINT`
- `ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE`
- `REDIS_URL_FILE`
- scheduler singleton settings
- shell-safe `metadata.env` for internal deploy/runtime metadata
- target-specific nginx/systemd/docker runtime files

Production runtime note:

- `ALLOWED_HOSTS` is a required production setting. Managed `docker`/`linux` install flows derive and render it from the configured public hostname, but manual operators must treat it as an explicit allowlist requirement rather than assuming it is optional or inferred from CORS settings.
- The API's Redis client keeps the redis-py 8 connection defaults: RESP3, 5-second socket and connect timeouts, and TCP keepalive. Standard redis-py query parameters in the Redis URL, such as `?socket_timeout=2`, override them.
- The API's Redis client makes no client-side retries. Its pool is built from `REDIS_URL`, and redis-py gives URL-built connections no retries, unlike the 10 jittered retries of a client built from a host name. A command that hits a Redis connection error or timeout fails at once: with `RATE_LIMIT_FAIL_CLOSED_ON_BACKEND_ERROR=true`, rate-limited paths return `503` until Redis answers again. The pool drops the broken connection and opens a new one for the next command, so no restart is needed. To retry once, immediately, add `?retry_on_error=ConnectionError,TimeoutError` (or `?retry_on_timeout=true` for timeouts only) to the Redis URL. The retry count and backoff cannot be configured today.
- Each worker process shares one blocking Redis connection pool. `REDIS_MAX_CONNECTIONS` (default `100`, range 1–10000) caps its connections. When all of them are busy, a command waits up to `REDIS_POOL_TIMEOUT_SECONDS` (default `2`, range above 0 up to 30) for a free one instead of failing at once, as the redis-py 8 default pool would. If the wait runs out, the command fails like a Redis outage: rate-limited paths return `503` and account lockout reports its backend error. Raise `REDIS_MAX_CONNECTIONS` if those `503`s appear during traffic bursts while Redis itself is healthy, and keep (API workers + scheduler process) × `REDIS_MAX_CONNECTIONS` below the Redis server's `maxclients`. The URL query parameters `max_connections` and `timeout` override both settings.
- `METRICS_ENABLED=true` exposes `/metrics` for Prometheus scraping. Keep it disabled unless the endpoint is reachable only from trusted monitoring networks.
- `OTEL_EXPORTER_OTLP_ENDPOINT` configures OpenTelemetry export for emitted spans when an OTLP HTTP collector is available. It accepts the collector base URL (`http://otel-collector:4318`) or its `/v1/traces` endpoint as an absolute `http://` or `https://` URL. The host is a name of ASCII letters, digits, `-`, `.` and `_`, or an IPv6 address in brackets. The port is optional and must be from 1 to 65535. `user:password@` credentials and a query string are optional. RiskHub appends `/v1/traces` to a base URL, ignores trailing slashes and keeps the query. Any other value stops startup with an error that names `OTEL_EXPORTER_OTLP_ENDPOINT` without showing its value. That includes a missing scheme, a non-numeric, zero or out-of-range port, and a path that ends in another spelling of `/v1/traces` such as `/V1/TRACES`. Put collector credentials or tokens in `OTEL_EXPORTER_OTLP_HEADERS` (for example `Authorization=Bearer%20<token>`) rather than in the URL query, because the HTTP library logs the URL path and query when it cannot reach the collector; `scripts/deploy.sh` does not render that variable into `backend.env` yet. Leaving `OTEL_EXPORTER_OTLP_ENDPOINT` unset keeps OpenTelemetry disabled and does not change startup behavior.
- `DIRECTORY_PROVIDER=graph` accompanies `AUTH_MODE=microsoft_sso`; `DIRECTORY_PROVIDER=none` accompanies native `AUTH_MODE=password`. No profile/tenant switching is supported.
- `ENTRA_JIT_PROVISIONING_ENABLED` must be set to `false` in production.
- `AUTH_SSO_ALLOW_EMAIL_LINK` must be set to `false` in production.
- `REFRESH_TOKEN_MIGRATION_GRACE=false` requires refresh tokens to carry the current audience and issuer claims. The source default remains available only for explicitly controlled development or migration use; changing this value does not revoke sessions or bump `token_version`.
- `ACCESS_TOKEN_EXPIRE_MINUTES=30` fixes the ordinary-user access-token lifetime in production.
- `PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES=15` fixes the canonical platform-administrator access-token lifetime in production. CRO and all other roles use the ordinary-user lifetime.
- `RATE_LIMIT_FAIL_CLOSED_ON_BACKEND_ERROR` defaults to `true` in production and controls whether Redis limiter outages fail closed (`503`) instead of degrading to in-memory limits.
- Every `/api/v1/auth/sso/exchange` call must come from the backend-issued SSO challenge flow; direct bare-token exchange is unsupported.
- The Entra profile requires one explicit confidential credential mode: `ENTRA_CLIENT_SECRET_FILE`, or `ENTRA_CLIENT_CERTIFICATE_THUMBPRINT` plus `ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE`.

Target-specific Redis URLs:

- docker: `redis://:<password>@redis:6379/0`
- linux: `redis://:<password>@127.0.0.1:6379/0`

Target-specific trusted proxy defaults:

- docker: `["127.0.0.1", "::1", "<DOCKER_NETWORK_SUBNET>"]`
- linux: `["127.0.0.1", "::1"]`

Docker network notes:

- managed docker installs create `riskhub-network` with the configured `DOCKER_NETWORK_SUBNET`
- deploy preflight fails if an existing `riskhub-network` does not match that subnet
- broad RFC1918 `TRUSTED_PROXIES` ranges weaken `X-Forwarded-For` trust for rate limiting, refresh-session IP attribution, and request logging

## Audit file retention policy

The installation operator owns audit collection, retention requirements and disk
capacity. `backend/logs/audit.json.log` contains the redacted audit/security JSON
stream; its rotated backups are `audit.json.log.1` (newest) through
`audit.json.log.30` (oldest) by default. Database activity history has a separate
lifecycle and is unaffected by this policy.

| Stream | Rotation size | Backup count | Nominal local storage, including active file |
|---|---|---|---|
| Audit | 50 MiB | 30 | 1,550 MiB (about 1.51 GiB) |
| Application | 10 MiB | 10 | 110 MiB |

The configuration fields use `mb` in their names, but sizes are binary MiB
(`1024 * 1024` bytes). Audit defaults previously used 10 MiB and 10 backups;
the larger defaults provide about fourteen times the local capacity. Rotation is
triggered by file size, and a rollover discards the oldest backup once the count
is reached. This provides no minimum or maximum number of retention days. The
storage estimate is a planning envelope, not a filesystem quota: oversized
records, concurrent writers, existing files and retained releases need headroom.
Python's file handler does not coordinate rotation across API workers and the
scheduler; local files must not be treated as a complete or immutable archive.

Platform administrators override rotation through **Admin Console** or
`POST /api/v1/admin/logs/config`, supplying all four canonical fields:

```json
{
  "app_log_rotation_size_mb": 10,
  "app_log_retention_count": 10,
  "audit_log_rotation_size_mb": 50,
  "audit_log_retention_count": 30
}
```

The API accepts each size/count from 1 to 500. Values are persisted in
`global_config` and take precedence over defaults; an upgrade does not overwrite
existing operator settings, including a previously saved 10/10 audit setting.
A successful update applies to the process handling that request. Restart all
API workers and the scheduler in a maintenance window to load the saved values
everywhere. `GET /api/v1/admin/logs/config` reports the saved values or defaults.
Missing, non-integer or nonpositive persisted startup values fall back to the defaults.
`LOG_DIR`, `APP_LOG_*` and `AUDIT_LOG_*` environment variables are not supported
overrides.

Operational requirements:

- Forward the audit stream continuously to an access-controlled external
  collector/archive. Set its time-based retention and any legal hold according
  to the installation's policy; verify ingestion and restoration before relying
  on it. The Admin Console's loaded-log export is not an archive of rotated files.
- Keep the log directory on durable storage. Managed Docker uses
  `riskhub-backend-logs` at `/app/logs`; demo Compose uses
  `riskhub_backend_logs`. Linux files live in each release's `backend/logs`, so
  archive them before removing or replacing a release and include retained
  releases in capacity planning.
- Budget at least the combined default 1,660 MiB (about 1.62 GiB) per local file
  set, plus operational headroom and separate space for container/journal logs.
  Monitor filesystem free space, audit write failures and collector lag; alert
  before free capacity is less than the configured local envelope. Increase
  capacity or reduce collector lag before relying on a larger retention count.
- Use RiskHub's built-in rollover for live files; avoid a second `logrotate`
  rule targeting the same files. Archive rotated files before their next eviction
  if required, and restrict file/archive access to authorized operators.

## Public Wrapper Commands

Recommended public production commands:

```bash
./scripts/install.sh production --target docker --backend-image IMAGE@sha256:DIGEST --backend-db-image IMAGE@sha256:DIGEST --frontend-image IMAGE@sha256:DIGEST --redis-image IMAGE@sha256:DIGEST
./scripts/install.sh production --target linux --bundle PATH --bundle-sha256 DIGEST
./scripts/install.sh upgrade --target docker|linux ...
./scripts/install.sh verify --mode production --target docker|linux --config PATH --secret-dir PATH
./scripts/install.sh status --mode production --target docker|linux [--json]
./scripts/install.sh logs --mode production --target docker|linux [--tail N] [--follow]
./scripts/install.sh doctor --mode production --target docker|linux [--repair] [--deep] [--json]
```

Wrapper notes:

- `./scripts/install.sh` remains the public operator surface, but it is now backed internally by `scripts/install_cli.py` and `scripts/install_lib/`.
- `./scripts/install.sh production ...` initializes missing config scaffolding, prompts for required non-secret values, reuses `./scripts/deploy.sh secrets-edit ...` for secret capture, refuses unresolved placeholders, then runs `preflight`, `deploy`, `status`, and `smoke`.
- If `./scripts/install.sh production ...` detects an existing install, it allows the rerun and uses the upgrade lifecycle underneath rather than failing on an existing deployment.
- `./scripts/install.sh upgrade ...` creates a timestamped non-secret backup under the runtime directory, then runs `preflight`, `upgrade`, `status`, and `smoke`.
- `./scripts/install.sh verify ...` is non-mutating and dispatches to the production `status` and `smoke` checks for the selected target.
- `./scripts/install.sh status ...` reports target, config/runtime paths, current release source, managed resource state, and the latest known successful deploy/smoke metadata. `--json` emits machine-readable output only.
- `./scripts/install.sh doctor ...` is the first response for broken deployments. `--repair` restarts valid runtimes and reconstructs metadata. Missing/invalid identity configuration or security files require explicit operator restoration; repair never recreates credentials, keys or enrollment grants.

## Advanced/Admin Command Reference

Lower-level admin interface:

```bash
./scripts/deploy.sh init --target docker|linux --user-management entra|custom [--mfa-policy required|optional] [--config PATH] [--secret-dir PATH] [--force]
./scripts/deploy.sh secrets-init --target docker|linux [--user-management entra|custom] [--secret-dir PATH] [--force]
./scripts/deploy.sh secrets-edit --target docker|linux [--secret-dir PATH]
./scripts/deploy.sh secrets-check --target docker|linux [--secret-dir PATH]
./scripts/deploy.sh preflight --target docker|linux --config PATH
./scripts/deploy.sh deploy --target docker --config PATH --secret-dir PATH --backend-image IMAGE@sha256:DIGEST --backend-db-image IMAGE@sha256:DIGEST --frontend-image IMAGE@sha256:DIGEST --redis-image IMAGE@sha256:DIGEST
./scripts/deploy.sh deploy --target linux --config PATH --secret-dir PATH --bundle PATH --bundle-sha256 DIGEST
./scripts/deploy.sh upgrade --target docker|linux ...
./scripts/deploy.sh status --target docker|linux
./scripts/deploy.sh logs --target docker|linux [--service all|backend|scheduler|frontend|redis] [--tail N] [--follow]
./scripts/deploy.sh smoke --target docker|linux --config PATH --secret-dir PATH
./scripts/deploy.sh rollback --target docker --config PATH --secret-dir PATH [--service all|backend|frontend]
./scripts/deploy.sh rollback --target linux --config PATH --secret-dir PATH
```

Common flags:

- `--secret-dir PATH`
- `--dry-run`
- `--yes`
- `--verbose`

Operational notes:

- `./scripts/deploy.sh init ...` scaffolds the non-secret config, the secret-file placeholders, and the persistent runtime directory.
- `init`, and `secrets-init` without a recorded config, require `--user-management entra|custom`; they never default to Entra (ADR-019).
- `./scripts/deploy.sh secrets-edit ...` keeps its temporary edit workspace under the parent of `--secret-dir` so secret edits stay on the same host-managed mount, not under `/tmp`.
- `./scripts/install.sh production ...` is the recommended first-run operator workflow; keep `./scripts/deploy.sh` for advanced/manual administration, debugging, and partial lifecycle commands.
- Docker deploy and upgrade require immutable `@sha256:<64-hex-digest>` image refs for all four images: runtime backend, backend DB, frontend, and redis. Tag-only refs and `--version` defaults are refused unless a digest manifest resolves them.
- Linux deploy and upgrade require an independently obtained `--bundle-sha256`. The installer authenticates a private archive snapshot before manifest parsing, validates current-schema file inventories and all archive structures, and performs extraction without links or special files.
- `metadata.env` is a non-secret internal shell-sourced runtime artifact. It may contain secret-file paths such as `REDIS_URL_FILE` and `REDIS_PASSWORD_FILE`, but it must not contain raw `REDIS_URL` values or Redis passwords. Operators should not edit it directly; maintainers must keep its assignments safe to `source`, including when runtime or secret paths contain spaces.

## Install State

Persistent install metadata is written to:

```bash
/etc/riskhub/runtime/install-state.json
```

This file records:

- target
- config path
- secret dir
- runtime dir
- current release source
- managed services or containers
- public URL
- last successful deploy timestamp
- last successful smoke timestamp
- last successful command

Operators should treat it as lifecycle metadata owned by `./scripts/install.sh`, not as a manual configuration file.

## Runtime Defaults

Backend API:

- bind host `127.0.0.1`
- bind port `8000`

Scheduler:

- enabled as a separate runtime only
- worker count forced to `1`
- linux bind port `8001`
- advisory lock enforced against Postgres before scheduler start

Reliability runtime:

- `scheduler_job_runs` stores scheduler ownership and scheduled job execution history
- `app_outbox_events` stores transactional outbox events for request-driven follow-up effects
- outbox dispatch interval is fixed in code at 5 seconds
- outbox max attempts is fixed in code at 10
- aggregate endpoint cache TTL is fixed in code at 15 seconds

Linux target:

- release root `/opt/riskhub/releases`
- current symlink `/opt/riskhub/current`
- previous symlink `/opt/riskhub/previous`
- backend unit `riskhub-backend.service`
- scheduler unit `riskhub-scheduler.service`
- redis unit `riskhub-redis.service`
- nginx site `/etc/nginx/conf.d/riskhub.conf`

## Production Invariants

- `DEBUG=false`
- `MOCK_AUTH_ENABLED=false`
- matching `AUTH_MODE`/`DIRECTORY_PROVIDER` from the selected profile and installation binding
- `ENTRA_JIT_PROVISIONING_ENABLED=false` (Entra method; absent from native runtime files)
- `AUTH_SSO_ALLOW_EMAIL_LINK=false` (Entra method; absent from native runtime files)
- `REFRESH_TOKEN_MIGRATION_GRACE=false`
- `ACCESS_TOKEN_EXPIRE_MINUTES=30`
- `PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES=15`
- `SECRET_KEY_FILE` resolves to a value with length at least `32`
- `SECRET_KEY_FILE` must not resolve to a blocked weak default (`dev-secret-key-not-for-production-use`, `changeme`, `dev-secret`, `test-secret`, `secret`)
- explicit `CORS_ORIGINS`
- access-token bearer auth requires RiskHub access-token claims (`type=access`, `iss=riskhub`, `aud=riskhub-api`)
- explicit `DATABASE_URL_FILE`
- Entra method: one valid Entra confidential credential mechanism for Graph directory access
- native method: the complete secure profile (keyring, two recovery approvers, authenticated TLS SMTP, Redis, HTTPS origin, KDF budget); startup names each missing item
- no configuration key or secret file of the other identity deployment method
- reachable `REDIS_URL_FILE`
- `/docs` and `/openapi.json` disabled in production
- browser isolation headers (`Cross-Origin-Opener-Policy`, `Cross-Origin-Embedder-Policy`) intentionally omitted in the current baseline because RiskHub does not require cross-origin isolated browser capabilities
- smoke checks fail if:
  - `scheduler_job_runs` or `app_outbox_events` is missing
  - the scheduler runtime is not represented by exactly one running `__scheduler_runtime__` row
  - dead-letter outbox rows exist

For native runtime inputs (SMTP, keyring, KDF limits and password policy), use
[native credentials](../security/identity-local-credentials.md#required-nonsecret-configuration-and-protected-inputs).
The Entra method never renders or accepts those inputs.

## Native installation and bootstrap

See the [native identity guide](identity-native.md) for `--user-management custom`,
`LOCAL_MFA_POLICY=required` (default) or `LOCAL_MFA_POLICY=optional`, secret ownership,
handoff/resume, upgrades and diagnostics. The same renderer supports Docker/Linux.
Admin/CRO recipients choose passwords and completed accounts cannot be reset by bootstrap.

Native provider inputs and protected files:

| Input | Contract |
|---|---|
| `AUTH_MODE=password`, `DIRECTORY_PROVIDER=none` | No active Entra/emulator configuration |
| `LOCAL_MFA_POLICY` | `required` by default; explicit `optional` permits password-only accounts |
| `LOCAL_KDF_MEMORY_BUDGET_MIB` | Default 1024; at least 128 MiB per `API_WORKERS`, maximum 65536 |
| `LOCAL_SMTP_HOST`, `LOCAL_SMTP_PORT` | Reachable delivery host and port (587 default) |
| `LOCAL_SMTP_SECURITY` | Verified `starttls` (default) or `tls` |
| `LOCAL_SMTP_SENDER`, `LOCAL_SMTP_USERNAME` | Sender address and SMTP authentication username |
| `LOCAL_AUTH_KEYRING_FILE` | Renderer-selected `secrets/local_auth_keyring`; protected version-1 keyring |
| `LOCAL_RECOVERY_APPROVERS_FILE` | Renderer-selected `secrets/local_recovery_approvers`; at least two public keys |
| `LOCAL_SMTP_PASSWORD_FILE` | Renderer-selected `secrets/local_smtp_password`; owner-only secret |
| `LOCAL_SMTP_CA_FILE`, `LOCAL_PASSWORD_BLOCKLIST_FILE` | Optional protected absolute file paths mounted into native runtime/DB tasks |

`--user-management entra|custom` selects the tuple only during fresh setup and is
mandatory for an unattended fresh install;
`--mfa-policy required|optional` applies only to native configuration. Reruns preserve
recorded values and conflicting flags fail. The advanced `deploy.sh diagnose --target
docker|linux [--deep]` returns safe JSON from the installed runtime; deep probes SMTP
TLS/authentication without sending mail. Status/doctor include this state; native
external directory is `not_applicable`, not a health failure, and `release_admission`
is `available` or `refused` (incomplete secure native profile).

## Identity backup and restore

The installed DB-task maintenance entrypoint is `python -m scripts.identity_restore`.
It provides `backup`, `verify-backup` (disposable validation DB), `restore`/`--resume`,
`review-status`, `reconcile-user`, and `verify-cutover`. Keep API/scheduler writers
stopped until the exact cutover and existing-admin recovery are verified. Managed
release compatibility requires `python -m scripts.identity_preflight --restore-contract 1`;
older releases refuse this protocol. See the
[operator procedure](https://github.com/W1z4rd1c4/RiskHub/blob/main/docs/security/identity-restore.md).
