# CLAUDE.md

General repository guidance, architecture locks, authorization contracts,
testing conventions, and contributor rules live in [AGENTS.md](AGENTS.md).
Documentation and work-tracking authority is defined in
[docs/DOCUMENTATION_OWNERSHIP.md](docs/DOCUMENTATION_OWNERSHIP.md).

This file contains only Claude-specific orchestration and tool-use deltas. If a
task explicitly forbids subagents, that task-level instruction overrides the
default orchestration model below.

## Orchestration model

**The main chat is an orchestrator only.** Real work — file reads, multi-file analysis, code review, audits, lint/test runs, broad refactors — runs in **Opus subagents** dispatched via the `Agent` tool. The main thread plans, dispatches, synthesizes. It does not investigate.

### When to delegate (default)

- Any task that requires reading more than ~3 files to answer.
- Any audit, review, refactor verification, or pre-commit check.
- Any run of `ruff`, `mypy`, `pytest`, `tsc`, `eslint`, or `scripts/security/validate_authz_capability_contract.py`.
- Any cross-cutting search across the codebase.

Direct reads / Bash in the main thread are reserved for: looking up a single line the user just referenced, verifying a single subagent's spot finding, or trivial one-shot commands (e.g. `git status`).

### Dispatch rules

- **Always pass `model: "opus"`** when dispatching review / audit / architecture / security work. Smaller models miss things and fabricate findings.
- **Parallelize independent work** — if you need backend, frontend, and docs reviewed, dispatch all three `Agent` tool calls in a single message. Do NOT sequence them.
- **Self-contained prompts** — subagents see no conversation context. Bake into the prompt: working directory, file paths, what to look for, output format, length cap, what *not* to do.
- **Quote-don't-paraphrase** — instruct subagents to copy exact `file:line` snippets (≤15 words) for every finding. Hallucinated paraphrases are the dominant failure mode.
- **Empirical over opinion** — spawn an agent that actually runs the gate (`ruff`, `mypy`, `pytest`, the authz contract validator). Don't ask another agent for an opinion on whether code is clean.
- **NEW vs PRE-EXISTING triage** — when lint or type-check fails, dispatch an agent that builds a baseline worktree (`git worktree add --detach <path> origin/main`, then `npm ci` in its `frontend/`), runs the same command in both trees and diffs the outputs. Do not symlink another checkout's `frontend/node_modules`: every tsconfig writes its `tsBuildInfoFile` under `./node_modules/.tmp/`, so shared `node_modules` shares incremental build state and `tsc -b` can report a tree up to date when it is not; `npm ci` also follows the baseline's own lockfile. Backend tools in the baseline use the main checkout's interpreter: pass `BACKEND_PYTHON=<main checkout>/backend/venv/bin/python` to `scripts/Makefile` targets, or call `<main checkout>/backend/venv/bin/<tool>` directly. Never use `git stash`: in multi-agent work it captures and can destroy other agents' uncommitted changes. The question that matters is "what did THIS PR introduce?".

### Adversarial rounds for high-stakes work

For pre-commit audits, security reviews, and refactor verifications, run multi-round adversarial review with fresh agents each round:

1. **Round 1** (~4 parallel Opus agents): per-domain initial pass — backend services, backend endpoints, frontend, docs/tests.
2. **Round 2** (~7 parallel Opus agents): adversarial re-review — explicitly tell agents Round 1 produced false flags and to verify each finding by reading the current file. Add: cross-reference integrity, security/authz deep-dive, migration safety, real quality-gate runs.
3. **Round 3** (~3 parallel agents): triage findings — ruff NEW-vs-pre-existing (baseline-worktree diff), mypy NEW-vs-pre-existing (baseline-worktree diff), validate remaining yellows as REAL / FALSE-FLAG / PRE-EXISTING / TRIVIAL.

Each round uses fresh agents that did NOT see prior findings (or that were briefed adversarially). Synthesize only at the end.

### Reporting format

Subagent reports and the final synthesis use the same shape:

- 🔴 **Critical / blocking**
- 🟡 **Should fix before commit**
- 🟢 **Observations / nice-to-have**
- ✅ **Verified clean** (one line each)

Every finding cites `file:line` and quotes ≤15 words from the file.

### Anti-patterns

- Reading 20 files in the main thread to "understand the codebase". Spawn an `Explore` or `code-explorer` agent.
- Repeating an audit yourself after a subagent did it. If you don't trust the result, dispatch a fresh agent to verify — not yourself.
- Running large lint/test suites in the main thread (output bloats main context). Always delegate.
- Sequencing independent agent calls. If they don't depend on each other, they go in one message with parallel tool uses.
- Trusting a single agent on a high-stakes finding. Adversarial Round 2 catches Round 1 hallucinations.

## Agent skills

### Issue tracker

Issues are tracked as **GitHub issues** on `W1z4rd1c4/RiskHub` via the `gh` CLI. External PRs are **not** a triage surface. See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical five-role vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`), all present as GitHub labels. See `docs/agents/triage-labels.md`.

### Domain docs

**Single-context**: `docs/adr/` at the repo root; `CONTEXT.md` glossary at the repo root (extended via `/grill-with-docs`). See `docs/agents/domain.md`.
