# Native identity deployment method (RiskHub-managed users)

> **Last Updated**: 2026-12-15
> **Audience**: Production administrators

Back to: [Deployment README](./README.md) · Decision record: [ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md)

RiskHub supports two identity deployment methods. Each installation uses exactly
one, chosen explicitly at install time. This guide covers the **native** method:
invite-only accounts whose passwords, MFA and recovery RiskHub manages, with no
external directory. The Microsoft Entra method has its
[own guide](./identity-entra.md). The two are never mixed in one installation.

The general install/upgrade/rollback flow for both targets is in
[production.md](./production.md); this guide adds what is specific to the native
method. The config key contract is in [reference.md](./reference.md#native-installation-and-bootstrap).

## Release evidence and its limits

Native production admission is available only for the complete secure profile
described below. Release evidence skips real Linux deployment/runtime journeys by
owner decision ([ADR-019 §5](../adr/ADR-019-separate-identity-deployment-methods.md#5-release-parity-treats-the-methods-as-separate-lanes)); Linux packaging and
static/render checks still apply. Treat native Linux runtime behavior as unverified
by release evidence and rehearse it in your own non-production environment first.
The native Docker lanes prove zero Microsoft identity/Graph egress with the
candidate images on an isolated network whose DNS and outbound traffic are blocked
([TESTING](../TESTING.md#native-negative-network-lanes)); your own firewall policy
remains yours to enforce.

The full [Docker operator audit](../TESTING.md#native-docker-operator-audit) also
rehearses the required-MFA profile through the managed proxy. It checks the public
HTTPS boundary after deploy, upgrade and compatible rollback. You still need to
verify SMTP delivery and the initial Admin and CRO enrollments at your site.

These documents do not authorize any production deployment; follow your normal
change approval.

## 1. Select the method

Fresh installation (Docker shown; Linux takes `--bundle`/`--bundle-sha256` instead of images):

```bash
./scripts/install.sh production --target docker \
  --user-management custom --mfa-policy required \
  --backend-image ghcr.io/<owner>/riskhub-backend:v1.2.3@sha256:<64-hex-digest> \
  --backend-db-image ghcr.io/<owner>/riskhub-backend-db:v1.2.3@sha256:<64-hex-digest> \
  --frontend-image ghcr.io/<owner>/riskhub-frontend:v1.2.3@sha256:<64-hex-digest> \
  --redis-image ghcr.io/<owner>/riskhub-redis:v1.2.3@sha256:<64-hex-digest>
```

- `--user-management custom` selects the native method; it records
  `AUTH_MODE=password` and `DIRECTORY_PROVIDER=none`. An unattended fresh install
  without `--user-management` fails before writing files.
- `--mfa-policy required` (default) requires every account to enroll a factor;
  `optional` permits password-only accounts, including admins. Accounts with a
  confirmed factor must always present it.
- Reruns and upgrades read the recorded method and policy; omit both flags. A
  conflicting flag is refused.

The advanced interface is `./scripts/deploy.sh init --target docker|linux --user-management custom [--mfa-policy optional]`.

## 2. Configure only native inputs

Start from `scripts/deploy/templates/riskhub-native.env.example`. Set the HTTPS
`PUBLIC_URL`, distinct `BOOTSTRAP_ADMIN_EMAIL`/`BOOTSTRAP_CRO_EMAIL`, SMTP host,
port, `LOCAL_SMTP_SECURITY=starttls|tls`, sender and username, and a
`LOCAL_KDF_MEMORY_BUDGET_MIB` of at least 128 MiB per `API_WORKERS`.

Managed preflight uses the runtime proxy policy: configure exact proxy hops or narrow
dedicated proxy subnets. Broad trust such as `0.0.0.0/0`, `::/0`, whole private ranges
or a broad Docker-derived default is refused before runtime files are replaced.

Do **not** add any `ENTRA_*`, `AUTH_SSO_*`, `AD_DEPROVISION_*`, `GRAPH_*` or
`BOOTSTRAP_*_EXTERNAL_ID` key, even with a harmless value. Render, preflight and
startup refuse the configuration and name each offending key.

## 3. Prepare the protected secret directory

Shared files: `database_url`, `secret_key`, `redis_password` (one line; spaces,
quotes, `#` and backslashes are allowed).

Native files (created once by `init`/`secrets-init`, never replaced on resume):

| File | Contents |
|---|---|
| `local_auth_keyring` | Independent random `delivery`, `totp`, `action` keys ([format](../security/identity-local-credentials.md)) |
| `local_recovery_approvers` | At least two independent approver **public** keys ([registration](../security/identity-recovery.md#privileged-or-last-admin-recovery)); the initial empty file is intentionally unusable |
| `local_smtp_password` | SMTP authentication secret; replace the `CHANGE_ME_` placeholder |
| `local_password_blocklist`, `local_smtp_ca` | Optional; referenced by `LOCAL_PASSWORD_BLOCKLIST_FILE` / `LOCAL_SMTP_CA_FILE` |

Keep native files owner-only (normally `0400`), owned by service UID 10001 (Docker)
or the configured Linux service user.

### Password blocklist

RiskHub keeps its packaged, provenance-reviewed common-password list unchanged, but
at the 15-character minimum it blocks almost nothing: only 1 of its 10,000 entries is
long enough to be a valid password. **Your additions are the primary blocklist
control.** To add them:

1. Create `local_password_blocklist` in the protected secret directory: UTF-8, one
   blocked password per line, at most 4 MB. Matching is exact and case-sensitive, so
   list each variant; entries shorter than 15 characters can never match. Good
   candidates: your organization, product and site names as passphrases, predictable
   season/year phrases, and 15+ character entries filtered offline from a breach
   corpus you maintain. Keep the file owner-only like the other native files.
2. Uncomment `LOCAL_PASSWORD_BLOCKLIST_FILE` in the operator config (the template
   shows the path) and apply it through the normal `deploy.sh preflight` and
   `deploy`/`upgrade`; preflight and startup refuse a file that is not a readable
   regular file.
3. Later edits to the same file apply to the next password set or reset (the list is
   read each time); existing passwords are never invalidated by a new entry.

Details: [native credentials](../security/identity-local-credentials.md#passwords-and-admission). Private approver keys never belong on this
server. The directory must not contain `entra_client_secret` or
`entra_client_certificate_private_key`; move any such file out of the protected
directory before rendering.

## 4. Secure-profile admission

The renderer (`admit-release`, `secrets-check`, `write-runtime`), preflight
(`validate-profile`, candidate `scripts.identity_preflight`) and API/scheduler
startup apply the same check. Startup refuses to run unless all of these hold; the
error names every missing item without printing secret values:

- `DEBUG=false`, `MOCK_AUTH_ENABLED=false`, strict refresh claims, 30/15-minute access
  lifetimes, explicit hosts/origins and proxies, strong `SECRET_KEY`;
- `PUBLIC_URL` is an HTTPS origin present in `CORS_ORIGINS` and `ALLOWED_HOSTS`;
- the shared Redis security-state backend is configured as one `redis://` or
  `rediss://` URL with a host, an optional port in 1–65535 and percent-encoded
  userinfo (blank, `memory://`, scheme-less values and an unencoded `#`, `/`, `?` or
  space in the password are refused). The renderer percent-encodes the
  `redis_password` file for you, and preflight checks `REDIS_URL_FILE` with the
  same rule as startup;
- a valid owner-only keyring, two independent recovery approvers, authenticated TLS
  SMTP with a non-blank host and username (no control, invisible formatting or
  non-ASCII space characters, and no whitespace in the host), a single sender address
  (`name@example.com`, no display name) and a populated password file (blank,
  `CHANGE_ME` scaffold or known weak values such as `changeme` or `password` are
  refused in any letter case, even behind a byte-order mark or invisible
  characters), and loadable optional CA/blocklist files;
- the KDF budget covers two 64-MiB Argon2id slots per API worker.

Blank values count as unset. The full list and its sources are in ADR-019
section 4. There is no override flag.

## 5. Bootstrap the initial Admin and CRO

Fresh installs migrate, bind the installation, then create pending Admin/CRO
invitations in a protected `handoff/` directory beside the runtime directory.
Deliver each handoff privately; recipients choose their own passwords and complete
the selected MFA policy. Bootstrap never resets a completed account. Interrupted
installs resume with the same command and inputs. See the
[bootstrap contract](../security/identity-bootstrap.md).

Before services are replaced, the candidate DB package checks the binding, schema
revision, supported password hashes and decryption with the retained keys. The DB
image bootstraps as UID 10001; Linux uses the application service user. If failure
occurs after grants commit, inspect bootstrap status before retrying; only the explicit
maintenance reissue/abort commands change handoffs. Never delete runtime identity
files or handoffs to make an installation look fresh.

`install.sh verify` requires completed Admin/CRO enrollment and working delivery.

## 6. Operate

- `install.sh status|doctor --mode production --target docker|linux [--json]` report
  the method, MFA policy, `external_directory=not_applicable`, security availability,
  delivery state, onboarding and `release_admission` (`available` or `refused`).
  `doctor --deep` probes SMTP TLS/login without sending mail.
- Changing `LOCAL_MFA_POLICY` is an explicit config edit followed by a consistent
  restart of every worker. Moving to `required` rejects existing password-only
  sessions; see [session implications](../security/identity-local-credentials.md#session-lifetime-and-revocation).
- `doctor --repair` may restart valid runtimes and reconstruct metadata, but never
  regenerates secrets, changes the method or policy, resets passwords/factors,
  unsuspends accounts or bypasses recovery approvals.
- Back up PostgreSQL and the full retained keyring plus JWT/Redis/SMTP files before
  upgrades; keep approver public-key registration and handoffs protected. Never paste
  handoffs, passwords or secret file contents into support logs.
- Key rotation, approver changes and lost-factor recovery follow the
  [recovery runbook](../security/identity-recovery.md).
- Backup/restore follows [identity-safe restore](../security/identity-restore.md);
  restore always replaces JWT signing authority.

## 7. Upgrade, rollback and switching

Upgrades keep the recorded method and policy; the candidate DB package checks the
binding, schema, password hashes and key decryptability before writers stop.
Native Docker rollback uses `upgrade` with all four pinned artifacts of a compatible
release. Rollback never downgrades the database; if a compatible build is
unavailable, stay in maintenance and roll forward.

Switching to the Entra method is not an in-place operation. Upgrades refuse a
changed `AUTH_MODE`/`DIRECTORY_PROVIDER`, and startup refuses a database bound to
the other method. A move between methods is a separately governed maintenance
migration (ADR-019 section 6); never switch methods, disable MFA or restore old
sessions to recover availability.

## 8. Rollout runbook

Use this order for a native fresh install or same-method upgrade. Each step must
pass before the next one starts; on any failure keep writers stopped and traffic
closed, then fix forward. The commands are the ones documented in
[production.md](./production.md), [identity foundations](../security/identity-foundations.md)
and [identity-safe restore](../security/identity-restore.md); run the
`python -m scripts.*` maintenance commands through the installed DB-task image or
DB virtual environment exactly as those guides describe. Docker is shown; Linux
uses `--target linux` with `--bundle`/`--bundle-sha256`.

1. **Verified backups, security checkpoint and key escrow.** On an existing
   installation, stop traffic and writers, then create and verify a signed identity
   backup against a separate empty validation database:

   ```bash
   python -m scripts.identity_restore --maintenance-confirmed backup \
     --dump /secure/backups/installation.dump --manifest /secure/backups/installation.json \
     --evidence-key-file /secure/evidence/key --application-identity /secure/evidence/application.json
   python -m scripts.identity_restore --maintenance-confirmed verify-backup \
     --dump /secure/backups/installation.dump --manifest /secure/backups/installation.json \
     --evidence-key-file /secure/evidence/key --installation-id INSTALLATION_UUID \
     --validation-database-url-file /secure/evidence/validation-database-url
   ```

   Escrow the full retained `local_auth_keyring`, the recovery approver public-key
   registration and the shared/native secret files through your key-escrow process,
   separately from the database dump and from the restore evidence key. Never escrow
   approver private keys on this server, and never reinstate an old JWT signing
   secret from escrow: a restore always creates new signing authority. Record
   `./scripts/install.sh status --mode production --target docker --json`
   (method, MFA policy, `release_admission`) as the pre-change record. A fresh
   install has no prior data; take the first verified backup after step 4.
2. **Maintenance, migration and binding.** Run preflight, then the managed lifecycle
   command, which reruns preflight and stops the managed API and scheduler before
   migrations. You must also stop extra replicas, jobs and external writers:

   ```bash
   ./scripts/deploy.sh preflight --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
   ./scripts/install.sh upgrade --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets \
     --backend-image ghcr.io/<owner>/riskhub-backend:v1.2.4@sha256:<64-hex-digest> \
     --backend-db-image ghcr.io/<owner>/riskhub-backend-db:v1.2.4@sha256:<64-hex-digest> \
     --frontend-image ghcr.io/<owner>/riskhub-frontend:v1.2.4@sha256:<64-hex-digest> \
     --redis-image ghcr.io/<owner>/riskhub-redis:v1.2.4@sha256:<64-hex-digest>
   ```

   A fresh install (`./scripts/install.sh production ... --user-management custom`,
   section 1) initializes and verifies the native binding after migrations. An
   upgrade keeps the recorded binding; the candidate DB package checks binding,
   schema revision, password hashes and key decryption before services are
   replaced. A populated unbound database is refused; native has no adoption path.
   Confirm the binding with `python -m scripts.identity_installation verify`.
3. **Consistent workers.** Every API worker and the scheduler run the same release,
   the same rendered runtime files and the same `LOCAL_MFA_POLICY`. After a restore
   or signing-file change, recreate all API and scheduler containers. Check:

   ```bash
   ./scripts/install.sh status --mode production --target docker --json
   ./scripts/install.sh doctor --mode production --target docker --deep
   ```

   Both must report the native method, the intended MFA policy and
   `release_admission=available`; `--deep` probes SMTP TLS/login without sending mail.
4. **Initial admin proof.** Fresh installs deliver the Admin/CRO handoffs
   (section 5) and wait for both to complete enrollment under the selected policy;
   `./scripts/install.sh verify --mode production --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets`
   requires that and working delivery. Prove that the initial Admin can sign in
   with the expected access. After a restore, also run
   `python -m scripts.identity_restore verify-cutover`; if it reports
   `administrator_recovery_required=true`, keep ordinary admission closed and finish
   existing-admin recovery and review first.
5. **Bounded business smoke.** Run the packaged smoke check, then a short, pre-agreed
   set of read and write checks by the proven Admin only:

   ```bash
   ./scripts/deploy.sh smoke --target docker --config /etc/riskhub/riskhub.env --secret-dir /etc/riskhub/secrets
   ```

   After a restore, include the negative checks in
   [identity-safe restore](../security/identity-restore.md#resume-and-compatible-rollback)
   (old access and refresh tokens are rejected).
6. **Reopen.** Only then reopen ordinary user traffic and any external writers you
   stopped, and record the result with your change approval. If a step cannot pass,
   stay in maintenance and roll forward (section 7); never reopen by switching
   methods, disabling MFA, restoring default passwords or reviving old sessions.
