# frontend/src/pages/dashboard

## Purpose

Internal modules behind the public `@/pages/DashboardPage` route facade.

## Notes

- Keep the route entrypoint stable through `frontend/src/pages/DashboardPage.tsx`.
- Extract presentation/state helpers here instead of regrowing the route component.
- Overview composition (#183): KPI cards use the content-aware `STAT_GRID_CLASS` track
  (`auto-fit`, 11rem minimum) for 3–6 capability-visible metrics; the Control Execution chart
  owns the main track and both KRI widgets form its side column from `xl` (20–24rem), sitting
  in one two-up row below the chart at 1024–1279px; the Gross/Net matrices sit side by side only
  when each card fits the full 5×5 matrix (29rem). The Issues summary is a 17–20rem side column
  beside the aging/severity chart pair from `xl` and stacks above that two-up chart row at
  1024–1279px (`ISSUES_ROW_CLASS`). `ui-composition-geometry.spec.ts` asserts this at
  1024/1280/1440/1920 in all themes and both locales, and again with long EN/CS labels, large
  formatted values, empty regions and a held (loading) overview request.
- Motion (#191): sections, the quarterly comparison, its metric cards and the matrix cells
  render in place once data is ready, with no entrance slide or scale and no Framer `delay` /
  `delayChildren` sequences (UI ratchet `motion-delay`, hard zero). What moves is feedback from
  the motion vocabulary (`components/ui/README.md`): matrix-cell press, the filter panel and
  chips (`disclosure`), a Risk Committee exposure bar moving to a new reading (`valueChange`,
  mounted at its value), hover colours. Reduced motion removes all of it (CSS rule,
  `MotionPreferences`, `useMotionTransition`; numeric Framer durations are ratchet
  `motion-duration`, hard zero).
- States (#191): the overview's first load and failure are page-level (nothing to show);
  the KRI breach and KRI status widgets load, fail and retry inside their own card.
- The freshness pill is an operational timestamp: 12px sentence case (`text-xs`), not an
  `text-eyebrow` label (#181).
