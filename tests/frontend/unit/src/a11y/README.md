# tests/frontend/unit/src/a11y

Vitest unit tests guarding accessibility invariants: an aria-label sweep across
rendered surfaces (`ariaLabelSweep.test.tsx`) and contracts that pin the
`jsx-a11y` ESLint severity, strict-zero evidence policy, and Playwright a11y
collection (`eslintConfigJsxA11ySeverity.test.ts`,
`jsxA11yZeroPolicy.test.ts`, `playwrightA11yCollection.test.ts`), seeded
violations proving the `jsx-a11y` rules run on the installed ESLint
(`jsxA11yRuntime.test.ts`), and translated names for shared icon-only buttons
(`iconButtonNames.ax01.test.tsx`, AX-01).
