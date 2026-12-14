# scripts/install_lib

## Purpose

Stdlib-only Python control plane behind the public `./scripts/install.sh` wrapper.

## Contents

- `cli.py`
  - Argument parsing and top-level command dispatch.
- `common.py`
  - Shared path, prompt, env-file, and command helpers.
- `production_identity.py` resolves the operator choice and preserves the installed tuple.
- `identity_diagnostics.py` reads safe runtime diagnostics and checks onboarding completion.
- `production.py`
  - Demo/dev/production/upgrade/verify orchestration.
- `status.py`
  - Status payload builders and human output.
  - The dev payload's `node` entry checks the PATH Node against the `engines.node`
    floor, read through `scripts/security/release_parity_audit/startup_preflight.py`.
- `doctor.py`
  - Doctor payloads and safe repair orchestration.
  - The dev doctor reports `node_major_invalid` when the active `node` on `PATH`
    is missing or outside the `engines.node` range (`^24.15.0`: below 24.15 or
    another major, such as 26), using the same `status.py` resolver as the status
    payload's `node` entry. It checks only that active Node: `scripts/dev.sh` can
    still start with an in-range fallback (`NODE24_BIN`, Homebrew `node@24`, or an
    nvm v24 install) when the active one is out of range.
- `runtime_state.py`
  - `install-state.json` lifecycle metadata helpers.

## Notes

- Keep `scripts/install.sh` as the stable public entrypoint.
- New installer behavior must remain covered by `tests/backend/pytest/test_install_script_contracts.py`.

The identity deployment method is chosen explicitly for a fresh install:
`--user-management entra` or `--user-management custom` (native, with required MFA by
default or explicit `--mfa-policy optional`); unattended fresh installs without the
flag fail. Existing configuration keeps its recorded method (ADR-019). Doctor does not
scaffold missing production secrets or change identity authority. Runtime diagnostics
distinguish delivery degradation, security unavailability, pending account enrollment
and `release_admission=refused` for an incomplete secure native profile.
