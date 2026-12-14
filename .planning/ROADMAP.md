# Roadmap Snapshot: RiskHub

> **Snapshot, not live status:** Phase labels in historical plans describe roadmap intent at the commits where they were recorded. They do not establish current work, assignment, priority, blocking, review state, or closure. Use the applicable GitHub Issue, pull request, or Project item for live delivery state. See [`docs/DOCUMENTATION_OWNERSHIP.md`](../docs/DOCUMENTATION_OWNERSHIP.md).

## Product Arc

RiskHub’s versioned roadmap developed through these broad capability families:

1. foundation, authentication, control/risk catalogs, and dashboards;
2. reporting, automated testing, risk appetite, KRI management, and RBAC;
3. notifications, historization, compliance governance, issues, assessments,
   user settings, deployment, and vendor risk;
4. localization, Risk Hub configuration, audits, remediation waves, E2E data,
   archive/restore behavior, maintainability, and architecture deepening;
5. production installation and readiness hardening.

## Historical Status Summary

The previous roadmap represented most numbered phases through Phase 254 and the
production-installation waves as completed snapshots. It also contained these
not-complete-at-that-snapshot entries:

| Historical phase | Snapshot label |
|---|---|
| Phase 19 — Advanced Audit Workflows | Deferred |
| Phase 26 — Dark Mode Polish | Planned |
| Phase 70 — Risk Hub | Deferred / partial |
| Phase 73 — Approval Permission Fix | Planned |
| Phase 90 — AD Emulator | Partial (`2/3`) |
| Phase 155 — Approval Edit UX | Planned |

This table preserves historical roadmap context without assigning current work
or delivery status.

## Detailed Records

- Historical plans and completion summaries are indexed from
  [`phases/README.md`](./phases/README.md).
- Versioned technical position is summarized in [`STATE.md`](./STATE.md).
- Repository structure is described in
  [`codebase/STRUCTURE.md`](./codebase/STRUCTURE.md).
- Architecture context is described in
  [`codebase/ARCHITECTURE.md`](./codebase/ARCHITECTURE.md).
- Live delivery work belongs in GitHub Issues, pull requests, and Projects.

## Change Rule

Add roadmap intent here only when it is useful across commits. Put executable
scope, ownership, acceptance criteria, dependencies, and status in the live
GitHub work item. A merged delivery change may update this snapshot to record the
result, but must not turn this file back into a parallel live tracker.

## Identity delivery contract

The #192 identity track stages shared foundations, native credential workflows,
recovery/bootstrap/installer work, and UI/restore/release verification. Native deployments
must support required or optional MFA, admin-created invitations and user-managed
passwords. #208 (ADR-019) admits native production only with the complete secure
native profile and keeps Entra and native as separate, explicitly selected deployment
methods. Consult GitHub for current group status; this is roadmap intent, not a
completion declaration.
