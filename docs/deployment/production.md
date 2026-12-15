# Production Quickstart

> **Last Updated**: 2026-12-15
> **Audience**: Production administrators

## Choose A Target

- `docker`: use on a single Linux server with Docker available
- `linux`: use on an Azure Linux VM or generic Linux VM without Docker

Both targets require:

- external PostgreSQL
- a public HTTPS RiskHub URL
- for Entra: app credentials with one confidential Graph credential (`client secret` or `certificate credential`)
- for Entra: Enterprise App assignment required before first production sign-in
- access to the release assets for the version you want to deploy
- an encrypted host disk or encrypted mount for `/etc/riskhub`

## 1. Prepare The Host

Docker target:

- Linux host
- Docker Engine running
- outbound access to `ghcr.io`

Backend, scheduler and database-task images use the verified `linux/amd64`
profile. Managed Docker pull/run commands select that platform explicitly.
Use an amd64 Linux host, or provide Docker-compatible amd64 emulation on an ARM
host. Direct source builds must use `docker build --platform linux/amd64` for
both `runtime` and `dbtasks`; the Dockerfile rejects unsupported build targets
before installing dependencies. Native ARM backend images require their own
verified locks. Frontend/Redis image selection and the non-Docker Linux bundle
remain separate from this Python lock profile.

Linux target:

- Linux host with `systemd`
- `python3.13`
- `nginx`
- `redis-server`
- `curl`

RiskHub does not terminate TLS itself. Both targets serve plaintext listeners
(the frontend public listener plus a loopback backend), so a TLS-terminating
reverse proxy or load balancer MUST sit in front of RiskHub in any environment
reachable by untrusted clients. Provision TLS before first production sign-in;
see [Reference TLS-terminating reverse proxy](security-checklist.md#reference-tls-terminating-reverse-proxy)
for a concrete nginx example and certificate-acquisition pointers.

## 2. Create The Operator Config

Choose the identity deployment method first: [Microsoft Entra](./identity-entra.md)
(`--user-management entra`) or [native RiskHub users](./identity-native.md)
(`--user-management custom`). A fresh unattended install must pass the flag; the
examples below show Entra. The methods never mix in one installation.

```bash
./scripts/install.sh production \
  --target docker \
  --user-management entra \
  --backend-image ghcr.io/<owner>/riskhub-backend:v1.2.3@sha256:<64-hex-digest> \
  --backend-db-image ghcr.io/<owner>/riskhub-backend-db:v1.2.3@sha256:<64-hex-digest> \
  --frontend-image ghcr.io/<owner>/riskhub-frontend:v1.2.3@sha256:<64-hex-digest> \
  --redis-image ghcr.io/<owner>/riskhub-redis:v1.2.3@sha256:<64-hex-digest>
```

or

```bash
bundle_sha256="$(gh api repos/W1z4rd1c4/RiskHub/releases/tags/v1.2.3 \
  --jq '.assets[] | select(.name == "riskhub-linux-v1.2.3.tar.gz") | .digest')"
./scripts/install.sh production \
  --target linux \
  --user-management entra \
  --bundle ./riskhub-linux-v1.2.3.tar.gz \
  --bundle-sha256 "${bundle_sha256}"
```

Obtain the Linux asset digest through an authenticated, TLS-verified GitHub API
session or another independently authenticated maintainer channel. Do not trust a
checksum downloaded from the same mirror or handoff as the archive. The installer
accepts GitHub's `sha256:<64-hex>` form or the bare digest, snapshots the archive,
and verifies it before reading its manifest. It then rejects links, devices,
duplicate or non-canonical paths, files outside the declared root, and, for
current-schema bundles, any file that does not match the authenticated manifest
inventory. After the digest has been obtained, verification and installation
remain offline.

The guided installer initializes config if needed, prompts for the required non-secret values, reuses `./scripts/deploy.sh secrets-edit ...` for secret capture, refuses unresolved placeholders, then runs `preflight`, `deploy`, `status`, and `smoke`. `./scripts/install.sh` remains the supported operator surface even though the lifecycle control plane now runs through `scripts/install_cli.py` and `scripts/install_lib/`.

Advanced/manual config scaffolding remains available:

```bash
./scripts/deploy.sh init --target docker --user-management entra --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
./scripts/deploy.sh init --target linux --user-management entra --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
```

A fresh `init` or `secrets-init` must name the identity deployment method
(`--user-management entra` or `--user-management custom`; see
[identity-entra.md](identity-entra.md) and [identity-native.md](identity-native.md)); it never
defaults to Entra. `init` creates the non-secret config, the secret-file scaffold, and the persistent runtime directory under `/etc/riskhub/runtime` (or your configured runtime path).

Edit `/etc/riskhub/riskhub.env` for non-secrets and then run:

```bash
./scripts/deploy.sh secrets-edit --target docker --secret-dir /etc/riskhub/secrets
```

or

```bash
./scripts/deploy.sh secrets-edit --target linux --secret-dir /etc/riskhub/secrets
```

`ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`, and the production `ALLOWED_HOSTS` allowlist stay in the non-secret config. Database credentials, `SECRET_KEY`, and the Redis password live in `/etc/riskhub/secrets/`. For the Entra profile, `init` scaffolds both optional Entra secret files so the secret directory layout is ready for either confidential-credential mode. For Entra Graph credentials, production supports either `ENTRA_CLIENT_SECRET_FILE` or the preferred certificate mode: `ENTRA_CLIENT_CERTIFICATE_THUMBPRINT` in `riskhub.env` plus the PEM private key at `/etc/riskhub/secrets/entra_client_certificate_private_key`. `secrets-edit` keeps its temporary edit buffer on the same host-managed deployment path as the secret directory, not under `/tmp`, and remains line-based, so certificate PEM material should be managed directly in the dedicated secret file rather than pasted into `secrets-edit`. The unused optional Entra file may remain on its scaffold placeholder; preflight validates only the credential mode selected by `riskhub.env` and warns when production still uses client-secret mode.

If you enable read-only Entra business-role metadata in RiskHub, set `ENTRA_BUSINESS_ROLE_ATTRIBUTE_NAME=riskhubBusinessRole` in `/etc/riskhub/riskhub.env`, create that directory extension on the RiskHub app registration, and add the matching optional ID-token claim before rollout.

For Entra credential rotation, follow the rolling restart runbook in `docs/deployment/runbooks/entra-credential-rotation.md`. `ENTRA_CREDENTIAL_FINGERPRINT` is a cache-key hint, not a substitute for restarting workers.

The list below shows the Entra method; a native render carries `DIRECTORY_PROVIDER=none`
and its `LOCAL_*` keys instead of the Entra-only keys.

Rendered production runtime config is intentionally opinionated:

- `DIRECTORY_PROVIDER=graph`
- `ENTRA_JIT_PROVISIONING_ENABLED=false`
- `AUTH_SSO_ALLOW_EMAIL_LINK=false`
- `REFRESH_TOKEN_MIGRATION_GRACE=false`
- `ACCESS_TOKEN_EXPIRE_MINUTES=30`
- `PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES=15`
- `AD_DEPROVISION_CHECK_INTERVAL_MINUTES=15`

That 15-minute deprovision interval is the current Entra disablement revocation SLA floor. A disabled Entra user is revoked in RiskHub on the next deprovision check plus any remaining access-token lifetime.

When the managed-production access-token lifetimes change from 60 minutes to 30 minutes for ordinary users and 15 minutes for platform administrators, already issued tokens retain their signed expiry and age out naturally. No mass `token_version` bump or refresh-session revocation is required. Rollback must revert the runtime guard, renderer, preflight checks, and managed config together; changing only the environment values back to 60 fails closed.

Bootstrap users are pre-linked to Entra before first login:

- Without `BOOTSTRAP_ADMIN_EXTERNAL_ID` or `BOOTSTRAP_CRO_EXTERNAL_ID`, RiskHub uses an exact email/UPN Graph lookup and fails closed unless exactly one match is found.
- When an external ID is supplied, Graph lookup is skipped and the value is treated as a trusted operator assertion. RiskHub does not verify its correspondence to the configured email/UPN.

Before deployment, source each supplied `oid` from the configured Entra tenant and independently verify its correspondence to the configured email/UPN.

## 3. Run Preflight

```bash
./scripts/deploy.sh preflight --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
```

```bash
./scripts/deploy.sh preflight --target linux --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
```

Preflight validates the config, target prerequisites, explicit production `ALLOWED_HOSTS`, secret directory permissions, placeholder-secret removal for required secrets, the active Entra confidential credential mode, the selected identity profile and shared production invariants, and the frontend bind port.

## Identity migration prerequisite

Before upgrading an existing unbound installation, back up the database, configuration
and secrets, drain all API/scheduler writers, and complete the
[identity adoption procedure](../security/identity-foundations.md) with the new
release's DB-task tooling. Fresh installs initialize the empty database automatically
before method-specific bootstrap. Native production admission requires the complete
secure profile described in the [native guide](./identity-native.md).

Managed upgrades stop API/scheduler writers before migrations. If migration, identity
verification or bootstrap fails, keep maintenance active and fix forward before
resuming. Additional replicas and external writers remain the operator's responsibility.

## 4. Deploy

Docker target:

```bash
./scripts/deploy.sh deploy \
  --target docker \
  --config /etc/riskhub/riskhub.env \
  --secret-dir /etc/riskhub/secrets \
  --backend-image ghcr.io/<owner>/riskhub-backend:v1.2.3@sha256:<64-hex-digest> \
  --backend-db-image ghcr.io/<owner>/riskhub-backend-db:v1.2.3@sha256:<64-hex-digest> \
  --frontend-image ghcr.io/<owner>/riskhub-frontend:v1.2.3@sha256:<64-hex-digest> \
  --redis-image ghcr.io/<owner>/riskhub-redis:v1.2.3@sha256:<64-hex-digest>
```

Docker deploy and upgrade require immutable image references for backend, backend DB, frontend, and redis. Tag-only refs and `--version` defaults are refused unless a future digest manifest resolves them to `@sha256:<64-hex-digest>` refs.

Docker uses the runtime image for the API and scheduler containers, and the DB image for DB preflight, migrations, and bootstrap seeding.

Linux target:

```bash
./scripts/deploy.sh deploy \
  --target linux \
  --config /etc/riskhub/riskhub.env \
  --secret-dir /etc/riskhub/secrets \
  --bundle ./riskhub-linux-v1.2.3.tar.gz \
  --bundle-sha256 "${bundle_sha256}"
```

Linux deployments refuse a missing or mismatched bundle digest before parsing or
extracting the archive. Authenticated releases install under
`/opt/riskhub/releases/<version>`, switch `/opt/riskhub/current`, render
systemd/nginx files, run migrations/bootstrap, and restart services. The unpacked
release keeps the long-running runtime lane under `backend/` and the DB/bootstrap
lane under `backend_db/`.

## 4.1 SSO Compatibility Cutover

The SSO challenge flow is mandatory for Entra deployments. After the Entra cutover, revoke legacy refresh rows with this command.

```bash
python -m scripts.revoke_refresh_sessions --reason sso_absolute_expiry_cutover
```

This revokes active refresh sessions without mass-bumping `token_version`, so already-issued access tokens expire naturally.

## 5. Verify

```bash
./scripts/install.sh status --mode production --target docker
./scripts/install.sh verify --mode production --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
```

```bash
./scripts/install.sh status --mode production --target linux
./scripts/install.sh verify --mode production --target linux --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
```

Logs:

```bash
./scripts/install.sh logs --mode production --target docker --tail 200 --follow
./scripts/install.sh logs --mode production --target linux --tail 200 --follow
```

The smoke step now also validates reliability runtime state:

- `scheduler_job_runs` exists
- `app_outbox_events` exists
- exactly one running `__scheduler_runtime__` row is present
- dead-letter outbox count is `0`

If verification or runtime state looks wrong, start with the doctor command:

```bash
./scripts/install.sh doctor --mode production --target docker
./scripts/install.sh doctor --mode production --target linux
```

If smoke fails on reliability checks, inspect the scheduler first:

```bash
./scripts/deploy.sh logs --target docker --service scheduler --tail 200
./scripts/deploy.sh logs --target linux --service scheduler --tail 200
```

For Docker maintainer diagnostics, you can also run:

```bash
scripts/prod/verify_runtime.sh
```

## 6. Upgrade

Docker target:

```bash
./scripts/install.sh upgrade \
  --target docker \
  --config /etc/riskhub/riskhub.env \
  --secret-dir /etc/riskhub/secrets \
  --backend-image ghcr.io/<owner>/riskhub-backend:v1.2.4@sha256:<64-hex-digest> \
  --backend-db-image ghcr.io/<owner>/riskhub-backend-db:v1.2.4@sha256:<64-hex-digest> \
  --frontend-image ghcr.io/<owner>/riskhub-frontend:v1.2.4@sha256:<64-hex-digest> \
  --redis-image ghcr.io/<owner>/riskhub-redis:v1.2.4@sha256:<64-hex-digest>
```

Linux target:

```bash
bundle_sha256="$(gh api repos/W1z4rd1c4/RiskHub/releases/tags/v1.2.4 \
  --jq '.assets[] | select(.name == "riskhub-linux-v1.2.4.tar.gz") | .digest')"
./scripts/install.sh upgrade \
  --target linux \
  --config /etc/riskhub/riskhub.env \
  --secret-dir /etc/riskhub/secrets \
  --bundle ./riskhub-linux-v1.2.4.tar.gz \
  --bundle-sha256 "${bundle_sha256}"
```

The upgrade path creates a timestamped non-secret backup under the runtime directory before it runs `preflight`, `upgrade`, `status`, and `smoke`.

Before release changes:

- back up secret material through your normal operator-managed process
- take a database backup or ensure PITR is available
- keep the non-secret runtime backup created by `install.sh upgrade` for rollback and forensic context

### Redis upgrades

A Docker upgrade keeps Redis running when its pinned digest is unchanged. Before
changing the image, the installer verifies the managed container labels, network,
named data volume, read-only password mount and authenticated connection. It stops
writers first, requires a clean Redis shutdown and reuses `riskhub-redis-data`.
The replacement must answer an authenticated ping before migrations start.
Use compatible Redis versions in both directions. Check the persistence format
and restore procedure before considering a rollback.

An older installation may have no ownership labels. To change its Redis image,
first review the original installation records and inspect the container without
printing credentials.

```bash
docker container inspect --format '{{.Id}} {{.Config.Image}} {{.HostConfig.NetworkMode}} {{range .Mounts}}{{.Name}}:{{.Destination}} {{end}}' riskhub-redis
```

Proceed only after confirming that this is your RiskHub-managed Redis on
`riskhub-network`, with `riskhub-redis-data` mounted at `/data` and the original
protected password file available. Leave external or unfamiliar containers alone.

1. Drain traffic and stop all writers. Stop the reviewed container by full ID with
   `docker stop --time 30 <id>`. Verify a clean exit with
   `docker container inspect --format '{{.State.Status}}:{{.State.ExitCode}}' <id>`
   (expect `exited:0`). Back up and verify the stopped data volume and escrow the
   current password file separately.
2. Keep the stopped container with `docker rename <id> riskhub-redis-before-migration`.
   Keep the volume and password file in place. Never run two Redis processes
   against that volume.
3. Run the full Docker upgrade above with the compatible pinned release. The
   installer creates a labelled Redis container using the same volume and mounts
   only its password file. Check the new image, volume, application readiness and
   smoke results before reopening traffic. If any check fails, keep writers stopped
   and recover using the verified backup and a compatible build.

## 7. Rollback

**Native Docker** requires the full [upgrade procedure](#6-upgrade) with the four
immutable image references from the previous compatible release. This runs candidate
identity and schema checks before replacing services. If those checks fail, keep
maintenance mode active and [roll forward](./identity-native.md#7-upgrade-rollback-and-switching).

**Entra Docker** supports the service rollback command.

```bash
./scripts/deploy.sh rollback --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets --service all
```

Linux target:

```bash
./scripts/deploy.sh rollback --target linux --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
```

Rollback does not downgrade the database. Use forward-fix migrations and backups/PITR for database incidents.

## Native installation preparation and release boundary

The native identity deployment method has its own operator guide:
[identity-native.md](./identity-native.md). It covers `--user-management custom`,
`--mfa-policy required|optional`, the native template and protected files, the
secure-profile admission check, Admin/CRO handoff and resume, status/doctor/verify,
upgrade, rollback and the method-switching boundary. The Entra method is covered by
[identity-entra.md](./identity-entra.md).

Both methods share this guide's targets, release inputs, preflight, deploy and smoke
commands. The [Docker rollback procedure](#7-rollback) depends on the method.
A recorded method and MFA policy are preserved on reruns and
upgrades; conflicting options, tenant/method changes and missing recorded
configuration are refused before services are replaced. Configuration or secret files
of the other method are refused by name at render, preflight and startup
([ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md)).

Release evidence skips real Entra tenant journeys and Linux runtime journeys by
owner decision ([ADR-019 §5](../adr/ADR-019-separate-identity-deployment-methods.md#5-release-parity-treats-the-methods-as-separate-lanes)); those
environment journeys are unverified. No document here authorizes a production
deployment; follow your normal change approval.
