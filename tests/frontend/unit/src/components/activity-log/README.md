# tests/frontend/unit/src/components/activity-log

Focused unit tests for activity-log presentation components and regressions.

Keep tests here limited to render, formatting, and privacy behavior for the activity-log UI surface.

`ActivityLogFilterBar.test.tsx` covers the filter bar's pressed-state view modes on the shared segmented control (#187), named controls, the one visible-label frame of the four filters (#186; their rendered alignment is `tests/frontend/e2e/ui-control-alignment.spec.ts`) and translated action options (AX-04, GAP-D-02).
