# Lint and Legacy Debt Policy

## Purpose

This policy defines what counts as code-quality debt in RiskHub and how exceptions are managed.

## Scope

- Frontend production source: `frontend/src/**`
- Backend lint scope: `backend/app/**` (hard gate), full backend tree (informational ratchet track)

## Debt Rules

### Frontend (`frontend/src/**`)

Blocked by `npm run quality:debt`:

1. Any `eslint-disable` comments.
2. Any `@ts-ignore` or `@ts-expect-error` comments.
3. Any `no-explicit-any` suppression comments.
4. Any explicit `any` type usage, except approved and time-boxed allowlist entries.
5. Any production comment debt markers (`TODO`, `FIXME`, `HACK`, `XXX`).

Ratcheted by `npm run quality:ui-ratchet` (G-RATCHET, `frontend/scripts/quality/ui-consistency-ratchet.mjs`):

1. Design-system debt patterns from the 2026-09-30 UI-consistency audit (§4.1): `text-white`,
   raw palette colours, white/black alpha utilities, sub-11px fonts (Tailwind `text-[…px]` classes and
   numeric inline `fontSize` values such as chart tick objects, `micro-font-inline`, #190), `font-black`, raw
   `<button>`/text inputs/`<table>` outside the primitives, `dark:` variants, `style=` props,
   `btn-primary`/`btn-secondary`, arbitrary colours/z-index/radii, ad-hoc spinners, `transition-all`,
   inline pill recipes (`pill-inline`), Framer `delay`/`delayChildren`/`staggerChildren` object
   keys in files that import Framer Motion (`motion-delay`, #191), numeric Framer `duration:`
   literals in those files outside `src/lib/motion.ts` (`motion-duration`, #191), Tailwind `delay-*` utilities,
   arbitrary delay properties and `transitionDelay`/`animationDelay` keys (`style-delay`, #191),
   `transition-delay`/`animation-delay` in stylesheets (`css-delay`, #191), hand-styled pressed
   `<Button>` view options instead of the shared `SegmentedControl` (`segmented-adhoc`, #187),
   `<time>` elements styled as `.text-eyebrow` (`time-eyebrow`, #181), headings, `CardTitle`s or
   `role="heading"` elements styled as `.text-eyebrow` or `uppercase` (`heading-eyebrow`, #185), a
   padding utility on `Card` / `MotionCard` or beside `cardClassName()` instead of a named `padding`
   step (`card-padding-override`, #188), margin, padding or `border-b` on `CardHeader` instead of its
   `divider` / `inset` spacing (`card-header-spacing`, #185), a `className` on
   `DialogShell` instead of its purpose `size` (`dialog-width-override`, #189), a hand-written
   `glass-card` class token outside `src/components/ui/` instead of `Card` / `MotionCard` /
   `cardClassName()` (`raw-glass-card`, #188), and `!important` in `src/**/*.css`.
2. Since Phase 4 (audit §5.6 item 4.5) every pattern is a hard zero — any match fails, with no
   baseline tolerance — except the allowlisted ones: `hex-literal` (stored risk-type colour data
   in `src/hooks/useRiskHubConfig.ts`) and `important-css` (the reduced-motion override in
   `src/index.css`, at most 4). The raw-element patterns also catch the bypasses
   (`motion.button` / `motion.input` / `motion.table`, `motion.create('button')`,
   `role="button"`, an `<a>` with `onClick` and no `href`).
3. Allowlisted per-file counts live in `frontend/scripts/quality/ui-consistency-baseline.json`
   and may only go down; a match in a file outside a pattern's allowlist fails.
   `npm run quality:ui-ratchet -- --update-baseline` locks in decreases and refuses increases;
   `--force` is reserved for pure file moves/renames and needs explicit PR review.
4. Module paths whose counts reached zero join the G-ESLINT clean paths
   (`DESIGN_CLEAN_PATHS` in `frontend/eslint.config.js`): there `npx eslint` hard-bans the same
   class patterns and raw `<button>`/`<input>`/`<textarea>`/`<select>`/`<table>` elements, so a
   regression fails lint instead of only the ratchet. The list only grows (audit §4.1, §5.5).
   Since W9 the clean paths are all of `frontend/src` with no pending exceptions: only the
   `components/ui` primitives, which own the raw elements, keep the class bans without the
   element bans (`DESIGN_CLASS_BAN_ONLY_PATHS`).

### Backend

Blocked by CI Ruff hard gate (`ruff check app`) and suppression budget gate (`python3 scripts/tools/suppression_budget.py`) against `backend/app/**`.

Production backend comment debt policy (`backend/app/**`):

1. Do not introduce `TODO`, `FIXME`, `HACK`, or `XXX` markers.
2. If deferred behavior must be documented, use an explicit explanatory comment
   that states current constraints and intended behavior without debt markers.
3. Link deferred work through tracked planning/docs artifacts instead of inline
   debt markers.
4. Suppression directives (`noqa`, `type: ignore`, `pylint: disable`) require an allowlist entry and must not increase the approved budget.

## Exception Lifecycle

Exceptions are defined in:

- `frontend/scripts/quality/debt-allowlist.json`
- `scripts/quality/backend-suppression-allowlist.json`

Each exception must include:

1. Rule id.
2. File path.
3. Line number (or range metadata if explicitly supported).
4. Owner (`team` or `person`) responsible for removal.
5. Linked issue id.
6. Expiration date in `YYYY-MM-DD`.
7. Brief reason.

Backend suppression allowlist entries must include:

1. File path.
2. Line number.
3. Match snippet for suppression directive.
4. Owner (`team` or `person`) responsible for removal.
5. Expiration date in `YYYY-MM-DD` (`expires_on`).
6. Brief reason.

## Expiration Policy

1. Expired exceptions fail `quality:debt`.
2. New exceptions without issue id or expiration date fail `quality:debt`.
3. Exception renewals require explicit review in PR.
4. Expired backend suppression entries fail `suppression_budget.py`.
5. New backend suppressions without allowlist match fail `suppression_budget.py`.
6. Total backend suppressions above allowlist `max_total` fail `suppression_budget.py`.

## CI Governance

1. Lint gates run in `.github/workflows/lint.yml`.
2. Security workflow must not contain contradictory lint gates with `continue-on-error`.
3. Lint failures are merge-blocking.

## Conservative Cleanup Policy

1. Only delete code classified as proven-unused.
2. Keep dormant but active-scope features documented.
3. Directory emulator remains retained unless product scope explicitly changes.
