# RiskHub — AGENTS Playbook

## Repository Knowledge Map

Canonical Source: `docs/agent/README.md`, `docs/agent/AGENTS_DOC_COVERAGE.md`

This file is the canonical general agent policy and navigation layer. Domain-specific details live in `docs/` and `.planning/codebase/`.
Use [`docs/agent/README.md`](docs/agent/README.md) as the agent-doc index and [`docs/agent/AGENTS_DOC_COVERAGE.md`](docs/agent/AGENTS_DOC_COVERAGE.md) for section coverage tracking.
Use [`docs/DOCUMENTATION_TREE.md`](docs/DOCUMENTATION_TREE.md) for full cross-domain documentation navigation, [`docs/DOCUMENTATION_OWNERSHIP.md`](docs/DOCUMENTATION_OWNERSHIP.md) for documentation and work-tracking authority, and [`.planning/README.md`](.planning/README.md) for planning-tree navigation.

| AGENTS Section | Canonical Source(s) | Coverage | Owner | Last Verified |
|---|---|---|---|---|
| Repository Knowledge Map | `docs/agent/README.md`<br>`docs/agent/AGENTS_DOC_COVERAGE.md` | full | RiskHub Maintainer | 2026-08-24 |
| Mission | `AGENTS.md` | full | RiskHub Maintainer | 2026-08-24 |
| Project Map | `.planning/codebase/STRUCTURE.md`<br>`.planning/codebase/ARCHITECTURE.md` | full | RiskHub Maintainer | 2026-04-25 |
| Source-of-Truth Order | `AGENTS.md`<br>`docs/DOCUMENTATION_OWNERSHIP.md`<br>`.planning/codebase/CONVENTIONS.md` | full | RiskHub Maintainer | 2026-08-24 |
| Active Work Focus (Default Bias) | `AGENTS.md`<br>`docs/DOCUMENTATION_OWNERSHIP.md`<br>`.planning/STATE.md`<br>`.planning/ROADMAP.md` | full | RiskHub Maintainer | 2026-08-24 |
| Execution Protocol | `docs/agent/EXECUTION_PROTOCOL.md`<br>`AGENTS.md` | full | RiskHub Maintainer | 2026-08-24 |
| Risk Hotspots (Mandatory Extra Care) | `.planning/codebase/CONCERNS.md`<br>`docs/agent/TIMEZONE_POLICY.md`<br>`docs/agent/ENDPOINT_INVARIANTS.md` | full | RiskHub Maintainer | 2026-04-25 |
| Key Knowledge (Keep In Sync) | `docs/agent/TIMEZONE_POLICY.md`<br>`docs/agent/PYTEST_RUNTIME_NOTES.md`<br>`docs/agent/ENDPOINT_INVARIANTS.md` | full | RiskHub Maintainer | 2026-02-16 |
| Key Knowledge > Timezone policy (UTC-aware) | `docs/agent/TIMEZONE_POLICY.md` | full | RiskHub Maintainer | 2026-02-16 |
| Key Knowledge > Postgres test mode | `docs/agent/PYTEST_RUNTIME_NOTES.md`<br>`.planning/codebase/TESTING.md` | full | RiskHub Maintainer | 2026-02-16 |
| Key Knowledge > Pytest exit hang (SQLite / aiosqlite) | `docs/agent/PYTEST_RUNTIME_NOTES.md` | full | RiskHub Maintainer | 2026-02-16 |
| Key Knowledge > Endpoint package splits (maintainability) | `docs/agent/ENDPOINT_INVARIANTS.md` | full | RiskHub Maintainer | 2026-02-16 |
| Key Knowledge > SQLAlchemy FK cycles (SQLite tests) | `docs/agent/ENDPOINT_INVARIANTS.md` | full | RiskHub Maintainer | 2026-02-16 |
| Testing Matrix | `.planning/codebase/TESTING.md`<br>`docs/TESTING.md` | full | RiskHub Maintainer | 2026-04-25 |
| RBAC and Business Logic Guardrails | `docs/security/authorization-capability-contract.md`<br>`docs/security/authorization-capability-contract.json`<br>`docs/BUSINESS_LOGIC.md`<br>`.planning/codebase/CONCERNS.md` | full | RiskHub Maintainer | 2026-04-26 |
| Authorization Capability Contract | `AGENTS.md`<br>`docs/security/authorization-capability-contract.md`<br>`docs/security/authorization-capability-contract.json`<br>`docs/security/capability-catalog.json` | full | RiskHub Maintainer | 2026-08-24 |
| Architecture Locks | `AGENTS.md`<br>`docs/adr/README.md`<br>`docs/README.md` | full | RiskHub Maintainer | 2026-08-24 |
| client_factory | `AGENTS.md`<br>`tests/backend/pytest/conftest.py`<br>`tests/backend/pytest/_get_db_override_whitelist.toml` | full | RiskHub Maintainer | 2026-08-24 |
| Frontend Display Guardrails | `docs/agent/FRONTEND_DISPLAY_GUARDRAILS.md` | full | RiskHub Maintainer | 2026-02-16 |
| Security and Production Guardrails | `docs/deployment/security-checklist.md`<br>`docs/deployment/README.md`<br>`docs/security/identity-foundations.md` | full | RiskHub Maintainer | 2026-09-12 |
| Quick Commands | `scripts/install.sh`<br>`scripts/dev.sh`<br>`scripts/compose.sh`<br>`scripts/deploy.sh`<br>`scripts/Makefile`<br>`docs/development/README.md`<br>`docs/deployment/reference.md` | full | RiskHub Maintainer | 2026-04-05 |
| Demo/Dev Auth (local) | `scripts/install.sh`<br>`scripts/dev.sh`<br>`docs/development/README.md`<br>`.planning/codebase/INTEGRATIONS.md` | full | RiskHub Maintainer | 2026-04-05 |
| Repo Hygiene | `AGENTS.md`<br>`.planning/codebase/STRUCTURE.md` | full | RiskHub Maintainer | 2026-08-24 |
| Prompting and Tooling Best Practices (OpenAI-Aligned) | `AGENTS.md`<br>`docs/agent/EXECUTION_PROTOCOL.md` | full | RiskHub Maintainer | 2026-12-14 |
| Skills | `docs/agent/SKILLS_RESOLUTION.md` | full | RiskHub Maintainer | 2026-02-16 |

## Mission

Canonical Source: this section in `AGENTS.md`

- Deliver correct, test-verified changes to RiskHub with minimal unrelated churn.
- Prefer evidence from repo artifacts over assumptions.

## Project Map

Canonical Source: `.planning/codebase/STRUCTURE.md`, `.planning/codebase/ARCHITECTURE.md`

- `backend/`: FastAPI + SQLAlchemy + Alembic + pytest
- `frontend/`: React + TypeScript + Vite + Vitest + Playwright
- `docs/`: business logic, testing, user/admin documentation
- `tests/`: centralized backend/frontend test suites and result artifacts
- `scripts/`: operational/dev entrypoints and automation helpers
- `.planning/`: roadmap, state, and phase plans/summaries

Root non-dot contract:
- folders: `backend/`, `frontend/`, `docs/`, `scripts/`, `tests/`
- files: `AGENTS.md`, `README.md`, `docker-compose.yml`

## Source-of-Truth Order

Canonical Source: this section in `AGENTS.md`, `docs/DOCUMENTATION_OWNERSHIP.md`, `.planning/codebase/CONVENTIONS.md`

Use this precedence when instructions or status claims conflict:

1. Explicit user request for the current task.
2. The referenced GitHub Issue, pull request, or Project item for live scope, assignment, priority, blocking, review state, acceptance evidence, and open/closed status.
3. The active phase plan file (`.planning/phases/<phase>/<plan>-PLAN.md`) for implementation detail, after confirming that its live delivery item remains open and applicable.
4. Code, tests, migrations, and runtime configuration for implemented behavior at the current commit.
5. `.planning/STATE.md` and `.planning/ROADMAP.md` for versioned technical context and roadmap intent at the current commit—not live assignment or closure state.
6. `.planning/codebase/*.md` for architecture, conventions, testing, and concerns.
7. `docs/BUSINESS_LOGIC.md`, `docs/TESTING.md`, and accepted ADRs for durable behavior, verification, and architecture contracts.
8. Tool-specific instruction files only for deltas within the general policy above.

Rules:

- When GitHub delivery status conflicts with `.planning/STATE.md` or `.planning/ROADMAP.md`, use the live tracker for status and reconcile the planning snapshot in the relevant delivery change.
- When planning or descriptive docs conflict with current code behavior, code and tests establish current behavior; an accepted ADR or product contract may still identify a defect.
- Ignore `.planning/codebase.bak-*` unless explicitly asked.

## Active Work Focus (Default Bias)

Canonical Source: this section in `AGENTS.md`, `docs/DOCUMENTATION_OWNERSHIP.md`, `.planning/STATE.md`, `.planning/ROADMAP.md`

Unless the user supplies a direct task, select work only from an assigned or otherwise explicitly applicable open GitHub Issue, pull request, or Project item.
Use `.planning/STATE.md`, `.planning/ROADMAP.md`, and active phase plans to obtain versioned implementation context after that live-status check.

Do not start work solely because a planning snapshot says it is in progress.
Closed, declined, superseded, blocked, or unassigned live work is not an active default task.

## Execution Protocol

Canonical Source: [`docs/agent/EXECUTION_PROTOCOL.md`](docs/agent/EXECUTION_PROTOCOL.md)

Follow the canonical before/during/after procedure in the linked document. This
navigation section deliberately does not duplicate the nine detailed steps.

## Risk Hotspots (Mandatory Extra Care)

Canonical Source: `.planning/codebase/CONCERNS.md`, `docs/agent/TIMEZONE_POLICY.md`, `docs/agent/ENDPOINT_INVARIANTS.md`

- Approval execution side effects (`backend/app/services/approval_execution_service.py`)
- Timezone handling (naive vs aware datetime writes)
- RBAC scoping/filtering logic across backend + frontend gates
- Role/permission seed drift (`backend/app/db/seed.py`, `backend/scripts/seed_*.py`)
- Mock auth boundaries and demo login paths

For these areas, require stronger verification before closing.

## Key Knowledge (Keep In Sync)

Canonical Source: `docs/agent/TIMEZONE_POLICY.md`, `docs/agent/PYTEST_RUNTIME_NOTES.md`, `docs/agent/ENDPOINT_INVARIANTS.md`

### Timezone policy (UTC-aware)

Canonical Source: `docs/agent/TIMEZONE_POLICY.md`

- Persist all “instant” timestamps as **timezone-aware UTC** (`datetime` with `tzinfo=UTC`) and Postgres **`timestamptz`**.
- Use `backend/app/core/datetime_utils.py`:
  - `utc_now()` for new timestamps.
  - `coerce_utc()` when accepting values that might be naive (naive is treated as UTC).
- Regression guard: `tests/backend/pytest/test_no_datetime_utcnow.py` fails if `datetime.utcnow()` or `replace(tzinfo=None)` is reintroduced in `backend/app` or `backend/scripts`.
- Regression guard: `tests/backend/pytest/test_timezone_policy.py` fails if any `DateTime(timezone=False)` column exists.
- Legacy conversion migration: `backend/alembic/versions/e9c3a1b7d2f4_convert_naive_timestamps_to_timestamptz.py` converts old `timestamp without time zone` columns using `AT TIME ZONE 'UTC'` (assumes existing values represent UTC instants).

### Postgres test mode

Canonical Source: `docs/agent/PYTEST_RUNTIME_NOTES.md`, `.planning/codebase/TESTING.md`

- Default tests run on in-memory SQLite; set `TEST_DATABASE_URL` to run the suite on Postgres.
- `tests/backend/pytest/conftest.py` applies `alembic upgrade head` once per session and truncates all tables between tests when using Postgres.
- When a live Docker stack is already using the `riskhub` database, point Postgres-mode pytest at a sibling `riskhub_test` database instead of the live app DB.
- Example: `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test pytest -v`

### Pytest exit hang (SQLite / aiosqlite)

Canonical Source: `docs/agent/PYTEST_RUNTIME_NOTES.md`

- Symptom: `pytest` completes but does not exit; a non-daemon `aiosqlite` `_connection_worker_thread` remains alive.
- Canonical fix: in `tests/backend/pytest/conftest.py`, ensure the session `event_loop` is the current loop and dispose the app’s `app.state.db_engine` at session end via an autouse fixture.
- Debugging: set `PYTEST_THREAD_DEBUG=1` to dump remaining non-daemon threads at `pytest_sessionfinish`.

### Endpoint package splits (maintainability)

Canonical Source: `docs/agent/ENDPOINT_INVARIANTS.md`

- These endpoints are **packages** (not single files): `controls/`, `risks/`, `kris/`, `dashboard/`, `issues/`, `reports/`, `riskhub/`, `approvals/`, `departments/`, `users/`, `vendors/`, `vendor_incidents/`, `vendor_dependencies/`, `vendor_slas/`, `admin/`, `risk_questionnaires/`.
- Invariant: `app.api.v1.endpoints.<name>.router` must remain the exported router object (see `backend/app/api/v1/endpoints/<name>/__init__.py`).
- Endpoint router prefixes are registered in `backend/app/api/v1/_router_registry.toml` and guarded by `tests/backend/pytest/architecture/test_router_prefix_registry_red.py`.
- FastAPI gotcha: if any subrouter defines routes at path `""` (e.g. `@router.get("")`), that router must be the exported base router (don’t include it under an extra wrapper `APIRouter()`).
- Required re-exports (keep stable import paths):
  - `app.api.v1.endpoints.risks.generate_risk_id_code` (tests depend on it)
  - `app.api.v1.endpoints.riskhub.get_cro_user` (used by `backend/app/api/v1/endpoints/riskhub_questionnaires.py`)
  - `app.api.v1.endpoints.users.get_password_hash` (tests depend on it)
- Graph directory code lives under `backend/app/services/_graph_directory/`; keep the package boundary aligned with `tests/backend/pytest/architecture/test_w13_graph_directory_package_red.py`.

### SQLAlchemy FK cycles (SQLite tests)

Canonical Source: `docs/agent/ENDPOINT_INVARIANTS.md`

- SQLite `Base.metadata.drop_all()` can warn if a FK cycle exists; `Department.manager_id -> users.id` is marked with `use_alter=True` to break the `departments`/`users` cycle.

## Testing Matrix

Canonical Source: `.planning/codebase/TESTING.md`, `docs/TESTING.md`

Run based on change type:

- Backend API/domain logic, locally: the targeted pytest files for the touched surface (`cd backend && pytest -q --no-cov ../tests/backend/pytest/<file>`; surface packs are in `docs/TESTING.md`), the architecture locks (`make -f scripts/Makefile test-architecture-locks`) and the fast gate (`AUTHZ_CONTRACT_BASE_REF=origin/main make -f scripts/Makefile lint-backend lint-types quality-repo-contracts`).
- Backend full SQLite suite (`make -f scripts/Makefile test`, ~60-95 min): runs on hosted CI as `Backend Tests` (`backend-postgres.yml`). For a pushed branch, dispatch it with `gh api -X POST repos/W1z4rd1c4/RiskHub/actions/workflows/backend-postgres.yml/dispatches -f ref=<branch> -f 'inputs[base_ref]=main'` (see `docs/development/README.md`, "Hosted CI runs").
- Approval/timezone/Postgres-specific behavior: `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test pytest -m postgres -v`
- Frontend unit/integration: `cd frontend && npm run test:run`
- Frontend type safety: `cd frontend && npm run typecheck` (`tsc -b --noEmit` over the project references; a bare `tsc --noEmit` reads the solution-style `tsconfig.json`, whose `files` list is empty, and checks nothing)
- End-to-end flows: `make -f scripts/Makefile test-e2e`

Testing expectations:

- Do not rely on SQLite-only passes for Postgres-sensitive behavior.
- For RBAC/workflow changes, verify both API behavior and UI gating.

## RBAC and Business Logic Guardrails

Canonical Source: `docs/security/authorization-capability-contract.md`, `docs/security/authorization-capability-contract.json`, `docs/BUSINESS_LOGIC.md`, `.planning/codebase/CONCERNS.md`

- Keep backend enforcement as the authority; frontend gating must mirror, not replace, backend checks.
- Frontend action visibility must prefer backend `capabilities` metadata when available.
- Local frontend permission checks are compatibility fallbacks only, not authoritative policy.
- For permission changes, reconcile:
  - endpoint guards/dependencies
  - service-level authorization checks
  - response `capabilities` shape and semantics
  - frontend `useAuthz` route/read projections, `usePermissions` compatibility hooks, and backend capability metadata
  - reports, exports, dashboards, departments, and vendor-linked visibility
  - `docs/security/authorization-capability-contract.md`
  - `docs/security/authorization-capability-contract.json`
  - `docs/BUSINESS_LOGIC.md`
- Do not introduce new frontend-only action gates for protected mutations when backend capability metadata can be exposed instead.
- Authorization-sensitive changes must pass `python3 scripts/security/validate_authz_capability_contract.py`.

## Authorization Capability Contract

Canonical Source: `docs/security/authorization-capability-contract.md`, `docs/security/authorization-capability-contract.json`, `docs/security/capability-catalog.json`

- `Capabilities.can(action, resource)` is the global resource/action capability Interface for route-level checks.
- Per-row capability data remains on `{Risk,Control,Vendor,Issue,KRI}Read.capabilities`.
- The accepted frontend authz invariant test home is `tests/frontend/unit/src/authz/useAuthz.invariant.test.ts`.
- The accepted B1 strict department filter behavior coverage is `tests/backend/pytest/test_risks.py`.

## Architecture Locks

Canonical Source: `docs/adr/README.md`, `docs/README.md`

- Backend architecture invariant tests live in `tests/backend/pytest/architecture/` and are marked with `pytest.mark.contract`.
- Run `make -f scripts/Makefile test-architecture-locks` after changing capability exports, transaction ownership, audit adapters, archive semantics, or schema/datetime conventions.
- Keep these registry files in sync with code changes:
  - `tests/backend/pytest/architecture/_capabilities_all_allowlist.toml`
  - `tests/backend/pytest/architecture/_endpoint_commit_allowlist.toml`
  - `tests/backend/pytest/architecture/_archive_allowlist.toml`
  - `tests/backend/pytest/architecture/_naming_allowlist.toml`
  - `tests/backend/pytest/architecture/_bounded_context_write_side.toml`
  - `tests/backend/pytest/architecture/_bounded_context_read_shape.toml`
  - `tests/backend/pytest/architecture/_bounded_context_workflow_pairs.toml`
  - `tests/backend/pytest/architecture/_bounded_context_adapters.toml`
  - `tests/backend/pytest/architecture/_bounded_context_cross_cutting.toml`
  - `tests/backend/pytest/architecture/_private_api_required_packages.toml`
  - `tests/backend/pytest/architecture/_private_api_pending_declarations.toml`
  - `tests/backend/pytest/architecture/_private_api_undeclared_packages.toml`
  - `tests/backend/pytest/architecture/_private_api_pinned_holdings.toml`
  - `tests/backend/pytest/architecture/_private_api_exceptions.toml`
  - `tests/backend/pytest/_get_db_override_whitelist.toml`
  - `backend/app/core/audit/_audit_matrix.toml`
  - `backend/app/api/v1/_router_registry.toml`
  - `backend/app/api/v1/endpoints/_reserved_modules.toml`
- Outbox worker transaction ownership is consolidated in `backend/app/services/outbox/dispatcher.py`; `backend/app/services/outbox/store.py` flushes only.
- Transaction-boundary changes follow ADR-002; auth/session scheme changes follow ADR-011; archive-state changes follow ADR-005; forward-only Postgres migration rehearsals follow ADR-010.
- ADR-011/#76 sunset the eight auth-flow endpoint commits from `auth/{sso,refresh,logout,password,demo}.py` and `auth/_sso_helpers.py`; auth endpoints call `backend/app/services/_auth_session_workflow/` commit boundaries instead of `db.commit()`.

## client_factory

Canonical Source: `tests/backend/pytest/conftest.py`, `tests/backend/pytest/_get_db_override_whitelist.toml`

- API tests should use `client_factory` from `tests/backend/pytest/conftest.py` instead of local `dependency_overrides[get_db]` blocks unless the whitelist documents the exception.
- New override exceptions must be added to `tests/backend/pytest/_get_db_override_whitelist.toml` with a rationale.

## Frontend Display Guardrails

Canonical Source: `docs/agent/FRONTEND_DISPLAY_GUARDRAILS.md`

- Do not render raw database numeric IDs in user-facing UI surfaces.
- Prefer business identifiers: names, titles, codes, or human-readable labels.
- If a related entity cannot be resolved, show `Unknown <entity>` text (for example, `Unknown user`) and never expose numeric IDs as fallback.
- Technical IDs are acceptable in logs, telemetry, and developer tooling only, not in end-user screens.

## Security and Production Guardrails

Canonical Source: `docs/deployment/security-checklist.md`, `docs/deployment/README.md`, `docs/security/identity-foundations.md`

- Never commit real secrets or environment values.
- Generate transient signing keys and private keys for tests. Keep all source and test files in scope for Gitleaks. Fix a flagged value at its source whenever possible. Rotate any exposed credential.
- For an unavoidable historical false positive, document the reason and review date, then use an approved fingerprint for the exact commit, file, rule and line. Never exclude entire paths, directories or placeholder patterns.
- Keep ICT workbooks, builder files and ownership maps outside Git and build contexts. Only the assigned owners are synthetic. Use generated fixtures, fictional names and reserved example domains in code, tests and documentation.
- Keep the API, scheduler and database task images non-root from startup. Prepare log volume permissions outside the containers.
- Production defaults must keep:
  - `DEBUG=false`
  - `MOCK_AUTH_ENABLED=false`
  - strong `SECRET_KEY`
  - webhook signature verification enabled when webhook endpoints are used
- Do not expose or depend on demo auth paths in production behavior.
- Follow [identity foundations](docs/security/identity-foundations.md), [native credentials](docs/security/identity-local-credentials.md) and ADR-018 for installation binding, account eligibility, lock order and session invalidation. Startup validates; maintenance tooling establishes/adopts identity.
- Native MFA policy defaults to `required`; explicit `optional` permits password-only accounts including admins, while confirmed factors stay enforced. Admin-created native accounts use invitations and recipients choose/manage passwords.
- Native initial Admin/CRO bootstrap follows [the bootstrap contract](docs/security/identity-bootstrap.md): bind exact principals, use protected handoffs, and never reset completed accounts. Native production admission requires the complete secure profile of [ADR-019](docs/adr/ADR-019-separate-identity-deployment-methods.md); never add an override.
- Native recovery follows [the recovery runbook](docs/security/identity-recovery.md): keep recovery-pending authority denied, preserve suspension, and require dual signed offline approval for privileged targets. Key retirement must account for retained backups.
- Native `DIRECTORY_PROVIDER=none` must construct no Graph/emulator client or external-directory job; retain local user lookup and business/outbox jobs. See `docs/security/identity-directory-isolation.md` for profile/capability/diagnostic boundaries.
- Installer `--user-management entra|custom` maps only to the canonical tuple; native `--mfa-policy required|optional` defaults to required. Preserve recorded identity on upgrade. Candidate preflight precedes service replacement; doctor never recreates identity keys/credentials or changes account eligibility.
- Entra and native are separate deployment methods (ADR-019): never mix their config keys or secret files, never fall back from one to the other, and keep `enforce_identity_release_admission` refusing any incomplete native profile. Run PostgreSQL identity/session regressions, the native negative-network lane and both-policy browser acceptance, and keep generated local-auth schemas/types in sync.

## Quick Commands

Canonical Source: `scripts/install.sh`, `scripts/dev.sh`, `scripts/compose.sh`, `scripts/deploy.sh`, `scripts/Makefile`, `docs/development/README.md`, `docs/deployment/reference.md`

- Public first-run Docker onboarding: `./scripts/install.sh demo`
- Public deterministic Docker reset: `./scripts/install.sh demo --reset test`
- Public local contributor startup: `./scripts/install.sh dev`
- Public production install: `./scripts/install.sh production --target docker|linux`
- Public install verification: `./scripts/install.sh verify --mode demo|dev|production`
- Public lifecycle status: `./scripts/install.sh status --mode demo|dev|production [--target docker|linux] [--json]`
- Public lifecycle logs: `./scripts/install.sh logs --mode demo|dev|production [--target docker|linux] [--tail N] [--follow]`
- Public lifecycle doctor: `./scripts/install.sh doctor --mode demo|dev|production [--target docker|linux] [--repair] [--deep] [--json]`
- Public production upgrade: `./scripts/install.sh upgrade --target docker|linux ...`
- Advanced/manual local startup (new sessions): `./scripts/dev.sh --daemon`
- Advanced/manual local startup (foreground): `./scripts/dev.sh`
- Advanced/manual Docker onboarding stack: `./scripts/compose.sh up`
- Docker infra only: `./scripts/compose.sh up --profile db-only`
- Advanced/manual deterministic Docker reset: `./scripts/compose.sh reset --dataset test`
- Advanced/manual production admin interface: `./scripts/deploy.sh <init|secrets-init|secrets-edit|secrets-check|preflight|deploy|upgrade|status|logs|smoke|rollback> --target docker|linux`
- Stop Docker dev stack: `./scripts/compose.sh down`
- Stop canonical daemon sessions: `screen -S riskhub-backend -X quit && screen -S riskhub-frontend -X quit`
- Dev backend only: `make -f scripts/Makefile dev`
- Dev backend + frontend: `make -f scripts/Makefile dev-full`
- Docker stack: `make -f scripts/Makefile docker`
- Migrations: `make -f scripts/Makefile migrate`
- Backend tests: `make -f scripts/Makefile test`
- E2E tests: `make -f scripts/Makefile test-e2e`
- Release parity audit: `make -f scripts/Makefile release-parity-audit`
- Release parity fast loop: `python3 scripts/security/run_release_parity_audit.py --run-id <utc-ts> --skip-prod-readiness`
- Release parity full gate: `python3 scripts/security/run_release_parity_audit.py --run-id <utc-ts>`

For launch/runbook behavior, treat `scripts/install.sh` as the public entrypoint and `scripts/dev.sh`, `scripts/compose.sh`, and `scripts/deploy.sh` as the underlying advanced/manual interfaces.

## Demo/Dev Auth (local)

Canonical Source: `scripts/install.sh`, `scripts/dev.sh`, `docs/development/README.md`, `.planning/codebase/INTEGRATIONS.md`

Local dev is expected to run in **demo-friendly auth mode** (keeps Playwright E2E stable).

- `./scripts/install.sh dev` is the supported first-run local contributor surface and routes to `./scripts/dev.sh`.
- `./scripts/dev.sh` (local backend) defaults to:
  - `AUTH_MODE=hybrid_dev`
  - `DEBUG=true`
  - `MOCK_AUTH_ENABLED=true`
- `./scripts/install.sh demo` is the supported first-run Docker onboarding surface and routes to `./scripts/compose.sh up`.
- `./scripts/compose.sh up` keeps the same dev/demo auth posture for the Docker onboarding path and serves the login picker at `http://localhost/login`.
- Local startup/runtime parity with CI and Docker requires Node 24.15 or a later 24.x (`engines.node` `^24.15.0`; `.nvmrc` and `.node-version` select major `24`).
- Local `./scripts/dev.sh` serves the demo login picker on the Vite frontend at `http://localhost:5173/login`.
- Docker `./scripts/compose.sh up` serves the same picker through nginx at `http://localhost/login`.
- Docker-origin Playwright runs still require `FRONTEND_URL=http://localhost`, and the shared login helper is origin-aware for both the local Vite frontend and the Docker nginx surface.
- Override example (no demo auth): `AUTH_MODE=password MOCK_AUTH_ENABLED=false ./scripts/dev.sh`

## Repo Hygiene

Canonical Source: this section in `AGENTS.md`, `.planning/codebase/STRUCTURE.md`

- Avoid editing generated/vendor folders:
  - `frontend/node_modules/`
  - `frontend/dist/`
  - `backend/venv/`
  - `tests/results/backend/coverage_html/`
  - `tests/results/`
- Prefer small, reviewable diffs over broad rewrites.
- Do not modify unrelated files just to satisfy formatting preferences.

## Prompting and Tooling Best Practices (OpenAI-Aligned)

Canonical Source: this section in `AGENTS.md`

This section owns one rule: frame and verify work with the repository's own procedure, not generic prompting advice.

- Task framing and verification steps: [`docs/agent/EXECUTION_PROTOCOL.md`](docs/agent/EXECUTION_PROTOCOL.md).
- Verification commands by change type: the [Testing Matrix](#testing-matrix).
- Tool-specific prompting and orchestration deltas live in [`docs/agent/CODEX_WORKING_RULES.md`](docs/agent/CODEX_WORKING_RULES.md) and [`CLAUDE.md`](CLAUDE.md); they link to `AGENTS.md` instead of restating its rules.

## Skills

Canonical Source: [`docs/agent/SKILLS_RESOLUTION.md`](docs/agent/SKILLS_RESOLUTION.md)
