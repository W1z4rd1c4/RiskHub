# Two-host installation on a private network

> **Last Updated**: 2026-12-14
> **Audience**: IT / DevOps / Platform Engineering

Use this option when RiskHub and PostgreSQL run on separate hosts connected over a private network. The examples use the supported Docker target on the application host. The same network layout also works with the [native Linux target](./production.md#choose-a-target). You can run the procedure over SSH from a management workstation or use a self-hosted GitHub Actions runner to repeat it.

## 1. Record the deployment inputs

Use site-specific values in your operations inventory. The names below are examples.

| Input | What to record |
|---|---|
| Application host | SSH alias `riskhub-app`, internal name such as `app.example.net`, Linux version, architecture, disk and memory, and approved sudo or Docker access. |
| Database host | SSH alias `riskhub-db`, internal name such as `db.example.net`, Linux version, PostgreSQL major version (15 or 16, see [step 4](#4-provision-postgresql)), persistent data location, and package source. |
| Management access | Approved workstation or runner host, SSH gateway if used, service account, and verified host-key fingerprints for both hosts. |
| User access | HTTPS origin such as `https://riskhub.example.net`, permitted client networks, TLS certificate, reverse proxy, and the proxy-to-APP port. |
| Release | Approved release and source revision, the matching four image digests, and the registry or mirror serving them. |
| Identity | An identity profile supported by the selected release, the initial operator accounts, and a protected source for deployment credentials. |

## 2. Request network access

Apply the rules at the VLAN boundary where traffic crosses it and on the destination host firewall where applicable. Even within one VLAN, verify the host firewall and any network ACLs.

| Source → destination | Traffic and purpose |
|---|---|
| Management workstation or runner → APP and DB | TCP 22 for SSH and file transfer. With a gateway, allow the approved management-to-gateway leg and gateway-to-host SSH legs. |
| APP → DB | TCP 5432, or the configured PostgreSQL port. Restrict it to the APP source address that PostgreSQL actually sees from the application container. |
| Testers → RiskHub reverse proxy | HTTPS TCP 443 from the approved client networks or VPN. Publish one DNS name for the web UI and API. |
| Reverse proxy → APP | The configured frontend listener, normally TCP 80, when the reverse proxy runs on another host. Restrict the listener to the proxy where possible. See the [TLS configuration](./security-checklist.md#reference-tls-terminating-reverse-proxy). |
| APP → release sources | HTTPS TCP 443 via the approved proxy or mirror as applicable. On GitHub.com use `github.com` for Git over HTTPS, `api.github.com` if using the API, and `ghcr.io` with the applicable package download hosts, such as `pkg-containers.githubusercontent.com`, if pulling from GHCR. Verify a complete image pull from APP. [GitHub download domains](https://docs.github.com/en/actions/reference/runners/self-hosted-runners#accessible-domains-by-function) |
| DB → approved package source | Use the approved OS package mirror for PostgreSQL and its dependencies, or transfer an approved offline package set. Apply the same decision to APP OS packages and Docker Engine. |
| APP → identity provider, when required by the release profile | For Microsoft Entra, allow HTTPS TCP 443 to `login.microsoftonline.com` and `graph.microsoft.com`. Testers' browsers also need access to the Entra sign-in service. [Microsoft identity endpoints](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc) · [Microsoft Graph endpoints](https://learn.microsoft.com/en-us/graph/deployments) |
| Runner → GitHub Actions, when using a runner | Outbound HTTPS TCP 443 to the Actions endpoints required by the workflow. Apply the GitHub tenant's domain list and proxy settings. [Runner communication](https://docs.github.com/en/actions/reference/runners/self-hosted-runners#communication) |

Confirm both hosts can use internal DNS and time synchronization. For GitHub Enterprise Cloud on `*.ghe.com`, use the tenant's Git, API, and registry endpoints and verify any relevant download hosts. If the GitHub organization uses an IP allow list, check the registered egress address of the proxy or deployment host. [GHE.com networking](https://docs.github.com/en/enterprise-cloud@latest/admin/data-residency/network-details-for-ghecom) · [GitHub IP allow lists](https://docs.github.com/en/enterprise-cloud@latest/admin/configuring-settings/hardening-security-for-your-enterprise/restricting-network-traffic-to-your-enterprise-with-an-ip-allow-list)

## 3. Prepare the hosts and release

- Give the operator or runner a dedicated SSH deployment account. Install its public key, provision trusted host keys, and grant the approved service and package operations separately on APP and DB. Configure local SSH aliases for the two hosts and set `ProxyJump` if required. Test both aliases using `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes riskhub-app true` and the same command for `riskhub-db`.
- On APP, prepare the Docker Engine and host tools in the [production quickstart](./production.md#1-prepare-the-host). Check disk space, the frontend bind port, and Docker subnet overlap with private routes. The managed backend and database-task images use `linux/amd64`, so verify platform support before staging images. Prepare protected storage for the operator configuration and secret files.
- Select one compatible release. Use its installer checkout and its backend, backend DB, frontend, and Redis image references pinned by digest. If direct pulls are unavailable, mirror those images to an accessible registry and verify their digest references there. See the [release model](./releasing.md#release-model) and [Docker invocation](./production.md#4-deploy).
- For a private source checkout over HTTPS, a GitHub App installation token scoped to the repository with read permission on Contents is one option. For private images, provision registry read access separately under the applicable organization policy. Human GitHub SSO and RiskHub application sign-in each use their own configuration. [GitHub App authentication](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation) · [Container registry authentication](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-to-the-container-registry)

## 4. Provision PostgreSQL

RiskHub supports PostgreSQL major versions 15 and 16. CI runs the PostgreSQL regression and end-to-end suites against PostgreSQL 15, the local Docker stack and the recorded DORA cutover rehearsals use PostgreSQL 16, and the managed database-task image ships the PostgreSQL 16 client tools. Use a newer major version only after you have verified it yourself. The `pg_dump` and `pg_restore` client tools must be compatible with the server for [identity backup and restore](../security/identity-restore.md#maintenance-and-protected-evidence).

1. **For a fresh DB host**, install the selected PostgreSQL server package using the approved OS repository. Initialize a new cluster only after confirming the service and target data directory are unused. On Rocky Linux 10, an administrator can use the following commands with the distribution packages. Before you initialize the cluster, confirm that the package provides a supported major version, for example with `dnf info postgresql-server`.

   ```bash
   sudo dnf install postgresql-server
   sudo postgresql-setup --initdb
   sudo systemctl enable --now postgresql.service
   ```

   Use the package and service names for the selected distribution. When a cluster already exists, inspect its version and data directory before reuse and preserve its data. [PostgreSQL packages and initialization](https://www.postgresql.org/download/linux/redhat/)

2. Create an empty database with a dedicated login that can own the database and apply RiskHub's migrations. Run these statements as the database administrator in `psql` for a new database. The `\password` command prompts for the password without putting it into the SQL script.

   ```sql
   CREATE ROLE riskhub LOGIN;
   \password riskhub
   CREATE DATABASE riskhub OWNER riskhub;
   ```

3. Configure PostgreSQL to listen on the DB host's internal interface. In `pg_hba.conf`, scope client authentication to the RiskHub database, login, and APP source address. For a database configured for TLS, a rule is `hostssl riskhub riskhub <APP_SOURCE_CIDR> scram-sha-256`. Replace the placeholder with the approved single-host CIDR and place the rule before any matching broader rule. Apply the corresponding firewall rule and restart or reload PostgreSQL as required. [PostgreSQL listener settings](https://www.postgresql.org/docs/16/runtime-config-connection.html) · [Client authentication rules](https://www.postgresql.org/docs/16/auth-pg-hba-conf.html)

   **Database TLS is outside the managed target.** The deployment tooling has no supported way to mount a database CA certificate into the backend containers or to set client TLS options. It does not pass any `PGSSL*` variables. TLS query options in the database URL are not supported either: the migrations reuse the URL with the `psycopg2` driver, which rejects the asyncpg `ssl` option, the asyncpg driver rejects the libpq `sslmode` option, and identity backup and restore refuse URLs with query options. RiskHub's PostgreSQL clients therefore use the default `prefer` behaviour: they use TLS when the server offers it, but they do not verify the server certificate or hostname. A `hostssl` rule forces the APP connection to be encrypted, but it does not authenticate the DB host to RiskHub. If your policy requires verified database TLS or protection against an interposed host, provide it below RiskHub. Use an isolated network segment between APP and DB, or an encrypted and mutually authenticated tunnel between the two hosts, such as IPsec or WireGuard, that ends on APP and DB. Record that control in the deployment inventory.

## 5. Install and verify RiskHub on APP

On APP, prepare the non-secret setup and host-managed secret files as described in the [production quickstart](./production.md#2-create-the-operator-config). Write the database connection to the `database_url` secret file, `/etc/riskhub/secrets/database_url` with the default `--secret-dir`, as a single line: `postgresql+asyncpg://riskhub:<PASSWORD>@db.example.net:5432/riskhub`. The installer requires the `postgresql+asyncpg://` scheme and an explicit host. It rejects the compose placeholder URL and any URL that targets the `@db:` host. Use the DB host's internal name or address, percent-encode reserved characters in the password (for example `@` as `%40`, `:` as `%3A`, `/` as `%2F`, and `%` as `%25`), and add no query options such as `?ssl=`. Use the actual HTTPS origin as `PUBLIC_URL` and the approved proxy settings. For an Entra deployment, complete [the application registration and assignments](./security-checklist.md#authentication) separately from GitHub access. Complete a full pull of the four approved images under the identity and network settings that will run the deployment.

From the matching release checkout on APP, set the four `*_IMAGE` variables to the recorded full image references, each including its `@sha256:` digest. Then run the installer and verification.

```bash
./scripts/install.sh production --target docker \
  --config /etc/riskhub/riskhub.env \
  --secret-dir /etc/riskhub/secrets \
  --backend-image "${BACKEND_IMAGE:?Set BACKEND_IMAGE to a pinned ref}" \
  --backend-db-image "${BACKEND_DB_IMAGE:?Set BACKEND_DB_IMAGE to a pinned ref}" \
  --frontend-image "${FRONTEND_IMAGE:?Set FRONTEND_IMAGE to a pinned ref}" \
  --redis-image "${REDIS_IMAGE:?Set REDIS_IMAGE to a pinned ref}"

./scripts/install.sh verify --mode production --target docker \
  --config /etc/riskhub/riskhub.env \
  --secret-dir /etc/riskhub/secrets
```

The managed deployment checks authenticated PostgreSQL connectivity from a container on APP, then applies the schema migrations and bootstrap before starting the application. Confirm readiness at `/api/v1/readyz` through the HTTPS origin and test sign-in with an assigned account from the intended client network. Record the release, digests, endpoint, and verification results. Before later upgrades, back up PostgreSQL and the required secret material and follow the [migration and recovery guidance](./migrations.md#rollback-posture). [RiskHub verification](./production.md#5-verify)

## Optional GitHub Actions runner

One self-hosted runner on a management host with access to both private hosts is sufficient. Register it with the repository or a runner group granted access to RiskHub. Reserve it for the approved deployment workflow and protected refs, and use a deployment environment restricted to those refs. Provision the SSH key and known-host entries through the operator's secret and trust-management systems. Keep database and application credentials in the protected files on the target hosts. [Runner access controls](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access) · [Deployment environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)

Start with a manually dispatched connection check. On the runner, configure the two SSH aliases from step 3 under the runner service account. Assign the `riskhub-deploy` runner label and create the `riskhub-deploy` environment with the deployment policy before using this example in the operator's repository.

```yaml
name: RiskHub deployment connection check

on: workflow_dispatch

permissions: {}

jobs:
  ssh-check:
    runs-on: [self-hosted, linux, riskhub-deploy]
    environment: riskhub-deploy
    timeout-minutes: 5
    steps:
      - name: Check approved SSH targets
        shell: bash
        run: |
          set -euo pipefail
          for host in riskhub-db riskhub-app; do
            ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10 "$host" true
          done
```

After the check passes, use reviewed, site-managed automation for database provisioning over the DB alias and invoke the same pinned install and verify commands over the APP alias. Prepare the config and secret files before running unattended, then pass the installer's `--yes` flag. Serialize runs against the same environment. On reruns, preserve an initialized cluster and use the documented upgrade path for an existing RiskHub installation. [Installer lifecycle](./reference.md#public-wrapper-commands)
