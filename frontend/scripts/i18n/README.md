# frontend/scripts/i18n

## Purpose

Folder for `frontend/scripts/i18n` implementation assets.

## Contents

- `allowlist.json`
- `inventory-ui-text.mjs`
- `plural-allowlist.json`
- `scan-hardcoded-ui.mjs`
- `validate-key-usage.mjs`
- `validate-parity.mjs`
- `validate-plurals.mjs`

## Notes

- `scan-hardcoded-ui.mjs` flags single-word JSX text. Use literal `tokens`, named `tokenPatterns`
  (`iso-27001`, `code`, `symbols`) or file-local `scopedExceptions` in `allowlist.json`.
  Stale scoped exceptions and unknown patterns fail the scan.
- `validate-plurals.mjs` (`npm run i18n:validate:plurals`) requires `{{count}}` strings to be plural
  families (`cs` `_one/_few/_other`, `en` `_one/_other`) with zero tolerance.
  `plural-allowlist.json` names the `percentage`, `label-value` and `tally` forms and records
  the reason for each exemption. `validate-key-usage.mjs` treats a plural family
  (`key_one`, `key_other`, ...) as an existing key. See `docs/LOCALIZATION.md`.

Keep this README updated when responsibilities or structure in this folder change.
