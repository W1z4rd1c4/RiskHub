# Project State Snapshot: RiskHub

> **Authority boundary:** This file is a versioned technical snapshot for the
> commit that contains it. It is not a live delivery tracker. Current scope,
> assignment, priority, blocking, review state, acceptance evidence, and closure
> must be read from the applicable GitHub Issue, pull request, or Project item.
> See [`docs/DOCUMENTATION_OWNERSHIP.md`](../docs/DOCUMENTATION_OWNERSHIP.md).

## Product Context

RiskHub is an enterprise risk-management platform for insurance companies. Its
core product scope includes control and risk registers, KRIs, vendors,
approvals, reporting, role-based access, dashboards, localization, and
Docker/Linux deployment.

## Versioned Position Snapshot

The historical planning material consolidated into this snapshot described:

- milestone intent: `v1.0 MVP`;
- broad completion of the foundation, catalog, dashboard, reporting, testing,
  governance, issue, assessment, deployment, vendor, localization, audit, and
  architecture-deepening waves;
- historically deferred work in Phase 19 and Phase 70;
- a historical `2/3` snapshot for the standalone Phase 90 AD Emulator;
- Phase 254 architecture deepening recorded on 2026-05-03.

These statements are historical context only. They confer no current assignment,
priority, blocker, review, completion, or execution state.

## Where Detail Lives

- Product and repository context: [`PROJECT.md`](./PROJECT.md)
- Commit-scoped roadmap intent: [`ROADMAP.md`](./ROADMAP.md)
- Historical plans and summaries: [`phases/README.md`](./phases/README.md)
- Repository map: [`codebase/STRUCTURE.md`](./codebase/STRUCTURE.md)
- Architecture map: [`codebase/ARCHITECTURE.md`](./codebase/ARCHITECTURE.md)
- Durable decisions: [`docs/adr/`](../docs/adr/)
- Live delivery state: GitHub Issues, pull requests, and Projects

## Reconciliation Rule

When this snapshot differs from a live GitHub item, GitHub controls delivery
state. When it differs from code, tests, migrations, or runtime configuration,
those artifacts establish implemented behavior for the referenced commit. A
future planning reconciliation may update this file, but must not use it as a
substitute for live work tracking.

## Identity implementation snapshot (2026-09-12)

The identity foundation adds typed provider contracts, explicit installation/tenant
binding, separate local suspension and shared authority invalidation. Native policy
supports required MFA by default and explicit optional MFA; confirmed factors remain
required. Runtime credentials, UI/installer delivery and release admission are tracked
in #192's groups. This commit-scoped note does not assert issue closure or production
availability. See [identity foundations](../docs/security/identity-foundations.md).

The native credential layer now implements Argon2id, invite-only enrollment, optional
or required MFA on shared sessions, and user password change/reset plus verified email
changes. SMTP delivery uses the outbox and native startup requires Redis even in debug.
Factor replacement, restricted assisted/offline recovery and key rotation extend that
layer, with recovery-pending accounts denied ordinary authority. Full native UI/installer
and production acceptance remain subsequent groups;
see [native credentials](../docs/security/identity-local-credentials.md).

Implementation context (#202): native external-directory admission, identity capability metadata and disabled-directory diagnostics are implemented in the current candidate; managed installer/bootstrap/UI release and live closure remain governed by their GitHub delivery items.

Implementation context (#203): native bootstrap persists exact initial Admin/CRO principals, protected grant handoff/resume/reissue and permanent enrollment completion. Existing transport packaging includes the narrow command; managed profile selection and native production admission remain #204/#208.

Implementation context (#204): shared Docker/Linux rendering supports the canonical identity tuple and both native MFA policies, protected file selection, pre-replacement compatibility inspection, native bootstrap/resume and read-only diagnostics. Native UI and final admission remain subsequent deliveries; GitHub controls live review/closure.

Implementation context (#205): one frontend handles native invitations, password-only
or factor login, reset, verified email, factor management and display-once codes.
Current-account MFA metadata and completed native capability projection support the
UI. Protected principal cache isolation is retained; public credential screens have
no query cache. Final production acceptance remains #208; use GitHub for live status.

Implementation context (#206): `/users` now consumes native invitation and per-target
lifecycle metadata, keeps verified/directory-owned email out of access PATCHes,
and binds assisted recovery to recent authentication. Status, delivery and committed
changes remain distinct. English/Czech guides and component/browser regression
evidence accompany the delivery; GitHub remains authoritative for closure.

### Identity restore implementation snapshot — 2026-09-26

#207 adds protected backup manifests, current security checkpoints, quarantine and
restartable signing cutover through installed maintenance commands. The source native
production guard stays closed pending #208. The owner explicitly excluded real Entra
and Linux environment journeys from the remaining release acceptance; live #208
records that scope amendment. GitHub remains authoritative for delivery/merge status.

### Identity deployment method snapshot — 2026-12-14

#208 ([ADR-019](../docs/adr/ADR-019-separate-identity-deployment-methods.md)) replaces
the source native production guard with the complete secure native profile check:
native production is admitted only when that profile is complete, and Entra and native
are separate, explicitly selected deployment methods with method-owned configuration
and secret files. Release parity records per-method lanes; the real-Entra-tenant and
Linux-runtime lanes remain skipped by owner decision (ADR-019 section 5). GitHub
remains authoritative for delivery/merge status.
