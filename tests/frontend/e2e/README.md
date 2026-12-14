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
always-visible KRI linked-Risk action, the 12px freshness timestamp and the absence of horizontal
scrolling. Run it with `--project=ci --workers=1` (about 4 minutes).

`ui-control-alignment.spec.ts` (#186, #187) runs in the real shell against the seeded backend. It checks that the four Activity Log filters share one top/bottom edge, are 40px high, keep the search icon centred and cause no document-level horizontal overflow, in English and Czech at 1024x600, 1280x720 and 1440x900; that the detail Edit action renders identically (one outline treatment with the Pencil icon) on the Risk, Control, KRI, Asset, Process, Threat and Vendor headers at 1440x900 in English; and that the Risk register's segmented view control draws its 2px selection indicator on the selected option only, moving it when another view is chosen (1440x900, English). Run it with `--project=ci --workers=1`.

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
