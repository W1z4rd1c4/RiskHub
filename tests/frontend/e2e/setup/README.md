# tests/frontend/e2e/setup

## Purpose

Playwright E2E suite for `setup`: demo-suite global setup plus the isolated native
identity harness.

## Contents

- `global-setup.ts`
- `test-data.ts`
- `native_fixture.py` — prepare a fresh loopback native fixture (`prepare`) and serve
  its API (`serve [--mfa-policy]`, the policy override models an operator restart)
- `native_mail_handoff.py` — test-only mailbox reading an invitation or reset link
  (`--kind invitation|reset`) into a 0600 handoff
- `native_acceptance.py` — run every native spec for one `LOCAL_MFA_POLICY` with a
  fresh fixture per spec (used by `identity-local.yml`)
- `native_plugin_trial.py` runs the [isolated plugin rehearsal](../../../../docs/TESTING.md#private-plugin-browser-rehearsal) against a verified Linux bundle with disposable infrastructure.
- `native_browser_helpers.ts` — enrollment/login/TOTP helpers, browser egress log and
  `native-browser-<policy>.json` evidence, spec-owned API restart

## Notes

Keep this README updated when responsibilities or structure in this folder change.
See docs/TESTING.md ("Native login and account-security browser coverage").
