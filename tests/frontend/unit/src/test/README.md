# tests/frontend/unit/src/test

## Purpose

Folder for `tests/frontend/unit/src/test` implementation assets.

## Contents

- `mocks/`
- `utils.tsx`
- `labelInName.ts`: `expectLabelInName`, the WCAG 2.5.3 Label-in-Name check
  (painted words contained in the `aria-label`, as axe's
  `label-content-name-mismatch` measures it: parentheticals dropped, text
  nodes joined without separators; accented words are kept whole, which is
  stricter than axe). `labelInName.test.ts` pins that behaviour.
- `matchers.ts`: typed wrappers for Vitest's untyped asymmetric matchers
  (`anything`, `objectContaining`) and `containingText`, a literal-escaped
  RegExp for jest-dom text matchers such as `toHaveAccessibleDescription`,
  whose expected value is typed `string | RegExp | element`.
  `matchers.test.ts` pins the substring and escaping behaviour.

## Notes

Keep this README updated when responsibilities or structure in this folder change.
