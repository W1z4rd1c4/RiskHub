# scripts/quality

## Purpose

Versioned quality-gate policy inputs and allowlists.

## Contents

- `backend-suppression-allowlist.json`
- `validate_additive_evidence_docs.py`: compares dated evidence under `docs/audits/`, `docs/dora-ict-register/` and `docs/security/reports/` at the merge base of `--base-ref` and `HEAD` with the working tree, and fails when an existing line is changed or removed, a protected file is deleted, moved or renamed, or a binary file or symlink is not byte-identical, unless a commit in `<base-ref>..HEAD` declares `Evidence-Correction: <path> <reason>` (see `docs/development/README.md`). Run by `make -f scripts/Makefile quality-repo-contracts`.

## Notes

Allowlist entries must include owner, expiry, and reason. Keep this folder in sync with `scripts/tools/suppression_budget.py`.
