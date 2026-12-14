# scripts/quality

## Purpose

Versioned quality-gate policy inputs and allowlists.

## Contents

- `backend-suppression-allowlist.json`
- `validate_additive_evidence_docs.py`: fails when a diff against `--base-ref` changes or removes an existing line of dated evidence under `docs/audits/`, `docs/dora-ict-register/` or `docs/security/reports/`, unless a commit in the range declares `Evidence-Correction: <path> <reason>` (see `docs/development/README.md`). Run by `make -f scripts/Makefile quality-repo-contracts`.

## Notes

Allowlist entries must include owner, expiry, and reason. Keep this folder in sync with `scripts/tools/suppression_budget.py`.
