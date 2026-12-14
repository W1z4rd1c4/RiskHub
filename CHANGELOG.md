# Changelog

## Unreleased

- Redis request bursts beyond 100 concurrent commands per API worker now wait briefly for a free connection instead of failing with `503`; tune the pool with `REDIS_MAX_CONNECTIONS` and `REDIS_POOL_TIMEOUT_SECONDS`.
- Creating an Issue from a Risk, Control, Control execution or KRI that has no department now returns a 409 conflict with error code `issue_source_department_missing` instead of a server error, and the quick-create dialog asks the user to assign a department first.
- With `METRICS_ENABLED=true`, `/metrics` now records HTTP request counts, latencies and sizes per route template; previously a too-broad exclusion pattern left these series empty.
- Upgraded the frontend build and test toolchain to Vite 8 (Rolldown), Vitest 5, jsdom 31, jest-dom 8 and TypeScript 6.0; TypeScript 7 waits for typescript-eslint support. Frontend development now needs Node 24.15 or a later 24.x, which jsdom 31 requires.
- `scripts/deploy.sh init` and `secrets-init` no longer default a new installation to Entra: pass `--user-management entra|custom` (ADR-019). The Linux release bundle now ships the native operator template `riskhub-native.env.example` beside the Entra template.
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
