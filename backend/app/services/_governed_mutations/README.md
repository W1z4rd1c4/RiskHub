# Governed mutations

This package owns immutable, versioned proposals for protected business
mutations defined by [ADR-016](../../../../docs/adr/ADR-016-governed-mutation-proposals.md).

## Current scope

- `process_identity.py` owns the exact `process.edit` identity. The companion
  `process_mutations.py` owns strict `process.create`, `process.archive`, and
  `process.link.*` proposal identities and intake.
- `process_updates.py` evaluates both the current and proposed Process CIF
  state for the fixed `protected_process_edit` scenario.
- Protected creates, edits, relationship mutations, and archive requests
  require a reason and an independent active Risk Manager or CRO. They create
  an immutable proposal, safe audit event, and transactional outbox event
  instead of changing operational truth immediately. Creates have no Process
  row, F-code, or impact lock until approval; links lock every impacted Process.
- A pending impact lock blocks overlapping Process business edits until the
  proposal is applied, rejected, cancelled, or expires as stale.
- `asset_mutations.py` owns the fixed `protected_asset_edit` workflow. Current
  or proposed CIF Yes and resulting criticality Critical protect Asset
  create/edit/link/archive. Existing-row proposals lock every affected Asset;
  creation remains rowless.
- Ticket #86 extends ticket #85's immutable Process relationship plan with
  Process-to-Asset simulation. One Composite approval locks Process and Asset
  impacts, rederives the full graph at resolution, and applies all effects or
  none. Vendor governance beyond Asset-managed link consequences remains later
  scope.
- When the fixed scenario is disabled, the ordinary Process lifecycle remains
  the transaction owner and applies the authorized mutation directly. Restore
  remains a direct delete-authorized lifecycle action.
- Proposal dispatch is fail closed. A valid exact Process proposal uses the
  governed path; a row without any proposal may use a legacy path; every
  unsupported or malformed proposal is excluded from both. Unsupported
  proposal kinds/types remain absent from queues, counts, inbox operations,
  notifications, execution, and outbox delivery and cannot be resolved as a
  different workflow. A malformed proposal of a recognized Process
  kind also cannot execute or be reclassified as legacy; an authorized direct
  resolution attempt may only move its approval to terminal `EXPIRED`, apply
  no business mutation, release every active impact lock associated with the
  proposal, and emit the safe expiry audit/outbox facts in the same transaction.
- Extended queue and notification membership uses one eager-loaded candidate
  query and one `strict_extended_process_identity()` pass. Its validated ID
  set becomes the SQL classifier reused by counts and pages. This bounded
  parse pass avoids per-row queries, keeps SQLite and PostgreSQL behavior
  identical, and prevents corrupt rows from consuming pagination offsets.

- `resolution_guards.py` owns pending-state admission, non-blank rejection
  reasons, and common envelope integrity. `resolution_envelope.py` owns refreshed
  approval/proposal/impact-lock loading and terminal response reloads. A corrupt
  unresolved proposal may only expire through its family's authorized bounded
  cleanup; terminal replay cannot create a second audit/outbox suffix.
- `_shared_helpers.py` owns package-internal validation and reviewer-eligibility
  primitives shared across governed mutation families (`canonical_uuid4`,
  `is_positive_int`, `parse_positive_int`, `required_reason`, and
  `has_independent_approver`).

## Operational application and versions

The Vendor-domain `apply_vendor_edit` step owns Vendor edit fields, their
governance-version change, and completion of an already-validated orphan. It
is used by ordinary direct edits, approved replay, and direct orphan repair.
Authorization, reference validation, locking, stale checks, audits, approval
terminal transitions, outbox events, and transaction completion remain with
the existing entry points.

An accepted ordinary or approved Vendor edit advances the Vendor version once.
Ordinary direct no-op edits return before application. Direct orphan ownership
repair advances the version only when the owner changes, while a same-owner
repair still completes the orphan. Every direct orphan repair follows the same
rule: Process and Asset repairs advance only when an owner or the owning
Department actually changes, and Threat repairs only when stewardship changes
(#98, #103). This is the orphan-repair rule only, not a new no-op policy for
other mutations.

Vendor create/archive and Contract/Sub-outsourcing application also live in
`_vendor_governance.apply`; Vendor Risk/Control/KRI relationship writes remain
in the existing `_vendor_governance.links` owner. Asset operations live in
`_ict_register_lifecycle.asset_apply`, and Threat edits in `threat_apply`.
Each accepts validated inputs; create steps may add and flush rows, and
relationship steps may add/delete junctions. They do not own authorization,
audit, proposal terminal state, outbox or commit boundaries.

| Vendor, Asset or Threat operation | Version rule |
| --- | --- |
| Create Vendor or Asset | The new row starts at version 1. |
| Vendor archive/restore | Vendor advances once. |
| Vendor Contract or Sub-outsourcing create/edit/archive/restore | Parent Vendor advances once. A nonempty direct child edit advances even when submitted values match; empty or reason-only edits return before application. |
| Vendor Risk/Control/KRI link or unlink | A direct or approved Vendor operation advances Vendor once. Raw KRI reconciliation adapters retain their existing absence of a Vendor increment. |
| Asset edit/archive/restore | Asset advances once. Approved edit/archive also advances each captured downstream Vendor once; ordinary direct edit/archive/restore does not. |
| Asset relationship | A direct Asset-to-Asset change advances both distinct Assets; Asset-to-Risk or Asset-to-Vendor advances Asset only. Approved replay advances the captured Asset and Vendor rows once. Existing dangling-unlink fallbacks retain their original supplied row set. |
| Asset orphan repair | Direct repair advances Asset once only when the repaired owner or the owning Department changes; a same-owner, same-Department repair still completes the orphan. Approved reassignment follows the edit cascade and completes every eligible captured or late owner orphan. |
| Threat edit | An accepted edit advances Threat once; ordinary no-op edits return before application. |
| Threat orphan repair | Direct repair advances only when stewardship changes and always completes the orphan. Approved reassignment advances once and completes the orphan. |

Asset and Threat orphan completion belongs to their edit apply step, as for
Vendor. Threat create/archive/restore and legacy Risk/Control/KRI orphan
workflows retain their separate existing owners; they are outside this governed
operation extraction.

Process creation, edit and archive state is applied in
`_ict_register_lifecycle.process_apply`. Process relationships use the existing
`process_relationships` owner, whose state step is shared by direct endpoints
and approved replay. Creation assigns the initial version and stable F-code;
accepted changes advance each supplied impacted row once. Callers discover,
lock and validate the affected rows before application.

| Process operation | Direct application | Approved replay |
| --- | --- | --- |
| Edit or archive | Process and all linked Assets advance once; downstream Vendors retain their versions. | Process and captured impacted Assets and Vendors advance once. |
| Restore | Process and all linked Assets advance once; downstream Vendors retain their versions. | Restore remains direct. |
| Risk or Vendor relationship | Process advances once. | Process and captured impacted Assets and Vendors advance once. |
| Asset relationship, including primary swap | Process, any demoted Process and the linked Asset advance once. | Process, any demoted Process and captured impacted Assets and Vendors advance once. |
| Direct orphan repair | Process advances once only when the owner or owning Department changes; a same-owner, same-Department repair does not advance. The orphan always completes; no downstream rows advance. | Reassignment is an edit with the approved edit impact set and orphan completion. |

The downstream-Vendor difference between direct and approved Process edits
is intentional existing behavior. Changing it requires an ADR-016 amendment.
Ordinary direct Process no-op edits and unchanged relationship updates return
before application. Existing guards still prevent duplicate approval replay.

## Boundaries

- Proposal intake and proposal-specific lifecycle behavior belong here.
- Approval queue authorization and projection stay in `_approval_queue` and
  `approval_scenario_policy.py`.
- Notification delivery is triggered through `services/outbox`; notification
  preferences suppress delivery only and never remove approval queue work.
- Service boundaries flush audit facts and commit once through the canonical
  transaction helpers. Endpoint modules must not commit.

Keep this README aligned when another protected resource or mutation kind is
added.
