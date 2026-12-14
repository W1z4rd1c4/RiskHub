# ADR-019 Separate Entra and Native Identity Deployment Methods

## Status

Accepted 2026-12-14 (repository owner decision), delivered under #208 of umbrella
#192. Extends [ADR-018](./ADR-018-identity-foundations.md); preserves the
[ADR-011](./ADR-011-auth-scheme-and-session-model.md) session model unchanged.

## Context

Issues #193–#207 delivered the two production identity profiles: Microsoft Entra
(`microsoft_sso`/`graph`) and RiskHub-managed native users (`password`/`none`).
ADR-018 kept `enforce_identity_release_admission` closed for the native profile until
#208, the only ticket allowed to remove that guard. On 2026-09-26 the owner amended
#208: real Entra tenant journeys and Linux deployment/runtime journeys are
**SKIPPED_BY_OWNER** for this delivery; existing Entra contract regressions and Linux
packaging/static checks still apply, and release evidence must disclose the omissions.

On 2026-12-14 the owner decided to implement #208 **and keep the deployment methods
separate**. The renderer already rejected Entra inputs for native installs, but an
Entra installation silently ignored native `LOCAL_*` configuration and native secret
files, native runtime files carried Entra-only keys, and release parity had no
profile dimension. This ADR makes the separation a contract instead of a convention.

## Decision

### 1. Two deployment methods, exactly one per installation

| Contract | Entra method | Native method |
| --- | --- | --- |
| Installer choice | `--user-management entra` | `--user-management custom` (`--mfa-policy required\|optional`) |
| Canonical tuple (`IDENTITY_PROFILE_CHOICES`) | `AUTH_MODE=microsoft_sso`, `DIRECTORY_PROVIDER=graph` | `AUTH_MODE=password`, `DIRECTORY_PROVIDER=none` |
| Operator config template | `scripts/deploy/templates/riskhub.env.example` | `scripts/deploy/templates/riskhub-native.env.example` |
| Operator guide | [identity-entra.md](../deployment/identity-entra.md) | [identity-native.md](../deployment/identity-native.md) |
| Production admission | Existing Entra contract | Complete secure native profile (section 4) |

"Native" is the method name in documentation; `custom` remains the shipped installer
and profile value from #204. There is no hybrid production method: `hybrid_dev`,
`ad_emulator`, `auto` directory selection, demo personas, mock headers and debug mode
stay non-production, and no outage falls back to the other method.

### 2. Selection is explicit and recorded once

- A fresh public install selects the method explicitly: the interactive prompt has
  no default, and a non-interactive fresh install (`--yes` or no TTY) without
  `--user-management` fails before any file is written.
- After the operator config exists, its `AUTH_MODE`/`DIRECTORY_PROVIDER` tuple is the
  only selector. A conflicting `--user-management` or `--mfa-policy` is refused.
  A legacy config that omits the tuple keeps its historical Entra meaning.
- `--mfa-policy` is accepted only with the native method. Neither
  `USER_MANAGEMENT_MODE` nor `AUTH_PROVIDER` may be persisted.

### 3. Each method owns its configuration and secret files

`app.core.production_contract` is the single source:

- `IDENTITY_METHOD_CONFIG_KEYS["entra"]`: `ENTRA_*` (tenant, client, credential
  references, thumbprint, fingerprint, discovery URL, business-role attribute, allowed
  domains, clock skew, JIT), `AUTH_SSO_*`, `AD_DEPROVISION_CHECK_INTERVAL_MINUTES`,
  `GRAPH_TIMEOUT_SECONDS`, `BOOTSTRAP_ADMIN_EXTERNAL_ID`, `BOOTSTRAP_CRO_EXTERNAL_ID`.
- `IDENTITY_METHOD_CONFIG_KEYS["custom"]`: every `LOCAL_*` key (MFA policy, keyring,
  recovery approvers, password blocklist, KDF budget, SMTP host/port/security/sender/
  username/password file/CA/timeout).
- `IDENTITY_METHOD_SECRET_FILES`: Entra owns `entra_client_secret` and
  `entra_client_certificate_private_key`; native owns `local_auth_keyring`,
  `local_recovery_approvers`, `local_smtp_password`, `local_password_blocklist` and
  `local_smtp_ca`.
- Shared keys (public origin, hosts, proxies, workers, bootstrap emails, telemetry)
  and shared secrets (`database_url`, `secret_key`, `redis_password`) belong to both.

`foreign_identity_method_inputs(method, config, secret_files)` returns the **names**
(never values) of the other method's non-empty keys and present secret files. A
mismatch fails closed at three independent layers, each naming the offending input:

1. **Render** (`scripts/deploy/lib/render.py`: `show-json`, `write-runtime`,
   `validate-profile`, `admit-release`): the operator config and
   secret directory are checked before any runtime file is written. Rendered
   `backend.env`/`metadata.env` contain only shared keys plus the selected method's
   keys; native output has no `ENTRA_*`, `AUTH_SSO_*` or deprovisioning keys and Entra
   output has no `LOCAL_*` keys.
2. **Preflight** (`scripts/prod/lib/preflight.sh` and the candidate
   `scripts.identity_preflight`): re-validates the rendered runtime through the same
   renderer, requires the Entra-only invariants exactly for Entra and their absence for
   native, and checks that native secret paths point into the protected directory.
3. **Startup** (`validate_settings_for_runtime` → `resolve_identity_profile`):
   an Entra runtime with any configured native setting, or a native runtime with any
   Entra setting, refuses to start (DEBUG=false). The installation binding (ADR-018)
   independently refuses a database bound to the other method.

An empty or whitespace-only value is treated as unset so that a method's own template
may carry blank optional keys; it never makes a foreign key acceptable when populated.

### 4. Native production admission requires the complete secure profile

The #208 guard is removed only for the complete secure native profile. `enforce_identity_release_admission(profile, settings)`
admits Entra unchanged and admits native only when
`native_secure_profile_violations` is empty. Every violation is reported by name
without secret material, at render (`admit-release`, `DeploySecrets.validate`),
preflight, diagnostics (`release_admission=refused`) and startup. Requirements:

1. Shared production floor (unchanged): `DEBUG=false`, `MOCK_AUTH_ENABLED=false`,
   strict refresh claims, 30/15-minute access lifetimes, explicit non-wildcard
   `ALLOWED_HOSTS`/`CORS_ORIGINS`, exact trusted proxies, strong `SECRET_KEY`, external
   PostgreSQL, installation binding and restore admission.
2. Tuple `password`/`none`; no Entra, emulator, JIT or email-link configuration.
3. `PUBLIC_URL` is an HTTPS origin (no path, credentials, query or fragment), listed in
   `CORS_ORIGINS`, with its host in `ALLOWED_HOSTS`.
4. `REDIS_URL` configures the shared security-state backend (rate limits, lockout,
   challenge/replay state fail closed). It must be one `redis://` or `rediss://` URL
   token (no whitespace, control or format characters) with a host, an optional
   port in 1–65535 and percent-encoded userinfo; an unencoded `#`, `/`, `?` or space
   in the password and any other scheme (for example `memory://`) are refused. The
   renderer percent-encodes the protected `redis_password` (one line; spaces, quotes,
   `#` and backslashes are allowed and the Redis service writes it to `redis.conf`
   as a quoted string), and render (`DeploySecrets.validate` on the rendered URL),
   preflight (`render.py validate-redis-url` on `REDIS_URL_FILE`) and startup apply
   the same rule, `production_contract.valid_redis_url`. Render and preflight apply
   it to both methods.
5. `LOCAL_MFA_POLICY` is `required` (default) or `optional` (owner amendment of
   2026-09-12); confirmed factors are enforced under either policy.
6. `LOCAL_AUTH_KEYRING_FILE` is an owner-only regular file with independent active
   `delivery`, `totp` and `action` keys.
7. `LOCAL_RECOVERY_APPROVERS_FILE` registers at least two independent, accountable
   recovery approver public keys (#201).
8. SMTP delivery (#198): host, sender address, username and an owner-only, populated
   `LOCAL_SMTP_PASSWORD_FILE`; `LOCAL_SMTP_SECURITY` is `starttls` or `tls` (plaintext
   is unrepresentable); an optional `LOCAL_SMTP_CA_FILE` must load.
   `LOCAL_SMTP_SENDER` is one bare ASCII addr-spec (`local@domain`, no display name or
   angle brackets) whose domain has at least two DNS labels and an alphabetic top-level
   label. The password placeholder check NFKC-normalizes the file, ignores a
   byte-order mark and other format characters (Unicode category Cf, such as
   zero-width or soft-hyphen characters), trims it and compares it casefolded: it is
   refused when blank, when it starts with `change_me`, or when it equals a known weak
   value (`production_contract.KNOWN_WEAK_SECRET_KEYS`, including `changeme` and
   `password`). `LOCAL_SMTP_HOST` is a single token without whitespace and
   `LOCAL_SMTP_USERNAME` is non-blank; neither may contain control, format,
   line/paragraph separator or non-ASCII space characters, and a whitespace-only value
   counts as unset.
9. `LOCAL_KDF_MEMORY_BUDGET_MIB` covers two 64-MiB Argon2id slots per API worker (#197).
10. An optional `LOCAL_PASSWORD_BLOCKLIST_FILE` must be a readable regular file; the
    packaged blocklist and the 15–128 code-point policy are not configurable.
11. Fixed, non-configurable floors (`production_contract` constants): invitations
    24 h, reset 30 min, partial challenge 5 min, absolute full-authentication age 8 h
    through refresh (#199), and the ADR-018 lock and revocation contracts.

There is no environment override, `--force` flag or debug bypass. Removing a
requirement requires amending this ADR.

### 5. Release parity treats the methods as separate lanes

Release evidence is a matrix of lanes `<method>-<target>[-<mfa_policy>]`:
`entra-docker`, `entra-linux`, `custom-docker-required`, `custom-docker-optional`,
`custom-linux-required`, `custom-linux-optional`. Each lane renders through its own
template and secret layout, runs the shared security baseline plus its method branch,
and records exactly one status: `PASS`, `FAIL`, `INFRA_BLOCKED` or
`SKIPPED_BY_OWNER`. A skipped or blocked lane is never reported as `PASS`.

Per the 2026-09-26 amendment: real-tenant journeys in both Entra lanes and runtime
journeys in all Linux lanes are `SKIPPED_BY_OWNER` with that reference; Entra
stubbed-Graph contract regressions and Linux render/packaging/static checks still run
and are recorded separately. Native Docker lanes for both MFA policies are mandatory
and must include the negative-network assertion of zero Microsoft identity/Graph
connection attempts. No lane exercises both methods in one deployment.

### 6. Switching methods is an explicit maintenance project

There is no in-place switch. `validate-transition` refuses a change of `AUTH_MODE`,
`DIRECTORY_PROVIDER` or `ENTRA_TENANT_ID` against the installed runtime; the
installation binding refuses the database at startup; foreign inputs fail closed as
above. Moving to the other method is a separately governed maintenance migration (the
umbrella #192 design: verified backup and identity mapping, no email auto-linking,
target-admin proof, quiesced writers, atomic new binding and invalidation of every
prior session and recovery artifact). It is not automated in v1. Changing the native
MFA policy is an explicit, documented configuration edit within the native method.

## Alternatives Rejected

- One combined template carrying both key sets: rejected; it invites silent mixing.
- Renaming the installer value to `--identity native`: rejected; it would create a
  second spelling of a shipped selector. Documentation uses "native" for `custom`.
- A hybrid or fallback production profile: rejected by #192 and the owner decision.
- Keeping the #208 guard and documenting native as unsupported: rejected by the owner
  decision; the guard now enforces the secure profile instead of refusing everything.

## Migration Impact

Existing Entra installations are unaffected unless their config or secret directory
contains native inputs, which now fail closed with the offending names; remove them
or move them out of the protected directory. Native runtime files rendered by earlier
candidates carried Entra-only keys and are re-rendered on upgrade. Non-interactive
fresh installs must now pass `--user-management`.

## Rollback Strategy

Reverting the admission change restores Entra-only admission; a native installation
then refuses to start rather than running with partial controls. Follow the native
rollback and restore rules in ADR-018 and the native operator guide: keep a compatible
build or enter maintenance and roll forward; never switch methods, disable MFA or
revive sessions to restore availability.

## Invariant Tests

- `tests/backend/pytest/test_identity_foundations.py`: native admission requires the
  complete secure profile and refuses each incomplete variant; foreign settings fail.
- `tests/backend/pytest/test_production_contract_docs.py`: runtime startup admits the
  complete native profile and refuses incomplete or mixed configuration.
- `tests/backend/pytest/test_native_deploy_contracts.py`:
  `test_each_method_renders_only_its_own_keys` renders both methods for both targets
  and checks each runtime carries only its own keys;
  `test_entra_method_refuses_native_configuration`,
  `test_native_method_refuses_entra_configuration_by_name` and
  `test_entra_method_refuses_native_secret_files` (plus the native `entra_client_secret`
  refusal of `test_native_secret_scaffold_preserves_files_but_render_refuses_entra_secrets`)
  prove foreign keys and secret files fail by name before output. The Entra
  inputs reuse the `test_deploy_renderer_contracts.py` fixture writers.
- `REDIS_URL` and native text rules (section 4, items 4 and 8):
  `test_identity_foundations.py` (`test_redis_url_with_invalid_port_or_unencoded_userinfo_is_refused`,
  `test_native_text_with_invisible_characters_is_refused`,
  `test_disguised_or_weak_smtp_passwords_are_refused`), `test_native_deploy_contracts.py`
  (`test_rendered_redis_url_encodes_the_password_for_the_runtime`,
  `test_preflight_refuses_a_redis_url_file_the_runtime_would_refuse`) and
  `test_deploy_renderer_contracts.py`, whose redis.conf writer tests require the
  password the Docker entrypoint and Linux unit configure to equal the one the
  rendered URL sends.
- `tests/backend/pytest/test_install_script_contracts.py`: fresh non-interactive
  installs require an explicit method.
- `tests/backend/pytest/test_native_negative_network.py`: every native journey, in
  the backend images for the `custom-docker-*` lanes, makes zero Microsoft
  identity/Graph connection attempts; `tests/frontend/e2e/native-sessions.spec.ts`
  and `native-policy-transition.spec.ts` verify login, MFA, policy change and session
  revocation under both MFA policies.
- `tests/backend/pytest/test_deploy_cli_contracts.py`: `deploy.sh init` and
  `secrets-init` refuse a new installation without `--user-management`.
