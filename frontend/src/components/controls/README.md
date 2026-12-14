# frontend/src/components/controls

## Purpose

UI components for `controls` area.

## Contents

- `ControlGaugeCard.tsx`

## Notes

`ControlGaugeCard.tsx` renders the canonical backend-derived control
`monitoring_status` (`new`, `needs_review`, `failed`, `passed`) and should not
recompute execution-health logic locally. It is the one linked-control card
(Risk → Controls and Vendor → Controls): a domain adapter over the compact
`RelatedRecordSummary` (#188) with the risk-level gauge as its body,
frequency / effectiveness / department as metadata and a `lifecycle`
(draft / archived) status.

Keep this README updated when responsibilities or structure in this folder change.
