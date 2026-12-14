# Skills Resolution

Canonical skill-resolution contract for Codex in this repository.

The repository ships no skills. `.codex/` is gitignored (`.gitignore`, "Codex /
agent local tooling"), so no `.codex/` path is tracked: a `./.codex/skills/`
directory exists only in a checkout where someone created it, and is never
shared through the repository.

Codex resolves skills from:

1. User: `$CODEX_HOME/skills/` (usually `~/.codex/skills/`)
2. Checkout-local, untracked: `./.codex/skills/`, when present

Usage rule:
- Use skills when the task clearly matches a skill workflow.

Operational note:
- This repository does not provide or support a repo-managed skill installer.

Verification date:
- 2026-02-16
- 2026-12-14: `git ls-files` lists no `.codex/` path, and `.gitignore` ignores `.codex/`.
