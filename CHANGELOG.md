# Changelog

## Unreleased

- Redis request bursts beyond 100 concurrent commands per API worker now wait briefly for a free connection instead of failing with `503`; tune the pool with `REDIS_MAX_CONNECTIONS` and `REDIS_POOL_TIMEOUT_SECONDS`.
- Creating an Issue from a Risk, Control, Control execution or KRI that has no department now returns a 409 conflict with error code `issue_source_department_missing` instead of a server error, and the quick-create dialog asks the user to assign a department first.
- With `METRICS_ENABLED=true`, `/metrics` now records HTTP request counts, latencies and sizes per route template; previously a too-broad exclusion pattern left these series empty.
- Upgraded the frontend build and test toolchain to Vite 8 (Rolldown), Vitest 5, jsdom 31, jest-dom 8 and TypeScript 6.0; TypeScript 7 waits for typescript-eslint support. Frontend development now needs Node 24.15 or a later 24.x, which jsdom 31 requires.
- Native identity (RiskHub-managed passwords, MFA and recovery, with no external directory) is now admissible in production, but only with the complete secure profile of [ADR-019 section 4](docs/adr/ADR-019-separate-identity-deployment-methods.md#4-native-production-admission-requires-the-complete-secure-profile): HTTPS `PUBLIC_URL`, a `redis://`/`rediss://` shared security-state backend, an owner-only keyring, two registered recovery approvers, authenticated TLS SMTP with a single sender address and a non-placeholder password file, and an adequate KDF memory budget. Render, preflight and startup refuse an incomplete profile and name each missing item without printing secret values, and diagnostics report `release_admission=refused`; there is no override. See the [native operator guide](docs/deployment/identity-native.md).
- Entra and native are separate deployment methods, selected explicitly once per installation: `./scripts/install.sh production --user-management entra|custom` (a non-interactive fresh install without it fails before writing files). Configuration keys or secret files of the other method are refused by name at render, preflight and startup; a native runtime refuses every Entra-method key, including `AUTH_SSO_*`, `GRAPH_TIMEOUT_SECONDS`, `AD_DEPROVISION_CHECK_INTERVAL_MINUTES` and `BOOTSTRAP_*_EXTERNAL_ID`. There is no hybrid or fallback production method and no in-place switch between methods ([ADR-019](docs/adr/ADR-019-separate-identity-deployment-methods.md)).
- `scripts/deploy.sh init` and `secrets-init` no longer default a new installation to Entra: pass `--user-management entra|custom` (ADR-019). The Linux release bundle now ships the native operator template `riskhub-native.env.example` beside the Entra template.
- Native MFA policy: `LOCAL_MFA_POLICY=required` is the default and requires every account to enroll a factor; `--mfa-policy optional` (`LOCAL_MFA_POLICY=optional`) permits password-only sign-in, including for administrators. An account with a confirmed factor must always present it under either policy.
- Support responsibility for native accounts sits with the operating organization: its administrators verify identity for assisted recovery, the two independent recovery approvers hold their private keys, and the organization runs the SMTP relay and keeps backups and key escrow ([recovery runbook](docs/security/identity-recovery.md)). RiskHub records recovery references but cannot prove that out-of-band identity checks happened. Project support routing is unchanged ([SUPPORT.md](SUPPORT.md)).
- Versionless legacy bearer tokens are no longer honored in production; affected users must sign in again ([ADR-018](docs/adr/ADR-018-identity-foundations.md)).
- Identity-safe restore always creates new JWT signing authority and invalidates prior sessions, grants, recovery codes and delivery envelopes. An unplanned restore quarantines every restored account and removes old native passwords and factors, which then require recovery; unsigned or older-format backups are refused ([identity-safe restore](docs/security/identity-restore.md)).
- Downgrades are not supported: rollback never downgrades the database, the identity migrations refuse destructive credential loss on downgrade, and native Docker rollback requires all four pinned artifacts of a compatible release. If no compatible build is available, stay in maintenance and roll forward. The native rollout order is in the [native guide](docs/deployment/identity-native.md#8-rollout-runbook).
- Release evidence for this change skips real Microsoft Entra tenant journeys and Linux deployment/runtime journeys by owner decision ([ADR-019 section 5](docs/adr/ADR-019-separate-identity-deployment-methods.md#5-release-parity-treats-the-methods-as-separate-lanes)); Entra contract regressions and Linux packaging/static checks still run. Rehearse those environments yourself before relying on them.
- Past 9 unread notifications the bell is announced as "Notifications, more than 9 unread", matching its "9+" badge, with the exact unread count as its description.
- Fixed `alembic upgrade head` failing with `invalid interpolation syntax` when the database URL password contains percent-encoded characters such as `%40`.
- Corrected Dashboard summary export parity, quarterly comparison evidence, Dashboard freshness/cue semantics, department aggregation labels, Risk detail headings, and Issue evaluation-date export wording.
- Evidence generated before these fixes cannot be retroactively repaired. Regenerate Dashboard and Issue exports when current-state evidence is acceptable; do not treat a regenerated Issue export as a reconstruction of past register rows.

## v0.1.0

- Prepared the first public release notes for self-hosted RiskHub evaluation.
- Refreshed the public repository landing page with trust badges, a top-level product visual, clearer local demo expectations, and evaluator-focused positioning.
- Added support routing, GitHub dependency update automation, and private vulnerability reporting guidance.
- Kept release publication gated by the existing release workflow and release parity checks.

## v0.0.0-internal

- Initial internal baseline before public tagged releases.
