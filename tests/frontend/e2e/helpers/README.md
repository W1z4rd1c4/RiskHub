# tests/frontend/e2e/helpers

## Purpose

Playwright E2E suite for `helpers`.

## Contents

- `api-auth.ts`
- `auth-session.ts` — rotation-safe browser cookie seeding (`seedAuthenticatedContext`, `seedAuthenticatedPage`) and Playwright `storageState` helpers (`createAuthenticatedStorageState`, `ensureAuthenticatedStorageState`, `updateCachedStorageState`, `clearAuthenticatedStorageStateCache`)
- `dialogContractHarness.ts` — API contract, parent render-site ids and openers for `frontend/dialog-contract.html`
- `incompleteContrastBaseline.ts` — `compareIncompleteCounts()` for the axe-incomplete contrast baseline (raises and unrecorded decreases fail)
- `login.ts`
- `presentation.ts` — shared theme/locale seeding (`withPresentation`, `setTheme`, `setLocale`, `expectPresentation`)
- `renderedContrast.ts` — in-page compositing kernel and `renderedContrast()` probe
- `renderedContrastAudit.ts` — G-RENDER auditor (counts text below AA / 3:1 / 1.5:1)
- `spaNavigate.ts`
- `themeTokens.ts` — read exact CSS selectors and HSL tokens for Playwright and Vitest contrast checks
- `wait.ts`
- `waitForPreferencesHydration.ts`

## Notes

Keep this README updated when responsibilities or structure in this folder change.
