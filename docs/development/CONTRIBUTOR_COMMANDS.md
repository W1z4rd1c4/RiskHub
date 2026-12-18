# Contributor Command and CI Contract

> **Owner**: RiskHub Maintainer
>
> **Audience**: Contributors, reviewers, CI maintainers
> **Change rule**: update this document, its machine contract, validator, and
> evidence together whenever command meaning or workflow topology changes.

RiskHub retains a broad internal automation surface for database, browser,
security, release, migration, and evidence workflows. Routine contributors use a
small stable façade:

```bash
./scripts/riskhub.sh <command>
```

The façade delegates to existing supported scripts and `scripts/Makefile`
targets. It does not reimplement their logic.

## Stable Commands

| Command | Canonical delegate | Meaning and side effects |
|---|---|---|
| `setup` | `./scripts/install.sh doctor --mode dev --repair` | Repairs dependency state, starts DB-only infrastructure, and starts daemonized backend/frontend services. It does not reset application data. |
| `dev [options]` | `./scripts/install.sh dev [options]` | Starts the supported local contributor workflow and forwards options such as `--backend`. |
| `lint` | `make -f scripts/Makefile lint lint-types` | Runs frontend lint/type/build/debt checks, backend Ruff and suppression checks, and backend mypy. |
| `test` | `make -f scripts/Makefile test` | Runs the default backend regression contract, excluding PostgreSQL-only and benchmark markers. |
| `e2e` | `make -f scripts/Makefile test-e2e` | Runs the guarded Playwright matrix and retains the explicit test-database safeguards. |
| `release-check` | `make -f scripts/Makefile release-parity-audit` | Runs the full local release-parity audit. It stops local development processes and tears down the active Compose stack before exercising runtime paths, so it may interrupt the current environment. It writes evidence under `tests/results/`. |
| `clean` | `make -f scripts/Makefile clean` | Tears down Compose volumes and removes Python/pytest caches, `node_modules`, frontend build output, coverage, and test results. It intentionally keeps `backend/venv`. |
| `help` | façade help | Prints this stable command set and the advanced-target discovery command. |

Environment variables pass through to the delegate. The façade does not bypass
safety guards, change exit codes, or supply alternate defaults.

## Advanced Surface

Specialized targets remain discoverable through:

```bash
make -f scripts/Makefile help
```

Use them for PostgreSQL-only tests, architecture locks, documentation topology,
security probes, deployment verification, migration rehearsals, release
publication, and benchmark lanes. Do not add a specialized target to the stable
façade unless it is a frequent end-to-end task with durable semantics.

## CI Gate Map

[`ci-gate-contract.json`](./ci-gate-contract.json) is the executable inventory.
It records exact workflow event filters, every governed job, protected-main
placement, owner, purpose, runtime budget, first-triage action, exact job
conditions, and blocking/advisory semantics. The validator compares these facts
to the actual YAML and rejects duplicate providers for protected check names;
generic event-name and substring checks are insufficient.

The machine contract records the reviewed Git blob SHA for `release.yml`
and an independent SHA-256 digest of its contents. Review every workflow
change and refresh both `git_blob_sha` and `content_sha256` using the
[contributor instructions](README.md).

Runtime ranges are maintained review budgets, not SLAs. Three consecutive
successful runs above an upper bound trigger owner review; product, security,
database, or release assurance must not be removed merely to meet the budget.

`Required` reflects the protected-`main` settings snapshot verified on 2026-10-10
through the GitHub branch API (eleven required contexts). A required check must have exactly one pull-request provider that emits
that context for every applicable PR.

| Check | Workflow | Execution lane | Budget | Owner | Purpose | First triage action |
|---|---|---|---|---|---|---|
| `Frontend Unit Tests` | `lint.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual dispatch (input `base_ref`) | 3-10 min | Frontend | Enforce frontend unit behavior and coverage floor. | Run `cd frontend && npm run test:coverage`. |
| `PR Merge Result Build` | `lint.yml` | PR to `main`/`develop` only (not push or manual dispatch: it builds the synthetic merge commit); required; exact condition `github.event_name == 'pull_request'` | 2-6 min | Frontend/Release | Build the synthetic merge result and catch integration-only failures. | Update the branch and reproduce the merge-candidate build. |
| `Backend Quality` | `lint.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual dispatch (input `base_ref`); required | 2-8 min | Backend | Enforce Ruff, mypy, and suppression budgets. | Run `./scripts/riskhub.sh lint`. |
| `Frontend + Repo Contracts` | `lint.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual dispatch (input `base_ref`); required | 6-15 min | Repository | Enforce frontend lint/type/build, the UI-consistency ratchet (`npm run quality:ui-ratchet`), the i18n gate (`npm run i18n:test`: locale parity and required plural forms), and repository/documentation/policy contracts. | Run the named failing command from `lint.yml`. |
| `Backend SQLite Regression` | `backend-postgres.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual dispatch (input `base_ref`) | 55-95 min | Backend | Run the default fast backend regression contract on SQLite. | Run `make -f scripts/Makefile test`. |
| `Backend Postgres Regression` | `backend-postgres.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual dispatch (input `base_ref`) | 20-35 min | Backend/Data | Verify migrations, constraints, locking, and PostgreSQL behavior. | Run `make -f scripts/Makefile test-postgres-ci` against the test DB. |
| `Classify Playwright E2E Scope` | `e2e.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual | 1-3 min | Product/QA | Decide whether the changed paths require the desktop Playwright suite. | Inspect the changed-path base and classifier output. |
| `Playwright E2E Shard ${{ matrix.shard }}/4` | `e2e.yml` | Product-affecting changes; four isolated serial shards | 8-30 min | Product/QA | Run one isolated quarter of the desktop Playwright suite. | Download the failing shard artifacts and reproduce the named tests. |
| `Playwright E2E Tests` | `e2e.yml` | Always-run shard aggregator; required | 15-35 min | Product/QA | Require successful shards and verify accessibility execution across their reports. | Open the failing shard and reproduce only the named tests. |
| `Production Profile Smoke` | `e2e.yml` | Product-affecting changes (`needs.e2e-scope.outputs.run-e2e == 'true'`); PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual | 5-20 min | Backend/Security | Verify production-profile startup, headers, SSO, Redis, and disabled docs. | Inspect `prod-smoke-backend.log` and reproduce the profile. |
| `Docker Onboarding Smoke` | `startup-smoke-pr.yml` | PR to `main`/`develop`/`feat/identity-group-*`; sole protected-context provider; required | 8-20 min | Deployment/Operations | Verify the public Docker onboarding path against the exact PR head. | Download `startup-smoke-pr` and inspect Compose/service logs. |
| `Docker Onboarding Smoke (Scheduled)` | `startup-smoke.yml` | Push to `main`/`develop`; `45 2 * * *`; manual; not a PR provider | 8-20 min | Deployment/Operations | Verify public Docker onboarding outside the PR lane. | Download `startup-smoke` and inspect Compose/service logs. |
| `Frontend Container Injected Finding Contract` | `frontend-container-gate-contract.yml` | Path-filtered PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual; blocking workflow but not required on protected `main` | 1-5 min | Security/Supply Chain | Prove the production frontend container gate rejects an injected qualifying CRITICAL Trivy finding. | Download `frontend-container-injected-finding-evidence`, inspect its SARIF/status JSON, then run the frontend gate validator and focused contract tests. |
| `Public Repo Hygiene` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`); required | 1-5 min | Security/Repository | Prevent tracked privacy, path, and public-repository hygiene regressions. | Run `make -f scripts/Makefile public-repo-hygiene`. |
| `Workflow Pin Validation` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`) | 1-5 min | Security/Repository | Enforce immutable workflow, service-image, and scanner references. | Run workflow-pin and repository-hardening validators. |
| `Authorization Capability Contract` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`); required | 1-5 min | Security/Authorization | Prevent authorization and capability-contract drift. | Run the authorization contract validator and reconcile both mirrors. |
| `Python Security (Bandit + pip-audit)` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`); required | 3-12 min | Backend/Security | Block high-severity Python SAST and dependency findings. | Download Bandit and pip-audit JSON. |
| `Frontend Security (npm audit)` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`); required | 2-8 min | Frontend/Security | Block high-severity frontend dependency vulnerabilities. | Run `cd frontend && npm audit --audit-level=high`. |
| `Frontend i18n (Parity + Hardcoded Scan)` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`) | 2-8 min | Frontend | Enforce locale parity, the plural-form ratchet, and prevent hardcoded user-facing strings. | Run `cd frontend && npm run i18n:test`. |
| `Redis Resilience Integration (non-blocking)` | `security.yml` | Schedule only; exact condition `github.event_name == 'schedule'`; advisory | 5-15 min | Backend/Resilience | Exercise Redis failure/recovery behavior without blocking PRs. | Inspect the scheduled pytest artifact and reproduce the Redis marker. |
| `Container Scan (Trivy + SBOM Correlation)` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`); required | 8-25 min | Security/Supply Chain | Evaluate built images and correlate backend SBOM findings. | Download container reports and separate Trivy, Grype, and infrastructure outcomes. |
| `DB Tasks Container Scan (Trivy + SBOM Correlation)` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`) | 5-20 min | Security/Supply Chain | Block HIGH/CRITICAL findings in the built DB-task image, including PostgreSQL tooling. | Download DB-task reports and inspect Trivy, SBOM identities, and Grype findings. |
| `Secrets Detection (Gitleaks)` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; nightly/weekly schedule; manual dispatch (input `base_ref`); required | 1-5 min | Security | Detect committed credentials and secret material across history. | Inspect the exact fingerprint and rotate genuine secrets. |
| `Frontend nginx Response Contract` | `frontend-nginx-security.yml` | Path-filtered PR to `main`/`develop`/`feat/identity-group-*`; push to `main`/`develop`; manual; blocking workflow but not required on protected `main` | 3-20 min | Frontend/Security | Verify response headers and cache/SPA behavior on the built production nginx image. | Download `frontend-nginx-security`, inspect `nginx-config.txt` and `responses.json`, then run `verify_frontend_nginx.py` against the built image. |
| `OWASP ZAP DAST` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`, push to `main`/`develop`, nightly and weekly schedules, manual dispatch. A failure blocks the workflow. | 5-30 min | Security | Check fifteen HTTPS routes through nginx and the API. | Inspect the `zap-dast` summary and [run the local check](../../scripts/security/zap/README.md). |
| `Security Headers Verification` | `security.yml` | PR to `main`/`develop`/`feat/identity-group-*`; manual dispatch; exact condition `github.event_name == 'pull_request' \|\| github.event_name == 'workflow_dispatch'` | 2-8 min | Backend/Security | Verify required response-security headers. | Run the security-header tests and inspect middleware configuration. |
| `Docs Governance` | `maintenance-governance.yml` | Path-filtered PR to `main`/`develop`/`feat/identity-group-*`; `30 1 * * *`; manual | 2-10 min | Maintainer/Docs | Enforce docs topology, production-contract docs, deprecated imports, and ratchet docs. | Run `make -f scripts/Makefile docs-topology-consistency`. |
| `Frontend Maintenance Contracts` | `maintenance-governance.yml` | Path-filtered PR to `main`/`develop`/`feat/identity-group-*`; `30 1 * * *`; manual | 5-20 min | Frontend/Maintainer | Enforce debt, dead-code, inline-style, UI-consistency ratchet, and generated-artifact budgets. | Run the debt and cleanup validators. |
| `Backend Maintenance (Informational)` | `maintenance-governance.yml` | Path-filtered PR to `main`/`develop`/`feat/identity-group-*`; `30 1 * * *`; manual; advisory | 5-20 min | Backend/Maintainer | Report backend lint/type/suppression drift without acting as a merge gate. | Review Ruff, mypy, and suppression evidence. |
| `Python Dev Lock Refresh` | `python-dev-lock-refresh.yml` | Monthly `17 6 1 * *` or manual; `main` only; not required on protected `main`; 20-minute timeout; fails closed without the automation token; opens a refresh PR only when generated locks change and otherwise succeeds without a PR | 2-15 min | Backend/Dependency Maintenance | Regenerate the exact Python 3.13 development lock and propose changed resolver output for normal review. | Confirm `RISKHUB_AUTOMATION_PR_TOKEN` has Contents and Pull requests write access, then inspect the permission preflight, resolver output, and change detection. |
| `Native Alpine runtime lock candidate` | `python-runtime-lock.yml` | Path-filtered PR; push to `main`; manual; blocking candidate workflow, not required on protected `main`; 30-minute timeout | 5-30 min | Backend/Supply Chain | Generate and verify native Alpine runtime/DB-task lock candidates without activating production or publishing images. | Download `runtime-lock-candidate` evidence for the exact commit; inspect resolution, hashes, clean installs and candidate-image logs. Failed artifacts are diagnostic only; T4 remains open until reviewed activation. |
| `ARM host amd64 Docker compatibility` | `python-runtime-lock.yml` | Same path-filtered events after native lock verification; ARM Ubuntu host; blocking workflow, not required on protected `main`; 90-minute timeout | 8-90 min | Backend/Deployment | Verify backend-only amd64 platform routing, locked runtime/DB-task images and canonical Docker onboarding under ARM-host emulation. | Download `arm-host-amd64-evidence` and onboarding diagnostics; inspect target rejection, image inventories and demo readiness. This does not certify native ARM locks. |
| `Release Parity Contract` | `release-parity-pr.yml` | Manual dispatch only | 2-8 min | Release | Run low-cost release docs, pinning, hardening, and deprecated-import contracts. | Run the named contract validator. |
| `Fast Parity Audit (Non-Blocking)` | `release-parity-fast.yml` | Push to `main`; `15 2 * * *`; manual; after the negative-network job unless cancelled; downloads both `custom-docker-*` results and installs the `backend/.venv` lane regression interpreter; advisory | 20-60 min | Release | Exercise a reduced release-parity loop, including every ADR-019 identity lane on this commit's evidence, without blocking delivery. | Read the lane summary and decision in the job log or step summary, then download the parity artifact and inspect fingerprints/decision. |
| `Native Negative-Network Evidence (Non-Blocking)` | `release-parity-fast.yml` | Same events as the fast audit; disposable PostgreSQL/Redis services; advisory; 45-minute timeout | 10-45 min | Release/Identity | Build the backend runtime and DB-task images and record zero Microsoft identity/Graph egress for `custom-docker-{required,optional}` on this commit, one artifact per lane. | Download `identity-negative-network-<lane>` and read its status, reason and attempts; reproduce with `make -f scripts/Makefile identity-negative-network` against disposable services. |
| `Identity Lane ${{ matrix.lane }} (Non-Blocking)` | `release-parity-fast.yml` | Same events as the fast audit, after the negative-network job unless cancelled; one job per ADR-019 lane (`entra-docker`, `entra-linux`, `custom-docker-{required,optional}`, `custom-linux-{required,optional}`); only `custom-docker-*` lanes download their own negative-network result; advisory; 30-minute timeout | 5-30 min | Release/Identity | Record exactly one `PASS`/`FAIL`/`INFRA_BLOCKED`/`SKIPPED_BY_OWNER` status per identity deployment-method lane. | Read the lane summary in the job log or step summary (statuses, checks, negative-network fields), then the lane artifact's `fingerprints/identity-lanes.json`; a `custom-docker-*` lane without its result is `INFRA_BLOCKED`. Reproduce with `make -f scripts/Makefile release-parity-identity-lanes PARITY_LANES=<lane>`. |
| `Workflow Pin Validation` | `release.yml` | Tag push `v*`; manual input `version`; release file bound by Git blob SHA | 1-5 min | Release/Security | Revalidate immutable workflow and image references before publication. | Run the workflow-pin validator. |
| `Prepare Release Metadata` | `release.yml` | Tag push `v*`; manual input `version`; release file bound by Git blob SHA | 1-3 min | Release | Resolve and validate the release version. | Inspect the tag or manual version input. |
| `Release Parity Gate` | `release.yml` | Tag push `v*`; manual input `version`; release file bound by Git blob SHA | 45-120 min | Release | Run full release parity and require a GO decision. | Read the decision and P0/P1 finding ids that `Enforce GO decision` prints even after an audit failure, then inspect the parity artifact's `decision.json` and `findings.json`. |
| `Publish Docker Images` | `release.yml` | Tag push `v*`; manual input `version`; release file bound by Git blob SHA | 15-45 min | Release/Operations | Build and publish versioned runtime images to GHCR. | Inspect GHCR auth and the first failing build/push. |
| `Build Linux Bundle` | `release.yml` | Tag push `v*`; manual input `version`; release file bound by Git blob SHA | 10-30 min | Release/Operations | Build the versioned offline Linux installation bundle. | Run the bundle builder and inspect manifest/build output. |
| `Verify Linux Bundle` | `release.yml` | Tag push `v*`; manual input `version`; release file bound by Git blob SHA | 15-45 min | Release/Operations | Verify contents, offline installation, rendered services, nginx, and deploy dry run. | Reproduce the failing bundle assertion. |
| `Create GitHub Release` | `release.yml` | Tag push `v*`; exact condition `startsWith(github.ref, 'refs/tags/')`; release file bound by Git blob SHA | 2-10 min | Release | Publish changelog-backed release notes and attach the verified Linux bundle. | Verify tag, changelog section, bundle, and release action output. |
| `Identity source provenance` | `identity-foundations.yml` | Path-filtered PR to `main` or `feat/identity-group-*`; blocking execution, not a protected-main required-name snapshot | 1-5 min | Backend/Security | Bind reviewed source artifacts to the exact PR head and tree without publishing credentials. | Compare the source artifact commit/tree with the current PR head. |
| `Identity foundation PostgreSQL regression` | `identity-foundations.yml` | Path-filtered PR to `main` or `feat/identity-group-*`; blocking execution, not a protected-main required-name snapshot | 1-25 min | Backend/Security | Exercise identity authority, lifecycle and session regressions against PostgreSQL. | Inspect the first failing identity test and rerun with a disposable TEST_DATABASE_URL. |
| `Native identity PostgreSQL and Redis regression` | `identity-local.yml` | Path-filtered PR, including stacked identity branches; manual dispatch; blocking execution, not a protected-main required-name snapshot | 1-25 min | Backend/Security | Verify native credentials, MFA, recovery, real TLS mail, Redis limits and independent PostgreSQL races. | Inspect native-regression.log and identity-regression.log for the exact candidate; skips are not backend evidence. |
| `Native generated-type and frontend build compatibility` | `identity-local.yml` | Path-filtered PR, including stacked identity branches; manual dispatch; blocking execution, not a protected-main required-name snapshot | 1-15 min | Frontend | Check native API declaration compatibility with the existing frontend build. | Reproduce npm ci and npm run build against the tested head; this is not a new native UI journey. |
| `Native browser acceptance (LOCAL_MFA_POLICY=${{ matrix.mfa_policy }})` | `identity-local.yml` | Path-filtered PR or manual dispatch, one job per MFA policy; blocking execution, not a protected-main required-name snapshot | 5-30 min | Frontend/Security | Run the native login, MFA, policy-transition, session-revocation and browser-egress journeys against fresh fixtures under each LOCAL_MFA_POLICY. | Read the native-browser evidence JSON, then rerun native_acceptance.py for the failing policy; failing fixtures stay in RUNNER_TEMP and are never uploaded. |
Identity stack PRs use the same standard gates as PRs to `main`/`develop`; only
the base-branch admission filter is broader. Push, schedule, release publication,
severity thresholds and the protected-main required-name snapshot are unchanged.
The identity-specific budgets above are initial review envelopes bounded by their
configured job timeouts, not measured completion promises. Required branch
protection must be verified live by a maintainer before merge; this file is a
versioned snapshot, not authority to bypass missing reviews.

The full local `release-check` command is not equivalent to either hosted parity
job. It performs the comprehensive audit and has the disruptive local side
effects documented above.

## Change Policy

A change to this façade or CI map must:

1. remain a thin delegate to an existing canonical implementation;
2. preserve underlying environment variables, safety guards, and exit codes;
3. avoid a second implementation of test, install, or release logic;
4. update this document, `ci-gate-contract.json`, `CONTRIBUTING.md`, and
   `scripts/README.md` when their contract changes;
5. update the validator and focused tests;
6. reconcile exact workflow events, branch/tag filters, path filters, job names,
   exact job conditions, the release workflow Git blob SHA and content digest, and protected-branch
   settings;
7. describe command side effects and every CI job’s owner, purpose, runtime
   budget, execution lane, and first triage action.

## Validation

```bash
bash -n scripts/riskhub.sh
python3 scripts/tools/validate_contributor_command_contract.py
cd backend
venv/bin/pytest ../tests/backend/pytest/test_contributor_command_contract.py -q
```
