# tests/frontend/unit/src/components/__tests__

## Purpose

Folder for `tests/frontend/unit/src/components/__tests__` implementation assets.

## Contents

- `ControlForm.helpers.test.ts`
- `ExecutionHistory.test.tsx`
- `RiskScoreMatrix.test.tsx`
- `RiskQuickViewModal.thresholds.test.tsx` (ADR-008 configured thresholds, PG-02)
- `RiskQuickViewModal.focus.test.tsx` (#188: focus returns to the linked-risk summary that opened the quick view, under StrictMode)

## Notes

`ExecutionHistory.test.tsx` covers canonical execution-result rendering and the
fallback behavior for unknown results.

Keep this README updated when responsibilities or structure in this folder change.
