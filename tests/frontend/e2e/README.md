# Frontend E2E Tests (`tests/frontend/e2e`)

## Purpose

End-to-end coverage for user-facing flows, RBAC behavior, and deterministic production-critical workflows.

## Conventions

- Prefer resilient selectors (`getByRole`, `getByTestId`) over brittle text/DOM-coupled selectors.
- Keep assertions locale-agnostic for translatable surfaces:
  - avoid hardcoded localized labels unless that label is the explicit contract under test;
  - use stable invariants (URL, presence/absence of controls, deterministic record IDs, ISO date input values).
- Export dialog contract for deterministic list pages (`controls`, `risks`, `kris`, `vendors`):
  - dialog is CSV-only;
  - format chooser controls are intentionally absent;
  - tests should submit export with `csv` and assert dialog closes.

`native-plugin.trial.ts` belongs to the [isolated bundle runner](../../../docs/TESTING.md#private-plugin-browser-rehearsal).
It runs outside the demo suite with fresh native users and synthetic client signatures.

## Deterministic Data Baseline

Playwright global setup validates fixture health before tests run (risks, controls, KRIs, vendors, SLAs, approvals). Keep tests aligned with those seeded entities.

`dora-locale-journeys.spec.ts` keeps English and Czech register and protected
approval journeys language-pure for controlled labels while preserving user
free text.

`kri-restore-outcomes.spec.ts` intercepts the public API for deterministic restore
outcomes on the real KRI detail page. Its six cases cover English/Czech in all three
themes, deferred duplicate activation, definite rejection, ambiguous transport loss,
authorized read reconciliation, rendered text contrast, and strict-zero axe feedback.
Run it with `--project=ci --workers=1`; it does not require changing seeded data.

`ui-composition-geometry.spec.ts` (#183/#191/#181) measures the real shell at 1024x600, 1280x720,
1440x900 and 1920x1080 in all three themes and both locales: one test per theme × locale, resizing
the loaded page through the four viewports. It asserts the 32px gap between consecutive Risk,
Control, KRI and Issue overview sections, the Dashboard chart/KRI-widget composition and matrix
containment, non-overlapping KPI cards for independent 3/4/5/6-card capability fixtures, the
always-visible KRI linked-Risk action, the 12px freshness timestamp, the Issues row (summary side
column from 1280px, stacked above the chart pair below it) and the absence of horizontal
scrolling. Two more tests (EN, CS) serve long labels, large formatted values, empty regions and a
held (loading) request through route interception for the Dashboard and the Risk/Control
overview stacks. Run it with `--project=ci --workers=1` (about 5 minutes).

`chart-table-presentation.spec.ts` (#190) serves the Dashboard charts zero, few and many points
with long EN/CS labels and large values, and checks that axis ticks, reference labels and legend
items render at the 12px chart annotation role inside their chart, that no chart frame scrolls
horizontally and that each frame's hidden data table carries exactly the served values. It also
checks the KRI history chart and compares the compact contextual (Dashboard departments) and
default register (Risk register) table presentations.

`theme-consumer-contrast-inventory.spec.ts` (#184) records the computed foreground and composited
background of a bounded set of populated, selected, error and disabled elements on the Control,
Process, Issue, Dashboard and Admin consumers in RiskHub, light and dark, attaches the inventory to
the report and asserts 4.5:1 (3:1 for large text) for every non-disabled pair.
`theme-contrast-matrix.spec.ts` ratchets axe-incomplete contrast nodes against
`theme-contrast-incomplete-baseline.json`: a count above the record fails, and so does a count
below it until it is recorded with `UPDATE_CONTRAST_BASELINE=1 … --workers=1`.

`ui-control-alignment.spec.ts` (#186, #187) runs in the real shell against the seeded backend. It checks that the four Activity Log filters share one top/bottom edge, are 40px high, keep the search icon centred and cause no document-level horizontal overflow, in English and Czech at 1024x600, 1280x720 and 1440x900; that the detail Edit action renders identically (one outline treatment with the Pencil icon) on the Risk, Control, KRI, Asset, Process, Threat and Vendor headers at 1440x900 in English; and that the Risk register's segmented view control draws its 2px selection indicator on the selected option only, moving it when another view is chosen (1440x900, English). Run it with `--project=ci --workers=1`.

`ui-action-vocabulary.spec.ts` (#181, #186) renders the action roles of the ui README "Action
vocabulary" on real routes (detail headers, wizard and form footers, dialog footers, workflow
cards) and checks that each role draws one treatment: Cancel/Back are never the primary commit, a
workflow card has at most one primary, and compact utilities are 32px named icon buttons.

`ui-dialog-geometry.spec.ts` (#189) runs at 1024x600: the long Edit KRI dialog at the `wide`
width scrolls only its body and keeps close/footer actions reachable inside the focus trap; the
Create control wizard (`workspace`) keeps its ownership and risk-link steps usable in Czech; the
Record value dialog keeps its footer reachable; and the Risk archive confirm is driven through its
default, validation, long-content, danger, pending, error and retained-rationale states in every
theme × EN/CS with the archive request held or failed by route interception.

`ui-page-inset.spec.ts` (#181) proves that the app shell's `<main>` owns ordinary page spacing:
KRI detail and Approvals start their page header at the reference register's
content edge at 1024x600 and 1440x900.

`ui-selector-families.spec.ts` (#187) checks the two view-selector families on real routes: content
tabs share one recipe on Issue detail and the Admin console (keyboard arrows/Home/End select, the
URL follows through Back/Forward) and the Dashboard risk-level filter is a segmented control with
the Activity Log view switch's look. In both families hover never looks selected, the selected
option keeps its look under hover and keyboard focus is distinct.

Run any of these alone from `frontend/` with
`npx playwright test -c playwright.config.ts --project=ci --workers=1 ../tests/frontend/e2e/<spec>.spec.ts`.

`ui-consistency-matrix.spec.ts` (#182, tag `@ui-matrix`) is the cross-archetype closure check: one
test per archetype (dashboard/report, register, entity detail, editor, workbench, admin workbench)
× theme × locale loads every representative route once and resizes it through 1024x600, 1280x720,
1440x900 and 1920x1080. From the rendered DOM it asserts no document-level horizontal overflow,
exactly one visible `h1`, main content right of the sidebar, unclipped page-header controls and tabs
(or a keyboard-reachable scroll region), no overlapping header/tab controls, and no clipped heading,
button, tab or select/combobox value without an ellipsis plus title/accessible name. Each test attaches a compact
`ui-consistency-matrix.json` summary. Run it alone with `--project=ci --workers=1 --grep @ui-matrix`.

`ui-entity-headers.spec.ts` (#185, tag `@ui-entity-headers`) is the cross-page header and title
comparison: one test per theme × locale loads the eight business detail families (Risk, Control,
KRI, Issue, Process, Asset, Vendor, Threat) with intercepted long titles, identifiers, metadata
and descriptions, plus the Admin console tabs, at 1024x768, 1280x800, 1440x900 and 1920x1080. From
the rendered DOM it asserts one visible `h1` first in the outline with no skipped heading level,
one computed type recipe per title role across every page (page title, section title, card /
subsection title, identifier), the identifier as its own element with a named separator (and no
identifier where the family has none), header slots contained without overlap or clipped text, and
every header action visible, uncovered and focusable with the same set at every width. Each test
attaches a `ui-entity-headers.json` summary. Run it with `--project=ci --workers=1 --grep @ui-entity-headers`.

`ui-state-presentation.spec.ts` (#191, tag `@ui-states`) drives scoped states with route
interception (held, 403/404/500 and empty-array responses): page loading and the unavailable page
state on the Issue, Process, KRI and Vendor details, the Issue stale-with-error banner, the KRI
linked-Risk section and the Dashboard KRI widgets, and genuine-empty detail blocks. It asserts the
role (status/alert), visible safe siblings, containment in the section, no focus move on render and
a Retry reached with Tab; the failures repeat in all themes × EN/CS at 1024 and 1440. The stale test
fails the record GET and presses the route's own Refresh, so the retained record's refetch fails
without a fixed wait for the 30 s detail stale time. The Dashboard widget test counts the GETs per widget route and asserts a breach Retry re-runs
only the breach request; static genuine-empty blocks are checked to be plain content, not live
regions.

`ui-reduced-motion.spec.ts` (#191, tag `@ui-motion`) compares `reducedMotion: 'reduce'` with
`'no-preference'` from per-frame computed styles: CSS transitions/animations, a spinner and its
status label, Dashboard, Risk and KRI overview sections (no entrance in either mode), the Dashboard
filter disclosure, a dialog open (and its focus) and a filter-chip removal (an opacity exit that
`MotionConfig` alone would still fade, so it fails if `useMotionTransition` ignores the setting).

`ui-related-records.spec.ts` (#188, tag `@ui-related-records`) serves one linked Risk with a long
unbroken identifier and a long title to the Control's mitigated risks (compact `RelatedRecordSummary`)
and to the KRI's linked risk (expanded), active and archived, in RiskHub/light/dark × English/Czech at
1024x768 and 1440x900. It asserts the same identity and lifecycle in both contexts, untruncated content,
no text/badge outside the card and no overlapping badges or identity blocks, no document overflow,
4.5:1 rendered text contrast, the localized neutral archived status with an undimmed card and an
enabled action, and Tab + Enter to the quick view (focus returns on Escape) or to the risk. Run it with
`--project=ci --workers=1 --grep @ui-related-records`.

`notification-dropdown-layout.spec.ts` runs the real application shell and inbox against
intercepted API responses. It checks six/ten loaded notifications and pending-to-loaded keyboard
journeys at 1280x720 and 1280x480, keeping header/footer actions inside the viewport. Run without
a backend using `npx playwright test -c playwright.notifications.config.ts --workers=1 --retries=0`
from `frontend/`. These deterministic layout checks also run in the normal browser suite; the
live governed notification-delivery workflow continues to prove backend delivery separately.

## Targeted Run Command

```bash
cd frontend
npx playwright test -c playwright.config.ts \
  ../tests/frontend/e2e/controls.spec.ts \
  ../tests/frontend/e2e/risks.spec.ts \
  ../tests/frontend/e2e/navigation-stability.spec.ts \
  ../tests/frontend/e2e/questionnaires.spec.ts \
  ../tests/frontend/e2e/kris.spec.ts \
  ../tests/frontend/e2e/vendors.spec.ts \
  ../tests/frontend/e2e/polish-audit.spec.ts \
  --project=chromium
```

## Docker Full-Stack Run

Use the Docker-served frontend when you want the app exactly as served at `http://localhost/`:

```bash
./scripts/compose.sh reset --dataset test

cd frontend
FRONTEND_URL=http://localhost npm run e2e:business-logic
FRONTEND_URL=http://localhost POLISH_AUDIT_DEEP=1 npx playwright test -c playwright.config.ts \
  ../tests/frontend/e2e/polish-audit.spec.ts \
  --project=chromium
```

Notes:

- Playwright artifacts are written under `tests/results/frontend/playwright/`.
- `polish-audit.spec.ts` covers `riskhub`, `light`, and `dark`.
- Docker-origin runs should set `FRONTEND_URL=http://localhost`. The shared demo-login helper in [`tests/frontend/e2e/helpers/login.ts`](./helpers/login.ts) now keys off post-login paths instead of a hardcoded `localhost:5173` origin, so the same helper works against both local Vite and Docker nginx surfaces.
