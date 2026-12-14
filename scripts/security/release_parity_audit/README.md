# scripts/security/release_parity_audit

## Purpose

Package-backed release parity audit harness.

## Contents

- `audit.py`
  - Main `ReleaseParityAudit` implementation.
- `cli.py`
  - Argument parsing (including the identity-lane flags) and command-line entrypoint;
    `audit.py`'s own `parse_args`/`main` delegate here.
- `decision.py`
  - Findings and the GO/NO-GO decision, including the identity-lane `P1` findings and
    the lane summary recorded in `decision.json`.
- `decision_gate.py`
  - Standard-library `GO` gate the release workflows run with `if: always()` after the
    audit: prints the decision, each `P0`/`P1` finding id with its one-line reason and the
    lane statuses from `decision.json`/`findings.json`, appends them to
    `--step-summary`, and exits 0 only for a `GO` nothing contradicts: `findings.json`
    holds no finding, and `decision.json` carries only the writer's fields with
    `required_failures` 0, every `finding_counts` entry 0 and `identity_lanes` complete
    with no blocking lane (missing or malformed evidence, a missing counter, a severity
    outside `decision_contract.py` compared case-insensitively, or a JSON object that
    repeats a key, fails closed).
- `decision_contract.py`
  - Standard-library severities and `decision.json` field names shared by the writer
    (`decision.py`) and the gate.
- `types.py`
  - Shared result dataclasses.
- `identity_lanes.py`
  - ADR-019 identity deployment-method lane matrix (`entra-docker`, `entra-linux`,
    `custom-docker-required`, `custom-docker-optional`, `custom-linux-required`,
    `custom-linux-optional`), its per-lane status semantics and the negative-network
    result evaluator.
- `negative_network_boundary.py`
  - Standard-library rule set for a closed negative-network Docker boundary, shared by
    the lane producer and the `identity_lanes.py` evaluator.
- `negative_network_exits.py`
  - Standard-library rule for when a negative-network lane's processes succeeded,
    shared by the lane producer (its `exit_code`) and the `identity_lanes.py` evaluator.
- `strict_json.py`
  - Standard-library JSON parsing that refuses repeated object keys, for the decision
    gate and the negative-network results.

## Notes

- `scripts/security/run_release_parity_audit.py` remains the thin public wrapper used by CI and local commands.
- `cli.py` is the command entrypoint wrapper.
- `audit.py` owns orchestration and report generation.
- Keep CLI behavior compatible with `scripts/security/run_release_parity_audit.py` callers and contract tests.
- `env_preparation.prepare_prod_env_files` takes `method` (`entra` or `custom`) and
  `mfa_policy`; it never mixes the two methods' keys.

## Identity Deployment-Method Lanes

Every full run executes the lane matrix before the decision phase;
`--identity-lanes-only [--identity-lane <id> ...]` (or
`make -f scripts/Makefile release-parity-identity-lanes PARITY_LANES="<id> ..."`) runs
only the matrix and writes no `decision.json`.

- Each lane renders `riskhub.env` from its own method template
  (`scripts/deploy/templates/riskhub.env.example` or `riskhub-native.env.example`),
  builds its secret directory from the shared files plus its own
  `IDENTITY_METHOD_SECRET_FILES`, asserts `foreign_identity_method_inputs` is empty,
  and requires `render.py validate-profile` to print the lane's method and
  `render.py admit-release --secret-dir` to admit it.
- Every lane also proves a mixed config (one foreign key) and a mixed secret directory
  (one foreign secret file) are refused by name, renders and revalidates the
  target runtime, and runs the target check (`deploy.sh deploy --target docker
  --dry-run`, or the Linux unit/site/nginx renders plus shell syntax checks).
- Entra lanes run the offline stubbed-Graph regressions; native lanes run the native
  deploy-contract regressions (once per run, with `RISKHUB_IDENTITY_LANE_PYTHON`,
  `BACKEND_PYTHON`, `backend/.venv` or `backend/venv`, whichever has pytest).
  Without such an interpreter those checks are `INFRA_BLOCKED`, naming why each
  candidate was refused (no `backend/` directory, not a file, probe could not run,
  missing pytest/app dependencies); the probe never aborts the audit.
- Status is exactly one of `PASS`, `FAIL`, `INFRA_BLOCKED`, `SKIPPED_BY_OWNER`
  (precedence in that order: any `FAIL` wins, then any missing or blocked check).
  Only `entra_real_tenant` and `linux_runtime` may be `SKIPPED_BY_OWNER` (#208 owner
  amendment 2026-09-26), never in a mandatory lane; a skipped lane is never `PASS`.
- `custom-docker-*` lanes are mandatory and consume the negative-network result
  `tests/results/identity-negative-network/<lane-id>.json` (override with
  `--negative-network-results DIR`). A missing file is `INFRA_BLOCKED`; a malformed,
  stale (other candidate SHA), mismatched or incomplete file is `FAIL`, and so is a file
  in which any JSON object repeats a key (`strict_json.py`). Required
  fields: `schema` = `riskhub.identity-negative-network.v1`, `lane`, `method`,
  `target`, `mfa_policy`, `candidate_git_sha`, `status` (`PASS`/`FAIL`/`INFRA_BLOCKED`,
  optional `reason`), integer `microsoft_identity_connection_attempts` (must be 0),
  `exit_code` (the integer 0; not `false` or `0.0`), a non-empty `process_exits` list in
  which every process succeeded by the producer's own rule (`negative_network_exits.py`:
  exit 0, or 0/-15/143 for a process the lane stopped; an integer `exit_code` and a
  boolean `stopped_by_lane` each), `blocked_hosts` containing
  `*.<suffix>` for every Microsoft identity suffix the egress recorder refuses, and
  `journeys` covering
  `startup`, `onboarding`, `login`, `refresh`, `admin`, `status`, `doctor`, `recovery`,
  `upgrade`, `restore` (#208 items 9, 17 and 24).
  A `PASS` must also be non-vacuous: an `attempts` list whose Microsoft attempts
  recount to the attempt field and which is empty (every `host` is reclassified with
  the recorder's own `is_microsoft_identity_host` from
  `tests/backend/pytest/_native_egress_recorder.py`, whatever its `violation` label),
  no Microsoft identity host among `internal_destinations`, every
  `internal_destinations` host equal to a declared `internal_dependencies` host (a
  loopback address counts as a declared `localhost`; a Docker result may also use the
  `boundary.gateway` it records) with a numeric port, since an IP literal is never
  classified, `observed_events` > 0, and `internal_dependencies` (`postgres`, `redis`,
  `smtp` as `host:port`) whose ports all appear in `internal_destinations`. A Docker-target result
  also needs `images` (`runtime`/`dbtasks` tags), `image_ids` (`sha256:<64 hex>` each)
  and a closed `boundary`. The boundary rules live only in
  `negative_network_boundary.py`, which the producer
  (`tests/backend/pytest/_native_network_boundary.py`) also imports, so it can never
  write a `PASS` this evaluator rejects: a non-empty string `network`;
  `dns_sinkhole`, `forward_blocked`, `input_blocked` and `rules_present_after_run`
  each literally `true`; `probe_results` `external_tcp`, `microsoft_dns`,
  `external_dns_udp` and `host_input` each exactly `blocked`; `control.internal_tcp`
  exactly `reachable`; `probe_stages` exactly `["before_run", "after_run"]` (the
  recorded probe outcome is the one taken after the journeys); `reject_rule_hits`
  an integer (not a boolean) above 0; and a `rules` list containing
  `-A FORWARD -j DOCKER-USER (FORWARD position 1)`, the producer's record that Docker's
  DOCKER-USER jump was `FORWARD`'s first rule at install and after the run (a rule above
  it would decide forwarded packets before the boundary jump is consulted).
- CI producers: the Release Parity Gate (`release.yml`), the audit-only readiness
  workflow and `release-parity-fast.yml` run `make -f scripts/Makefile
  identity-negative-network` against disposable PostgreSQL/Redis before evaluating the
  lanes. In the fast workflow, `native-negative-network` uploads one artifact per
  `custom-docker-*` lane and each of those `identity-lanes` jobs downloads only its own;
  Entra and Linux lanes never read native evidence. The fast workflow's full audit
  (`parity-fast`) also needs that job, downloads both results and installs the same
  `backend/.venv` regression interpreter as the release gates (from
  `backend/requirements-dev.txt`; `backend/venv` stays the dependency-parity evidence),
  so its lane phase sees the same evidence as the lane jobs. A failed producer still
  lets every consumer run (`!cancelled()`), so the affected lane is `INFRA_BLOCKED` (no
  file) or `FAIL`, never `PASS`, and the full audit is `NO-GO`.
- `--lane-summary` prints a secret-free per-lane summary to stdout (lane status, every
  check status, one-line reasons for non-passing checks, and for `custom-docker-*` the
  negative-network `schema`, `status`, `candidate_git_sha`, `mfa_policy`, Microsoft
  attempt count, `exit_code`, `observed_events`, `blocked_hosts`, `journeys`, `images`,
  `image_ids` and `boundary`); `--lane-summary-file FILE` appends the same summary as
  Markdown (CI passes `$GITHUB_STEP_SUMMARY`; an empty or directory path is rejected
  before the audit runs). Workflow jobs that run lanes use both so the evidence stays
  readable when artifacts cannot be downloaded. The full-audit steps of `release.yml`
  and the readiness workflow run inside `env -i` shells without `GITHUB_STEP_SUMMARY`,
  so they pass `--lane-summary` only and `decision_gate.py` writes the step summary.
- Every full run prints, last, `Release parity decision: <GO|NO-GO>`, the number of
  `P0`/`P1` findings and up to 25 of them as `- <id>: <summary>` with allowlisted scalar
  details (lane status, return codes, the nested prod-readiness audit's failed required
  command ids, evidence errors); nested payloads and secret values are never printed.
- Evidence: `fingerprints/identity-lanes.json` (per-lane checks, reasons, log paths,
  template SHA-256, secret file names only), `decision.json` `identity_lanes`,
  `run_status.json` `identity_lanes`, and the report's lane table. Any lane that blocks
  release, or an incomplete matrix, adds a `P1-identity-lane-*` finding (`NO-GO`).
