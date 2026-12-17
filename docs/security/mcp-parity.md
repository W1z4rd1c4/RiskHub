# Comparing RiskHub with ChatGPT and Codex

[Specification #355](https://github.com/W1z4rd1c4/RiskHub/issues/355) requires the same effective
authorization, data visibility and business outcomes in both managed clients. The browser
provides the reference. The agent may require a visible preview, a confirmation or a trusted
identity step. An agent cannot expand its own authority.

## Establish the reference

1. Reconcile the [operation inventory](../../backend/app/integrations/mcp/operations.csv) against
   the mounted API. Read, export and change are distinct operations. A trusted handoff takes
   the user to an authenticated screen. Health, login protocol and mock routes remain internal.
   Include both supported methods of a compatibility route. The KRI update uses PATCH
   and accepts PUT as a compatibility alias (`kris.replace_kri`).
2. Walk every [journey](mcp-journeys.csv), including setup, UI-only actions, personal settings,
   approvals and administration. Split the allowed and boundary scenarios by actor, permission,
   object, field, workflow stage and identity profile. Use equivalent synthetic starting states.
3. For each action, compare visible details, links, totals, files, effective and pending changes,
   notifications and permissible audit. Verify that a refusal hides restricted data and has no
   unauthorized effects. Keep the same identity across clients for self-approval, continuity and
   revocation checks. Reset fixtures between independent writes.
4. Verify the protocol over HTTP and use Playwright for browser journeys. Capture real client
   evidence for display order, authentication, user confirmation, reconnect and cancellation.
   A simulated protocol request cannot demonstrate those behaviors.

Run from the backend directory with the development dependencies installed.

```sh
python -m scripts.mcp_coverage --cases
python -m pytest -q --no-cov ../tests/backend/pytest/test_mcp_coverage.py
```

The first command reports the minimum cases for the current inventory. A green inventory
check says nothing about whether an installation or client works. Keep test accounts,
credentials, raw conversations and customer evidence outside Git.

## Evidence review

Use a JSON array of synthetic comparison records. Each record identifies a case, surface
(web, chatgpt or codex), profile, actor, client version and full candidate revision.
Record status, normalized result, effects and a reference to sanitized evidence. Keep
the direct test output and any required explanation of presentation differences in the
controlled run artifacts. Only mark an observation verified after reviewing that evidence.
Use a distinct evidence reference per surface. For each group record the same
`environment` (installation and database profile), `state` (fixture and workflow state)
and `difference` (expected presentation or safety difference, or `none`).
Match the actor, profile and normalized
business result and effects across each group. When an intentional difference applies,
compare compliance with the documented rule and retain the actual outcomes for review.
Each case needs a baseline group. Use an optional `variant` name to add complete
three-surface comparisons for additional actors, profiles or workflow stages.

```sh
python -m scripts.mcp_coverage --evidence "$RUN_EVIDENCE" --revision "$CANDIDATE_COMMIT"
```

Missing, stale, skipped or duplicate checks keep integration verification open. The
inventory is a lower bound. Review the full set of roles, permission branches, profiles
and transitions against the candidate before approving any integration release.
