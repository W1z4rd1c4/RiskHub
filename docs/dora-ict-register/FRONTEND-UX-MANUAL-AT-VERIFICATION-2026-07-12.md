# Frontend UX — Manual / Assistive-Technology Verification Record (2026-07-12)

Back to folder index: [`README.md`](./README.md) ·
Back to tree: [`../DOCUMENTATION_TREE.md`](../DOCUMENTATION_TREE.md)

## Purpose

Closeout record for the DORA frontend design/UX remediation. It separates what is
**automated and complete** (machine-checkable gates, enforced on CI) from what is
**human-owned** (manual keyboard / assistive-technology evaluation, the C6 reproduction,
the user-triggered ultrareview, and the merge decision). The manual / assistive-technology
pass and the C6 reproduction are **SKIPPED_BY_OWNER** (2026-12-14, see the owner decision
below and §8); they were not performed and are not recorded as passing. This document does **not**
assert WCAG 2.2 AA conformance: AA is a **target** (ADR-013 §N1), and a formal
conformance statement additionally requires the human passes below **and** closure of
the SC 1.4.4 / 1.4.10 exceptions (finding **C6**, ADR-014) — none of which is done here.

Nothing in the "Manual / AT" or "C6" sections may be checked off by an automated agent.
Those boxes are for a human operating real assistive technology on the commit selected
for final human certification.

> **Owner decision — December 14, 2026 (SKIPPED_BY_OWNER).** The repository owner
> explicitly decided to skip the manual assistive-technology pass required by #69 and
> to close the DORA frontend UX workstream without it. The manual / AT matrix (§2) and
> the C6 reproduction (§3) are therefore **SKIPPED_BY_OWNER**, not PASS and not evidence
> of verified accessibility. Their boxes stay unchecked: no keyboard, focus-order,
> screen-reader, zoom or reflow result exists for them, and none may be inferred from the
> automated gates. This decision supersedes, for this workstream only, the requirement
> that a human completes §2–§3 before #69, #54 and #98 close. It does not establish WCAG
> 2.2 AA conformance. C6 stays an **accepted limitation** (ADR-014), and its expected
> SC 1.4.4 / 1.4.10 failures were not reproduced. Release evidence and any accessibility
> statement must disclose the omission. The decision covers the manual / AT pass only;
> §5 records the status of the other human-owned items. The automated part of the exit
> gate was rechecked against current `main` on the same day (§8).

> **Historical context only - not current acceptance evidence.** Sections 1 and 4
> retain the July 2026 closeout narrative, including its then-recorded commands,
> counts, and results. They have not been regenerated against the current tree and
> must not be used to accept it. Any `COMPLETE`, `VERIFIED`, or `PASS` wording in
> those sections describes that historical record only.

## State under verification

| Field | Value |
|---|---|
| Branch | `dora` |
| Historical verification scope | The July record described a forward-only **Round-3 remediation range** beginning at `924442ac`; its exact terminal commit was not recorded here. This is not a current-tree verification statement. |
| Historical automated-remediation ranges | Round 1 `0fe16977..669b9cc4`; Round 2 `36f579ad..c8a7f7cd`; Round 3 began at `924442ac` (terminal commit not recorded here): native controls + danger tokens; validated two-level dialog inventory; 29-case real unit matrix; 48-site browser matrix plus exact registry assertion; `ci`-project collection/fallback enforcement; strict-zero jsx-a11y + axe policy; owner-keyed department state; canonical E2E repairs; documentation truth reconciliation. |
| Automated-gate environment | macOS (Darwin 27.0.0), canonical E2E under bundled Node `v24.14.0`, system `python3` |
| Assistive-tech environment | **to be recorded by the human tester** (OS + browser + AT versions) |

---

## 1. Historical automated evidence (non-acceptance context)

The July record stated that these machine-checkable gates were rerun sequentially on
its then-final implementation tree on 2026-07-13. The commands and results below are
preserved as historical narrative; they are not evidence about the current tree. The
manual/AT status remains unchanged.

> **Round-3 correction (2026-07-13).** The 26 implementation owners are not the complete
> application inventory: the validated manifest contains **48 concrete render sites** and
> **5 non-dialog surfaces**. The unit matrix executes **29 unique owner/variant cases**, while
> Playwright executes all **48 application render sites** plus one registry-integrity assertion.
> Twenty component-owned sites use source-owner harnesses and 28 page-owned sites drive real
> authenticated routes; no driver mounts a leaf dialog directly. The JSX and axe JSON files are exact,
> empty audit evidence; neither has a fingerprint, ratchet, deviation, capture, or update path.

### 1.1 Full quality gate

| Gate | Command | Result |
|---|---|---|
| TypeScript + production build | `npx tsc --noEmit`; `npm run build` | PASS — 4,026 modules transformed |
| Unit + component tests | `npm run test:run` | PASS — 269 files / 1,374 tests |
| Lint (a11y enforced) | `npm run lint` | PASS — strict-zero: 0 findings, 0 baseline entries, 0 suppressions |
| i18n parity | `npm run i18n:test` | PASS — 20 namespaces; 630 source files; 8 files / 44 tests |
| Dialog inventory + matrix | `npm run lint:dialog-inventory`; focused Vitest | PASS — 26 implementation owners / 48 render sites / 5 non-dialog surfaces; 29/29 unit cases |
| Playwright collection | `npm run e2e:a11y:collect` | PASS — all three required accessibility specs collected by `ci` |
| Accessibility specs, bundled Chromium fallback | unset `PLAYWRIGHT_CHROMIUM_CHANNEL`; three specs on `--project=ci --workers=1` | PASS — 59/59 |
| Canonical E2E, system Chrome | full `playwright --project=ci --workers=1` | PASS — 371 passed / 22 intentionally skipped / 0 failed (393 collected) |
| Authz capability contract | `python3 scripts/security/validate_authz_capability_contract.py --base-ref origin/main` | PASS |
| Repository contracts | `AUTHZ_CONTRACT_BASE_REF=origin/main make -f scripts/Makefile quality-repo-contracts` | PASS — including 19/19 repo-hygiene tests |
| Documentation topology | `make -f scripts/Makefile docs-topology-consistency` | PASS — contract, README coverage, canonical tree, structure metrics |
| Patch hygiene | `git diff --check` | PASS |

### 1.2 Accessibility state (strict-zero policy)

- **jsx-a11y is direct strict-zero.** Every enabled recommended rule is enforced as an error;
  plugin rules intentionally disabled remain `off`. `jsx-a11y-baseline.json` is audit evidence
  only and must be well-formed with `count: 0, entries: []`; `eslint-suppressions.json` must be an
  empty object. Any finding, malformed/non-empty evidence, or suppression fails. There is no
  write, fingerprint, base-ref anchor, ratchet, deviation, or update workflow. A future exception
  mechanism requires a separate policy change and tracked approval.
- **axe is direct strict-zero.** `accessibility-axe-baseline.json` must contain exactly the `ci`
  project, three themes, and 11 required routes, with every cell an empty array. The helper
  validates that complete shape before scanning and fails directly for every finding selected by
  the pinned WCAG tags, without impact filtering or rule exclusions.
- **Stateful browser gate.** `dora-ux-stateful-a11y.spec.ts` scans the five representative state
  groups in riskhub/light/dark and separately drives a real `AccessEditModal` containing a
  portalled `ThemedSelect`: the dialog stays open, focus moves into the listbox, Tab remains in the
  active interaction layer, the first Escape closes only the listbox, and the second closes the
  dialog and restores the opener. Axe reports zero with no exclusions.
- **Dialog / overlay contract.** The canonical descriptor records 26 implementation owners,
  48 application render sites, and 5 non-dialog surfaces. The validator discovers owners and
  consumers from source and requires exact agreement. The unit matrix executes 29 real
  owner/variant cases, including production `ControlRiskLoadingOverlay`; the browser matrix
  executes all 48 render sites plus one exact registry assertion. Twenty sites mount production
  source parents through owner harnesses and 28 drive real authenticated routes; no driver mounts
  a leaf dialog directly. Live monitoring begins before owner navigation and retains owner-load
  output; failed requests, HTTP error responses, console/page errors, uncaught errors, and React
  `act` output fail. The only network exceptions are exact `net::ERR_ABORTED` handoffs for the
  login shell summary, mocked governance overview refresh, and admin health/jobs/outbox queries
  cancelled during section changes.
- **Native controls + tokens.** Execution-history disclosure and issue creation are separate
  native buttons; KRI/control pseudo-buttons are removed. `ConfirmDialog` consumes
  `bg-destructive text-destructive-foreground`; all three theme pairs and the 90% hover fill meet
  the 4.5:1 test, using a near-black foreground in riskhub/dark and white in light.
- **Department ownership.** Metadata and every tab state are keyed by department owner ID. An
  A→B route change hides A synchronously; delayed A responses remain rejected; B error/retry,
  totals, and archived-only vendor behavior are covered while the public hook shape stays stable.
- **CI execution.** The collection guard requires all three accessibility specs. The workflow
  always runs `--project=ci`; it unsets the Chrome channel and uses bundled Chromium when system
  Chrome is unavailable instead of selecting another project.

### 1.3 What "COMPLETE" means here

Automated remediation is **implemented and verified by the final sequential rerun.** A green
machine gate is a **necessary, not sufficient**, precondition for merge: it does
**not** by itself establish WCAG 2.2 AA conformance, and it does **not** substitute for the
human passes in §2–§3 or the user-triggered ultrareview in §5. Those remain outstanding, so
"complete" here means the **automated remediation** is done — not that the workstream is
verified for merge (§4).

---

## 2. Manual / assistive-technology matrix (HUMAN-OWNED — SKIPPED_BY_OWNER 2026-12-14)

Every row below is **SKIPPED_BY_OWNER (2026-12-14)**: the owner decided not to run this
pass (see the owner decision above). No row was performed, so none passed or failed. An
automated agent **cannot** run screen readers or judge focus order, so no agent may check
these boxes or backdate them. If the pass is run later, a human records the tester, date,
OS/browser/AT versions, and pass/fail + notes per row, against a named commit.

### 2.1 Keyboard-only operation & focus order

- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **ICT Register** (data-quality page): full keyboard traversal, visible focus, logical order, no traps.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **ICT Committee** (`/?view=ict-committee`): keyboard traversal + focus order; committee tables reachable and operable.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **Data-Quality (DQ)** readiness page incl. `?check=` deep-links: keyboard operation of checks/filters.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **Entity forms** (risk / control / vendor / KRI): tab order, `Field` errors announced, focus moves to first invalid field on submit.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **Dialogs / overlays**: focus trap on open, `Escape` closes, focus restores to the opener; stacked dialogs peel off one at a time.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **Sidebar / IA**: grouped nav operable by keyboard; group headings and intra-group order sensible to keyboard users.

### 2.2 Screen-reader walkthrough (VoiceOver + Safari)

- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Register / Committee / DQ: headings, landmarks, table semantics (`<th scope>`, `aria-sort`) announced correctly.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Dialogs: accessible name announced on open; `alertdialog` surfaces announce label + description before any destructive control.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Forms: `aria-required` / `aria-invalid` / `aria-describedby` and the `role="alert"` error summary announced.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Status pills / semantic tokens: state conveyed by more than colour (text/icon), announced meaningfully.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — `ThemedSelect`: visible label associated via `aria-labelledby`; options announced; no `aria-label` overriding the real label.

### 2.3 Zoom (200% and 400%)

- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **200% zoom**: reproduce and record behaviour across register / committee / DQ / forms (see **C6**, §3 — expected failure, not a pass).
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — **400% zoom**: reproduce and record behaviour (see **C6**, §3 — expected failure, not a pass).

### 2.4 Reflow / narrow viewport

- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Below `lg` (~1024px): confirm the desktop-only advisory notice renders with the neutral copy + path to an accessible alternative (ADR-014); it must **not** instruct users to reduce zoom.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Confirm no dense table/heatmap is clipped by `overflow-hidden` at `≥ lg` (horizontal-scroll containers present).

---

## 3. C6 — SC 1.4.4 (Resize Text) / SC 1.4.10 (Reflow)

**Disposition: accepted limitation (desktop-only; ADR-014). Reproduction SKIPPED_BY_OWNER (2026-12-14).**

RiskHub is desktop-only (ADR-014), so **SC 1.4.4 Resize Text (AA)** and **SC 1.4.10
Reflow (AA)** are known, documented, **accepted exceptions** — not defects to fix in this
round and not to be marked green. The reflow shell that would close them is explicitly
out of scope (SPEC §1.3).

The plan was for a human tester to **reproduce and record** the two expected failures at
200% and 400% zoom (§2.3). The owner skipped that reproduction on 2026-12-14, so the
disposition reads **"accepted limitation — reproduction SKIPPED_BY_OWNER."** Do **not**
assert these criteria pass, and do **not** derive a WCAG 2.2 AA conformance claim from the
rest of the gate while these exceptions stand (ADR-013 §N2).

- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — SC 1.4.4 failure reproduced and recorded at 200% / 400% zoom.
- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — SC 1.4.10 failure reproduced and recorded at 200% / 400% zoom.

---

## 4. Process deviation (recorded honestly)

The original UX ticket workstream (**#55–#70**) **bypassed the planned per-phase manual /
assistive-technology gates (CT-2)** and the **per-phase ultrareview / `code-review`
checkpoint** (decision 15; SPEC §7 "Phase closeouts are PM/human-owned gates"), and
**prematurely reported the work as "done."** That report was not backed by the required
per-phase human evaluation.

This is recorded as a genuine process deviation. It is **not** being rewritten: the
per-phase manual/AT gates and per-phase ultrareviews **did not happen** as designed, and
this document does not claim otherwise.

**Compensating control (what was actually done instead):** corrective remediation landed in
Round 1 (`0fe16977..669b9cc4`), Round 2 (`36f579ad..c8a7f7cd`), and the forward-only Round 3
range beginning at `924442ac` (historical terminal commit not recorded here). Round 3 removes the remaining copied test surface, render-site gap,
branch-widenable policy, custom keyboard emulation, and department ownership race, then runs the
full final automated gate sequentially. It keeps the **still-pending human manual/AT pass**
(§2–§3) and user-triggered ultrareview (§5) as explicit, unchecked gates before merge. The
compensating control substitutes a single rigorous **final** automated gate + a pending
human pass for the missing **per-phase** gates; it does not retroactively satisfy them.

---

## 5. Remaining human-owned items

- [ ] **SKIPPED_BY_OWNER (2026-12-14)** — not performed — Complete the manual / AT matrix in §2 and the C6 reproduction in §3.
- [ ] **NOT RUN** — Run the user-triggered **`/code-review ultra`** (ultrareview) against the commit selected for final human certification. The 2026-12-14 owner decision names the manual / AT pass only; no ultrareview result is recorded or inferred here.
- **Made by the owner on 2026-08-10, outside this checklist** — the **merge decision**. The release owner gave explicit merge sign-off and PR #114 merged the certified `dora` tree into `main` on 2026-08-10 (recorded on #69). The merge preceded §2–§3 and the ultrareview, so it does not satisfy them.

This record does **not** establish that `dora` was merge-ready on the conditions first
written here (§2–§3 passing and a clean ultrareview), regardless of the green automated
gates in §1 and §8.

---

## 6. Automated DORA remediation and browser-coverage addendum (2026-08-03)

This automated-only addendum preserves historical context about DORA workflow
coverage delivered through Wave 4; it is not current acceptance evidence. It
does not check, satisfy, or modify any human-owned item in
§2, §3, or §5; it does not establish WCAG 2.2 AA conformance or make the
merge decision.

The canonical fail-closed collection command is:

```bash
cd frontend
npm run e2e:dora:collect
```

It validates `tests/frontend/contracts/dora-e2e-requirements.json` against a
dynamic Playwright `ci` collection. This tracked document does not assert exact
historical requirement, evidence-entry, spec, collection, execution, pass,
skip, failure, retry, or flaky-outcome totals as acceptance evidence.

Wave 4 browser evidence includes protected Vendor accountability and lifecycle,
protected Contract edit/archive with unchanged pre-approval truth and direct
restore, Composite Process/Asset/Vendor projection with atomic visibility,
governed notification defaults/persistence/suppression with authoritative
queue/history visibility, and parameterized English/Czech register and approval
journeys that preserve user free text.

After final certification, the external release ledger and final report MUST
record the exact documentation-inclusive final release SHA/tree, commands,
counts, generated logs/reports, and artifact hashes. Those generated outputs
remain gitignored and are therefore not stable tracked evidence in this
document. Release-workflow retention windows do not make the generated
artifact bytes permanently retrievable. This tracked document intentionally
does not self-reference its own Wave 5 commit or tree identity.

---

## 7. Release-hardening retrospective reference (2026-08-08, additive)

The retrospective record
[`RELEASE-HARDENING-RETROSPECTIVE-2026-08-08.md`](./RELEASE-HARDENING-RETROSPECTIVE-2026-08-08.md)
(#108) documents the true scope of release-evidence commit `2425ecbe`, the
resolved npm GHSA-qwww-vcr4-c8h2 acceptance, the three remaining Grype
acceptances (CVE-2026-15308, CVE-2026-11940, and CVE-2026-11972, expiring
2026-09-30) with W1z4rd1c4 as release-acceptance owner, and the five refuted
`eb7ca6f9` review findings as checked-and-cleared. When the §5 checklist is
executed, the external release ledger MUST cite that record for the resolved npm
acceptance and three remaining Grype acceptances. This addendum does not check,
satisfy, or modify any §2, §3, or §5 item.

---

## 8. Owner decision and current-`main` automated refresh (2026-12-14)

**Owner decision.** On 2026-12-14 the repository owner decided to skip the manual
assistive-technology pass required by #69. §2 and §3 are recorded as
**SKIPPED_BY_OWNER (2026-12-14)**, not PASS; see the decision note at the top of this
record. This section does not check, satisfy or modify any §2, §3 or §5 item.

**Automated exit-gate items rechecked on current `main`** (`1a9024f`, 2026-12-14). Each row
cites the current file and line:

| #69 automated item | Current evidence |
|---|---|
| FR-P5-8: readiness screens link to the register export | `frontend/src/components/dashboard/IctCommitteeSection.tsx:102` and `frontend/src/pages/IctRegisterDqPage.tsx:366` render `RegisterExportLink`, which links to `/vendor-reports` (`frontend/src/components/ict-register/RegisterExportLink.tsx:12`). |
| N21: the link is gated on `can_download_dora_register`, not `ict_committee:read` / `vendors:read` | `RegisterExportLink.tsx:42` sets visibility from `resolveCapabilityFlag(capabilities, 'can_download_dora_register')`. It renders nothing while the flag is false or the probe fails (`:45-49`, `:56-58`). The backend flag is `can_access_vendor_reports`, that is `reports:read` plus a vendor-report role (`backend/app/services/vendor_report_policy.py:15-26`). |
| Allowed and denied tests | `tests/frontend/unit/src/components/dashboard/__tests__/IctCommitteeSection.exportLink.test.tsx:154` (granted), `:164` (denied), `:175` (probe error); `tests/frontend/unit/src/pages/__tests__/IctRegisterDqPage.exportLink.test.tsx:73`, `:83`, `:94`. |
| FR-P5-9: residual `aria-label` sweep | Pagination page buttons: `aria-label={t('pagination.go_to_page', ...)}` and `aria-current` (`frontend/src/components/tables/Pagination.tsx:190-191`); previous/next (`:94`, `:108`). `SearchableEntitySelect` search input (`frontend/src/components/ui/SearchableEntitySelect.tsx:61`). Tests: `tests/frontend/unit/src/a11y/ariaLabelSweep.test.tsx:31` (P5), `:49` (P7), `:64` and `:105` (S8 icon actions). |
| Every ledger finding has a disposition | All 31 findings have a disposition in `FRONTEND-UX-REMEDIATION-SPEC.md:419-449`: 30 resolved (S2 re-scoped and resolved by FR-P5-8) and C6 an accepted limitation (`:424`). None is deferred or untriaged. |
| Both a11y baselines empty | `frontend/scripts/a11y/jsx-a11y-baseline.json:3-4` holds `"count": 0` and `"entries": []`, and `frontend/eslint-suppressions.json` is `{}`. `tests/frontend/e2e/accessibility-axe-baseline.json` has only the `ci` project, three themes and 27 routes per theme, with every cell an empty array. The route set has grown since the July record's 11 routes, and no finding has been added. |

**Gates run on 2026-12-14 against that tree.** `npm run lint` (ESLint, `lint:tests`,
`lint:a11y` strict-zero and `lint:dialog-inventory`) passed. Vitest passed for the two
export-link suites, `Pagination.test.tsx`, `ariaLabelSweep.test.tsx` and
`ux157NamedControls.test.tsx`. These are automated checks only. They do not replace the
skipped manual / AT pass, and they do not establish WCAG 2.2 AA conformance.
