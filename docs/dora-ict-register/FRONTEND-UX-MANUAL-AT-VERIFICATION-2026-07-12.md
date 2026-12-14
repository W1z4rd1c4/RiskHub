# Frontend UX — Manual / Assistive-Technology Verification Record (2026-07-12)

Back to folder index: [`README.md`](./README.md) ·
Back to tree: [`../DOCUMENTATION_TREE.md`](../DOCUMENTATION_TREE.md)

## Purpose

Closeout record for the DORA frontend design/UX remediation. It separates what is
**automated and complete** (machine-checkable gates, enforced on CI) from what is
**human-owned and still pending** (manual keyboard / assistive-technology evaluation,
the user-triggered ultrareview, and the merge decision). This document does **not**
assert WCAG 2.2 AA conformance: AA is a **target** (ADR-013 §N1), and a formal
conformance statement additionally requires the human passes below **and** closure of
the SC 1.4.4 / 1.4.10 exceptions (finding **C6**, ADR-014) — none of which is done here.

Nothing in the "Manual / AT" or "C6" sections may be checked off by an automated agent.
Those boxes are for a human operating real assistive technology on the commit selected
for final human certification.

> **Owner decision — 2026-12-14 (SKIPPED_BY_OWNER; additive, see §8).** The repository
> owner explicitly decided to skip the manual assistive-technology pass required by #69
> and to close the DORA frontend UX workstream without it
> ([decision on #69](https://github.com/W1z4rd1c4/RiskHub/issues/69#issuecomment-7698233233)).
> This decision **supersedes** the pending manual / AT rows in §2, the C6 reproduction in
> §3 and the first §5 item: they are **SKIPPED_BY_OWNER**, not PASS and not evidence of
> verified accessibility. Their original "pending (human)" text below is preserved
> unchanged as the dated record and its boxes stay unchecked: no keyboard, focus-order,
> screen-reader, zoom or reflow result exists, and none may be inferred from the
> automated gates. The user-triggered ultrareview (second §5 item) was **not run**. The
> decision does not establish WCAG 2.2 AA conformance. C6 stays an **accepted
> limitation** (ADR-014), and its expected SC 1.4.4 / 1.4.10 failures were not
> reproduced. Release evidence and any accessibility statement must disclose the
> omission. §8 records how each §2, §3 and §5 item now stands and the same-day refresh of
> the automated evidence.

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

## 2. Manual / assistive-technology matrix (HUMAN-OWNED — UNCHECKED)

Every row below is **pending** and must be completed by a human operating real
assistive technology against the commit selected for final human certification. An automated agent **cannot** run screen
readers or judge focus order, so no agent may check these boxes or backdate them.
Record the tester, date, OS/browser/AT versions, and pass/fail + notes per row.

### 2.1 Keyboard-only operation & focus order

- [ ] pending (human) — **ICT Register** (data-quality page): full keyboard traversal, visible focus, logical order, no traps.
- [ ] pending (human) — **ICT Committee** (`/?view=ict-committee`): keyboard traversal + focus order; committee tables reachable and operable.
- [ ] pending (human) — **Data-Quality (DQ)** readiness page incl. `?check=` deep-links: keyboard operation of checks/filters.
- [ ] pending (human) — **Entity forms** (risk / control / vendor / KRI): tab order, `Field` errors announced, focus moves to first invalid field on submit.
- [ ] pending (human) — **Dialogs / overlays**: focus trap on open, `Escape` closes, focus restores to the opener; stacked dialogs peel off one at a time.
- [ ] pending (human) — **Sidebar / IA**: grouped nav operable by keyboard; group headings and intra-group order sensible to keyboard users.

### 2.2 Screen-reader walkthrough (VoiceOver + Safari)

- [ ] pending (human) — Register / Committee / DQ: headings, landmarks, table semantics (`<th scope>`, `aria-sort`) announced correctly.
- [ ] pending (human) — Dialogs: accessible name announced on open; `alertdialog` surfaces announce label + description before any destructive control.
- [ ] pending (human) — Forms: `aria-required` / `aria-invalid` / `aria-describedby` and the `role="alert"` error summary announced.
- [ ] pending (human) — Status pills / semantic tokens: state conveyed by more than colour (text/icon), announced meaningfully.
- [ ] pending (human) — `ThemedSelect`: visible label associated via `aria-labelledby`; options announced; no `aria-label` overriding the real label.

### 2.3 Zoom (200% and 400%)

- [ ] pending (human) — **200% zoom**: reproduce and record behaviour across register / committee / DQ / forms (see **C6**, §3 — expected failure, not a pass).
- [ ] pending (human) — **400% zoom**: reproduce and record behaviour (see **C6**, §3 — expected failure, not a pass).

### 2.4 Reflow / narrow viewport

- [ ] pending (human) — Below `lg` (~1024px): confirm the desktop-only advisory notice renders with the neutral copy + path to an accessible alternative (ADR-014); it must **not** instruct users to reduce zoom.
- [ ] pending (human) — Confirm no dense table/heatmap is clipped by `overflow-hidden` at `≥ lg` (horizontal-scroll containers present).

---

## 3. C6 — SC 1.4.4 (Resize Text) / SC 1.4.10 (Reflow)

**Disposition: accepted limitation (desktop-only; ADR-014). Reproduction pending (human).**

RiskHub is desktop-only (ADR-014), so **SC 1.4.4 Resize Text (AA)** and **SC 1.4.10
Reflow (AA)** are known, documented, **accepted exceptions** — not defects to fix in this
round and not to be marked green. The reflow shell that would close them is explicitly
out of scope (SPEC §1.3).

The human tester must **reproduce and record** the two expected failures at 200% and
400% zoom (§2.3) and leave this disposition as **"accepted limitation — reproduction
pending (human)."** Do **not** assert these criteria pass, and do **not** derive a WCAG
2.2 AA conformance claim from the rest of the gate while these exceptions stand
(ADR-013 §N2).

- [ ] pending (human) — SC 1.4.4 failure reproduced and recorded at 200% / 400% zoom.
- [ ] pending (human) — SC 1.4.10 failure reproduced and recorded at 200% / 400% zoom.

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

## 5. Remaining human-owned items (all PENDING)

- [ ] pending (human) — Complete the manual / AT matrix in §2 and the C6 reproduction in §3.
- [ ] pending (human) — Run the user-triggered **`/code-review ultra`** (ultrareview) against the commit selected for final human certification.
- [ ] pending (human) — Make the **merge decision** for `dora` once §2–§3 pass (with C6 recorded as an accepted limitation) and §5 ultrareview is clean.

Until every box above is checked by a human, `dora` is **not** established as
merge-ready by this record, regardless of the green automated gate in §1.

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

## 8. Owner decision and automated evidence refresh (2026-12-14, additive)

**Owner decision.** On 2026-12-14 the repository owner decided to skip the manual
assistive-technology pass required by #69
([decision](https://github.com/W1z4rd1c4/RiskHub/issues/69#issuecomment-7698233233)).
Sections 2, 3 and 5 are preserved as written; this section records how their items stand
after the decision. No box in those sections is checked, here or above.

| Item | Status after 2026-12-14 |
|---|---|
| §2 manual / AT matrix (all rows) | **SKIPPED_BY_OWNER** (supersedes "pending (human)"). Not performed; no pass or fail recorded. |
| §3 C6 reproduction (SC 1.4.4, SC 1.4.10) | **SKIPPED_BY_OWNER**. Disposition stays "accepted limitation" (ADR-014); the expected failures were not reproduced. |
| §5 item 1 (complete §2 and §3) | **SKIPPED_BY_OWNER**, as above. |
| §5 item 2 (user-triggered ultrareview) | **Not run.** The owner decision records this; no ultrareview result exists or is inferred. |
| §5 item 3 (merge decision) | Made outside this checklist: after the release owner's explicit merge sign-off, PR #114 merged the certified `dora` tree into `main` on 2026-08-10 ([post-merge reconciliation on #69](https://github.com/W1z4rd1c4/RiskHub/issues/69#issuecomment-5240925077)). The merge preceded §2, §3 and the ultrareview, so this record still does not establish that `dora` was merge-ready on the conditions §5 states. |

**Automated exit-gate items rechecked on `main` at `1d17ca1`** (`origin/main` on
2026-12-14). Each row cites the file and line at that commit:

| #69 automated item | Evidence at `1d17ca1` |
|---|---|
| FR-P5-8: readiness screens link to the register export | `frontend/src/components/dashboard/IctCommitteeSection.tsx:102` and `frontend/src/pages/IctRegisterDqPage.tsx:366` render `RegisterExportLink`, which links to `/vendor-reports` (`frontend/src/components/ict-register/RegisterExportLink.tsx:12`). |
| N21: the link is gated on `can_download_dora_register`, not `ict_committee:read` / `vendors:read` | `RegisterExportLink.tsx:42` sets visibility from `resolveCapabilityFlag(capabilities, 'can_download_dora_register')`. It renders nothing while the flag is false or the probe fails (`:45-49`, `:56-58`). The backend flag is `can_access_vendor_reports`, that is `reports:read` plus a vendor-report role (`backend/app/services/vendor_report_policy.py:15-26`). |
| Allowed and denied tests | `tests/frontend/unit/src/components/dashboard/__tests__/IctCommitteeSection.exportLink.test.tsx:154` (granted), `:164` (denied), `:175` (probe error); `tests/frontend/unit/src/pages/__tests__/IctRegisterDqPage.exportLink.test.tsx:73`, `:83`, `:94`. |
| FR-P5-9: residual `aria-label` sweep | Pagination page buttons: `aria-label={t('pagination.go_to_page', ...)}` and `aria-current` (`frontend/src/components/tables/Pagination.tsx:190-191`); previous/next (`:94`, `:108`). `SearchableEntitySelect` search input (`frontend/src/components/ui/SearchableEntitySelect.tsx:61`). Tests: `tests/frontend/unit/src/a11y/ariaLabelSweep.test.tsx:31` (P5), `:49` (P7), `:64` and `:105` (S8 icon actions). |
| Every ledger finding has a disposition | All 31 findings in `FRONTEND-UX-REMEDIATION-SPEC.md:419-449` have one: 29 resolved, S2 re-scoped to FR-P5-8 (`:426`), whose export link and capability gate are the first two rows above, and C6 an accepted limitation (`:424`). None is deferred or untriaged. |
| Both a11y baselines empty | `frontend/scripts/a11y/jsx-a11y-baseline.json:3-4` holds `"count": 0` and `"entries": []`, and `frontend/eslint-suppressions.json` is `{}`. `tests/frontend/e2e/accessibility-axe-baseline.json` has only the `ci` project, three themes and 27 routes per theme, with every cell an empty array. The route set has grown since the July record's 11 routes, and no finding has been added. |

**Gates run on 2026-12-14 against the `1d17ca1` source tree.** `npm run lint:a11y`
(jsx-a11y strict-zero: 0 findings, 0 baseline entries, 0 suppressions) and
`npm run lint:dialog-inventory` passed. Vitest passed for the two export-link suites,
`Pagination.test.tsx`, `ariaLabelSweep.test.tsx` and `ux157NamedControls.test.tsx`
(5 files, 24 tests). These are automated checks only. They do not replace the skipped
manual / AT pass, and they do not establish WCAG 2.2 AA conformance.
