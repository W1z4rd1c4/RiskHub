# RiskHub Development Startup

> **Version**: 1.5
> **Last Updated**: 2026-12-17
> **Audience**: Engineering, QA

Back to tree: [`docs/DOCUMENTATION_TREE.md`](../DOCUMENTATION_TREE.md)

This document defines the supported local startup surface for RiskHub development.

For the stable day-to-day contributor commands, CI gate ownership, and advanced
target boundary, see
[`docs/development/CONTRIBUTOR_COMMANDS.md`](./CONTRIBUTOR_COMMANDS.md).

For the bounded private-service caller contract and its executable evidence, see
[Private API boundary pilot](./private-api-boundary-pilot.md).

The [RiskHub plugin design](./riskhub-plugin-design.md) records the agreed
architecture and workflow comparisons for ChatGPT and Codex. The implementation
specification is tracked in [issue #355](https://github.com/W1z4rd1c4/RiskHub/issues/355).

## Canonical Paths

### Docker onboarding path

Recommended for most people.

Use Docker when you want the lowest-friction first run, demo stack, or deterministic reset workflow.

```bash
./scripts/install.sh demo
./scripts/install.sh demo --reset test
```

Behavior:

- `up` boots DB + Redis, runs `alembic upgrade head`, seeds base demo data, then starts backend/frontend containers
- Full Docker stack serves the app at `http://localhost/`
- Demo frontend and API access are bound to loopback by default; passwordless demo identities must not be exposed to untrusted networks
- `reset --dataset test` wipes Docker volumes, reruns migrations + base seed, then adds deterministic E2E fixtures

Open `http://localhost/login` after startup.

The backend, scheduler and bootstrap images use the verified `linux/amd64`
dependency locks. Docker Compose selects that platform for their build and run
steps. On Apple Silicon, enable Docker Desktop's amd64 emulation; these backend
containers run under emulation while PostgreSQL, Redis and the frontend retain
the host's native platform. Direct backend image builds must pass
`--platform linux/amd64`; native ARM backend locks require separate verification.
The demo API permits 180 seconds of health startup grace for its four workers
under emulation. It retains the production image's Python HTTP probe, retry and
timeout settings; the frontend still waits for a successful backend healthcheck.

Deterministic live-verification preference:

- Prefer `./scripts/install.sh demo --reset test` when you need seeded browser verification against the Docker-served app at `http://localhost/`.
- Advanced/manual Docker entrypoints remain available under `./scripts/compose.sh`.
- The Docker bootstrap service now uses the backend `dbtasks` target, so `reset --dataset test` runs migrations and seed commands with the required Postgres client dependencies.
- Docker Compose now inherits the backend image's Python healthcheck instead of overriding it with `curl`.

LAN mode is an explicit opt-in to passwordless access, including administrative
identities. Use synthetic data on a trusted, isolated network only. Pass an IPv4
address assigned to the Docker host for the advertised/CORS origin. This option
publishes the frontend on **all IPv4 host interfaces** (`0.0.0.0:80`):

```bash
./scripts/compose.sh up --lan 192.168.1.20
```

The script prints a warning and serves the demo login at
`http://192.168.1.20/login`; PostgreSQL, Redis, and the direct backend port stay on
loopback. `http://localhost/login` remains reachable so the supported
verify/status/doctor commands keep working. CORS is not a network access control.
Running `up` again without `--lan`
restores loopback-only publication, even if a shell or `.env` contains an old bind
override. Reset also uses the loopback default.

For advanced direct Compose use, `RISKHUB_DEMO_BIND_HOST` controls only the
frontend host bind and defaults to `127.0.0.1`; setting it to a non-loopback address
is the same explicit security opt-in. Set `LAN_HOST` to the matching origin host
when overriding it. Use `0.0.0.0` to preserve localhost-based lifecycle probes;
binding only a specific LAN interface requires adapting those probes manually.
Inspect without starting containers using
`docker compose --profile full config`. This demo topology is never a production
deployment option; use `./scripts/install.sh production` for production.

### Local contributor path

Use local runtimes when you are actively iterating on backend or frontend code.

```bash
./scripts/install.sh dev
./scripts/install.sh dev --backend
```

Behavior:

- Starts Docker-backed DB + Redis via `./scripts/compose.sh up --profile db-only`
- Runs backend dependency setup and schema-head preflight locally
- On a brand-new local database, auto-runs migrations and base seed before re-checking schema head
- Starts backend on `http://localhost:8000`
- Starts Vite frontend on `http://localhost:5173` in full mode
- Defaults to demo-friendly auth (`AUTH_MODE=hybrid_dev`, `MOCK_AUTH_ENABLED=true`, `DEBUG=true`)

Important:

- On an already-initialized local database, schema drift still fails fast with an actionable migration command.
- Advanced/manual contributor entrypoints remain available under `./scripts/dev.sh`.
- Manual recovery path:

```bash
cd backend
./venv/bin/alembic upgrade head
./venv/bin/python -m app.db.seed
```

## Lifecycle / Recovery

Use the public lifecycle wrapper before dropping to the lower-level script layer. `./scripts/install.sh` remains the supported surface even though it is now backed by the internal Python control plane (`scripts/install_cli.py` + `scripts/install_lib/`).

```bash
./scripts/install.sh status --mode demo
./scripts/install.sh status --mode dev
./scripts/install.sh logs --mode demo --tail 200 --follow
./scripts/install.sh logs --mode dev --tail 200 --follow
./scripts/install.sh doctor --mode demo
./scripts/install.sh doctor --mode dev --repair
```

Behavior:

- `status --mode demo` reports Docker container state plus `http://localhost/login` and `/api/v1/auth/config` readiness.
- `status --mode dev` reports DB/Redis availability, backend/frontend listener readiness, auth-config health, and local Node major compatibility.
- `logs --mode demo` routes to `./scripts/compose.sh logs`; `logs --mode dev` tails `.dev-backend.log` and `.dev-frontend.log`.
- `doctor --mode demo --repair` only starts the Docker stack if it is missing; it does not reset volumes or reseed data.
- `doctor --mode dev --repair` only restores db-only infra, dependency state, and daemonized backend/frontend processes; it does not reset local data.

## Demo / Dev Auth

- Local `./scripts/dev.sh` uses the Vite frontend at `http://localhost:5173/login`
- Docker `./scripts/compose.sh up` uses the nginx frontend at `http://localhost/login`
- Both paths keep demo login enabled for development-only auth flows
- The deterministic picker presents ten demo personas as equal cards in a
  five-column by two-row desktop grid. The dedicated CISO card demonstrates
  Threat stewardship and least privilege; it is not a platform administrator
  or approval resolver. Use the same persona identities after
  `./scripts/install.sh demo --reset test` so manuals, Playwright, and
  screenshots describe one repeatable dataset.
- To disable demo auth for local backend runs:

```bash
AUTH_MODE=password MOCK_AUTH_ENABLED=false ./scripts/dev.sh
```

## Identity foundation development

Production installation identity is established explicitly and startup validation is
read-only; see [identity foundations](../security/identity-foundations.md). Keep the
usual hybrid demo defaults for browser verification. The native profile pairs
`AUTH_MODE=password` with `DIRECTORY_PROVIDER=none` and defines
`LOCAL_MFA_POLICY=required|optional` (required by default). Entra and native are
separate deployment methods ([ADR-019](../adr/ADR-019-separate-identity-deployment-methods.md));
native production requires the complete secure profile and is installed through the
[native operator guide](../deployment/identity-native.md). Do not treat disabling the
demo picker as a supported native production install.

## E2E and Testing Notes

- Playwright E2E still defaults to the local Vite frontend at `http://localhost:5173`
- `npm run e2e` may start Vite automatically through `frontend/playwright.config.ts`
- Docker full-stack at `http://localhost/` is the preferred deterministic live-verification surface, but Playwright must be pointed at it with `FRONTEND_URL=http://localhost`
- Recommended deterministic E2E reset:

```bash
./scripts/install.sh demo --reset test
```

- Docker-targeted browser commands:

```bash
cd frontend
FRONTEND_URL=http://localhost npm run e2e:business-logic
FRONTEND_URL=http://localhost POLISH_AUDIT_DEEP=1 npx playwright test -c playwright.config.ts ../tests/frontend/e2e/polish-audit.spec.ts --project=chromium
```

- Docker-targeted Playwright runs rely on `FRONTEND_URL=http://localhost`; the shared E2E login helper is now origin-aware and works against both `http://localhost:5173` and the Docker nginx surface.
- The underlying advanced/manual reset command remains `./scripts/compose.sh reset --dataset test`.
- `polish-audit.spec.ts` covers `riskhub`, `light`, and `dark`.
- When the Docker app stack is live on the `riskhub` database, run Postgres marker tests against a separate `riskhub_test` database instead of the live app DB.

## Boundaries

- `./scripts/riskhub.sh` is the stable day-to-day contributor façade; it delegates to the supported implementation entrypoints.
- `./scripts/install.sh` is the public first-run and lifecycle entrypoint for demo and local contributor installs
- internal implementation note: `./scripts/install.sh` is a stable shell wrapper over `./scripts/install_cli.py`; do not bypass it in runbooks
- `./scripts/compose.sh` and `./scripts/dev.sh` remain supported advanced/manual entrypoints
- Production deployment remains separate and should use `./scripts/install.sh production --target docker|linux`

## Repository Presentation Maintenance

Maintainers should keep the public GitHub repository settings aligned with the root README:

- Repository name: `RiskHub`
- Description: `Open-source risk operations for governed risks, controls, KRIs, vendors, approvals, and evidence.`
- Topics: `risk-management`, `grc`, `compliance`, `fastapi`, `react`, `postgresql`, `open-source`
- Homepage: leave empty until a hosted demo or public docs site exists
- Discussions: enabled for Q&A and self-hosting help
- Wiki: disabled while documentation remains in `docs/`
- Social preview: upload `docs/assets/readme/social-preview.png` in GitHub repository settings after README screenshot recapture

## Native component verification

The native backend uses a bound disposable database, real shared Redis, protected
local-auth keys and configured TLS SMTP. See
[native credentials](../security/identity-local-credentials.md) for inputs, policy
transitions, invitation/password journeys and the release boundary. Test both
`LOCAL_MFA_POLICY=required` and `optional`; a confirmed factor must remain enforced.
The focused fixture supplies test-only keys/binding. Never use demo seeds as a
production local-account bootstrap.

## Hosted CI runs

`Lint` (`lint.yml`), `Backend Tests` (`backend-postgres.yml`) and `Security Scanning`
(`security.yml`) run on pull requests to `main`, `develop` and `feat/identity-group-*`,
on pushes to `main` and `develop`, and on manual dispatch (`workflow_dispatch`).
`Security Scanning` also runs nightly (02:00 UTC) and weekly (Sunday 00:00 UTC).
[`ci-gate-contract.json`](./ci-gate-contract.json) records these events exactly, and
[`CONTRIBUTOR_COMMANDS.md`](./CONTRIBUTOR_COMMANDS.md) maps each job.

To run them on a pushed branch before (or without) a pull request, use "Run workflow"
on the workflow's Actions page, or the REST API:

```bash
for workflow in lint.yml backend-postgres.yml security.yml; do
  gh api -X POST "repos/W1z4rd1c4/RiskHub/actions/workflows/$workflow/dispatches" \
    -f ref=<branch> -f 'inputs[base_ref]=main'
done
```

The optional `base_ref` input (default `main`) names the base branch for diff-scoped
checks. Only the repository-contract step of `Frontend + Repo Contracts` diffs: on a
dispatch it first rejects any `base_ref` that is not a plain branch name (`[A-Za-z0-9._/-]`,
no `..`) of one of the workflow's pull-request base branches (`main`, `develop`,
`feat/identity-group-*`), then fetches it, fails when `origin/<base_ref>` already contains
`HEAD` (the same commit, or a branch that merged it, would leave an empty diff and pass the
diff-scoped checks vacuously), and runs the authorization-capability contract against
`origin/<base_ref>`. `scripts/Makefile` hands `AUTHZ_CONTRACT_BASE_REF` (and the
`docker-lan` `IP`) to its recipes through the environment as `"$$NAME"`, so the shell never
parses a caller-supplied value as code. `Backend Tests` and `Security Scanning` accept the
same input so all three share one dispatch interface; none of their jobs diffs.

In every workflow (`.github/workflows/*.yml|*.yaml`) and local action
(`.github/actions/**/action.yml|yaml`) no `run:` or `with: script:` value contains a `${{ }}` expression
that references `inputs`, `github.event`, `github.base_ref`, `github.head_ref` or the whole
`github` context, in any letter case, in dot or bracket form, inside a function call, or
through `env.NAME` where any `env:` level sets `NAME` from such a value (relays included).
That data reaches a shell only as an environment variable read as `"$NAME"`.
`test_every_workflow_and_local_action_passes_untrusted_data_only_through_env` enforces it,
in the required `Frontend + Repo Contracts` check (see `quality-repo-contracts` below),
over the pin validator's own default file discovery, reading each file with the same PyYAML
node composer the pin validator uses; `E2E Tests` scopes its run from `github.event.before`
and `github.base_ref` that way, resolving the base with
`git rev-parse --verify --end-of-options "$base_ref^{commit}"` and running the full suite
when it does not resolve.

Under dispatch every job of the three workflows runs except two: `PR Merge Result Build`
stays pull-request only because it builds GitHub's synthetic merge commit, and
`Redis Resilience Integration (non-blocking)` stays schedule only. No step of a running job
has an event-dependent `if:`: `test_hosted_workflow_jobs_run_on_dispatch_unless_reviewed_event_gated`
fails on any job `if:` outside the reviewed list and on any step `if:` that references
`github` or `inputs`. `Security Headers
Verification` runs on pull requests and dispatches. Gitleaks scans the full history on a
dispatch, as on the schedule. A dispatched run is evidence for that commit, and it posts
the same check names on the same SHA as a pull-request run. Required status checks match by
check name and app, not by event, so a dispatch run can satisfy (or replace) a required
check for that commit. Dispatch with the branch's real merge base (the pull request's
target, normally `main`); the repository-contract step enforces that the base is a
pull-request base branch that does not already contain `HEAD`.

Dated evidence is additive. `scripts/quality/validate_additive_evidence_docs.py` runs in
`make -f scripts/Makefile quality-repo-contracts` (so in the required `Frontend + Repo
Contracts` check) with the same `AUTHZ_CONTRACT_BASE_REF` as the authorization contract. It
compares every file that exists under `docs/audits/`, `docs/dora-ict-register/` or
`docs/security/reports/` at the merge base of that base and `HEAD` with the working tree, so
only the branch's own changes count: lines the base branch gains after the fork never fail a
branch that did not touch them. The check exits 2 instead of guessing when that merge base
is unusable: a criss-cross history (the base and the branch merged each other) has several
merge bases, and one on the branch side could miss lines the base branch added, so rebase
onto the base branch; a base that already contains `HEAD` (such as the previous tip of a push
that rewound the branch) has `HEAD` itself as merge base and would compare nothing. A base of
exactly `HEAD`, the fallback for a branch's first push, still checks uncommitted edits against
the last commit. Each old line must still be present, in order, so inserting
or appending lines (a dated note) passes, while editing, deleting, moving or renaming a
protected file fails. Lines end at `\n` and are compared byte for byte. A binary file (one
with a NUL byte or invalid UTF-8) and a symlink must stay byte-identical, so even added
lines fail. A reviewed correction is declared in a
commit message line that starts exactly with `Evidence-Correction: <path> <reason>`
(normally beside the other trailers): `<path>` is one protected file's repository-relative
path and `<reason>` is required. Only commits in `<base>..HEAD` count, a declaration waives
exactly that file for the range, uncommitted edits are never waived, and a malformed
declaration or one naming a path outside the three roots fails the check. A line whose key
only resembles `Evidence-Correction:` (another letter case, indentation, a plural, `_` for
`-`, a space before the colon) is malformed too, not ignored. Add the dated
correction note to the file as well (DOCUMENTATION_OWNERSHIP.md, Conflict Resolution 4).
The check sees lines, not rendering: an insert-only change can still hide a protected line
from readers, for example by wrapping it in an HTML comment (`<!--` and `-->` on added
lines), a code fence or a collapsed `<details>` block. Reviewers own that judgement for
every added line in a protected file.
`tests/backend/pytest/test_additive_evidence_docs_validator.py` holds the seeded-violation
cases and runs in the same target.

Hosted versus local gates: run the full suites hosted. The backend SQLite regression
takes 55-95 minutes on a hosted runner; the Postgres regression, the frontend Vitest
coverage gate, the container scans and the Gitleaks history scan also belong to the hosted
lane. Locally, run the targeted tests for the change plus the fast checks (Ruff, mypy,
frontend lint/typecheck/build, `npm run i18n:test`, the workflow, hardening and
authorization validators and `make -f scripts/Makefile quality-repo-contracts`), push,
then dispatch the three workflows on that head.

## Dependency maintenance

The supported toolchain is Node 24.15 or a later 24.x, and Python 3.13.
`engines.node` in `frontend/package.json` (`^24.15.0`) sets the Node floor;
`.nvmrc`, `.node-version` and `.tool-versions` select the major, and the startup
guards in `scripts/dev.sh` and `frontend/scripts/runtime/{dev,test}.sh` reject an
older 24.x. `npm run quality:test-tooling` checks that this range fits the
`engines.node` of every package in `package-lock.json` and that the Node running
it satisfies the range. In CI that Node is the 24.x already cached on the
GitHub-hosted runner image: `setup-node` uses the cached version for
`node-version: '24'` because no workflow sets `check-latest`, so it can trail
the newest 24.x release. Monthly Dependabot
version updates allow minor/patch releases; the backend Docker lane allows only
patch releases so a Python minor-version migration does not change the runtime
implicitly. These `allow.update-types` filters do not restrict security updates
([GitHub option reference](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference#update-types-allow)).
Release-age rule: version updates wait 7 days, so a dependency, image or action release
is adopted only once it is at least 7 days old. The governing date of an image digest is
the `created` time in its image config; for a package or action it is the release, tag or
upload time. A younger release may be adopted only for security, in one of two cases: the
vendor flags the release itself as a security release (for example `security: true` in
nodejs.org's `dist/index.json`), or the release fixes a recorded CVE or GHSA advisory in
code this repository runs or ships. A fix in a bundled dependency that the repository does
not use, or in a build-only dependency, does not qualify unless the release itself is
vendor-flagged. The adopting commit's body records the vendor flag or the advisory IDs,
and the CHANGELOG entry records the reason. Pins adopted before this rule existed are not
re-judged. This matches Dependabot, whose cooldown applies to version updates and, per the
same option reference, not to security updates. For Dependabot version updates the
cooldown enforces the wait: every entry in `.github/dependabot.yml` sets
`cooldown.default-days: 7`, and `tests/backend/pytest/test_dependabot_cooldown.py` fails
if an entry has no cooldown, holds any update for fewer than 7 days, or exempts
dependencies with `include` or `exclude`. No check covers a release pinned by hand. For
those, the release-age review is a named review step, listed in the Risk Review checklist
of `.github/pull_request_template.md`: the adopting commit or pull request records the
governing date and either holds a younger release or records the security reason.
SemVer classification is a first filter, not compatibility evidence: review
pre-1.0 minor updates, peer dependencies and framework behavior individually.
`lucide-react` has that review recorded once: the risk in its updates is a
renamed or removed icon export, which `npm run typecheck` (tsc) reports at every
import. A lucide minor update is therefore accepted when tsc passes. Lucide 1.x
removed the brand icons (none are used here) and sets `aria-hidden="true"` on
icons that receive no accessible-name prop.

The September dependency backlog has separate decisions for each migration.

- [Runtime baselines: Node 26 / Python 3.14](https://github.com/W1z4rd1c4/RiskHub/issues/222).
  Both major upgrades are deferred. Keep Node 24 and Python 3.13 until a
  separate migration verifies the installer, images, locks and CI together.
- [Frontend framework, styling and tooling migrations](https://github.com/W1z4rd1c4/RiskHub/issues/223).
  The migration decisions are recorded on the issue. The lint configuration
  uses the `eslint-plugin-react-hooks` 7.1 recommended preset. The existing
  exception for `react-hooks/set-state-in-effect` remains because it flags page
  resets. The migration fixed the newly reported diagnostics in source.
  `eslint-plugin-react-refresh` 0.5 uses the `reactRefresh.configs.vite()` preset.
  Its stricter export check keeps non-component constants out of component modules.
  Lint runs on ESLint 10 with `@eslint/js` 10 and `globals` 17.
  `eslint-plugin-jsx-a11y` 6.10.2, the latest release, still declares
  `eslint` `^3`-`^9` as its peer range, so `frontend/package.json` admits ESLint 10
  for it through an `overrides` entry (`"eslint": "$eslint"`). Its rules use no
  API that ESLint 10 removed, and
  `tests/frontend/unit/src/a11y/jsxA11yRuntime.test.ts` checks that seeded
  violations still fail. Drop the override when the plugin's peer range
  includes ESLint 10.
  Localization uses `i18next` 27 with `react-i18next` 18. Since 18, `react`
  init options stay on the instance that sets them, so a unit test that renders
  an `i18n.createInstance()` through `I18nextProvider` sets its own
  `react: { useSuspense: false }`.
  The frontend builds with Vite 8 (Rolldown bundling, Oxc transforms and
  minification, Lightning CSS minification; the build input is
  `build.rolldownOptions`) and `@vitejs/plugin-react` 6. Unit tests run on
  Vitest 5 with `@vitest/coverage-v8` 5, jsdom 31 (the reason for the Node 24.15
  floor above) and `@testing-library/jest-dom` 8 (Vitest 5 only).
  TypeScript 6.0 remains the supported compiler. A move to TypeScript 7 requires
  both `typescript-eslint` peer support and a replacement for the JavaScript
  compiler API used by the localization, quality and accessibility checks.
  TypeScript 6 rejects `baseUrl` without `ignoreDeprecations`, so the `paths`
  entries are relative to their tsconfig.
- [Backend framework, crypto, test and tooling migrations](https://github.com/W1z4rd1c4/RiskHub/issues/224).

The GitHub Actions majors from that backlog
([#225](https://github.com/W1z4rd1c4/RiskHub/issues/225); its status is tracked
on the issue) are pinned in the workflows as `actions/checkout` v7,
`actions/setup-python` v7, `actions/setup-node` v7, `actions/cache` v6 and
`gitleaks/gitleaks-action` v3, all on the Node 24 action runtime (runner
v2.327.1 or later; GitHub-hosted runners qualify). Checkout v7 refuses fork
pull-request code under `pull_request_target` and `workflow_run`; no workflow
uses those triggers. `scripts/security/validate_workflow_pins.py` parses each
workflow and action with PyYAML (pinned `PyYAML==6.0.3`, installed by the jobs
that run it) and walks the parsed structure, so quoting and flow style cannot
hide anything. It rejects any `allow-unsafe-pr-checkout` input (any key case,
or as an `INPUT_` environment variable), every unpinned `uses:` or `image:`/
`container:` reference, and any workflow with a privileged trigger
(`pull_request_target`, `workflow_run`, `issue_comment`, `issues`, `discussion`,
`discussion_comment`, `fork`, `watch`) that references pull-request code
(`github.event.pull_request.head`, `...merge_commit_sha`, `github.head_ref`,
`github.event.workflow_run.head_*` or `pull_requests`, `refs/pull/`,
`pull/<n>/head|merge`, or `gh pr checkout`).
Setup-node v7 no longer exports a placeholder `NODE_AUTH_TOKEN`; no workflow
sets `registry-url`. Setup-python v7 removed the unused `pip-install` input.

For frontend maintenance, update the intended ranges in `frontend/package.json`,
regenerate `package-lock.json` using Node 24, and verify with a clean `npm ci`.
Resolve peer conflicts explicitly; do not use `--force` or relax checks merely to
accept a grouped update.

For Python maintenance, edit the human-maintained runtime/DB requirements and
`backend/requirements-dev.in`, then run from the repository root with Python 3.13:

```bash
python3 scripts/tools/refresh_python_dependency_lock.py
python3 scripts/tools/validate_python_dependency_lock.py
```

For a reviewed migration batch, repeat `--upgrade-package NAME` on the refresh
command for each direct or transitive package permitted to change. All other
existing pins are retained, including packages a platform-specific resolver
would otherwise omit. Resolve conflicts by reviewing the required transitive
change explicitly, then expanding the batch. The generator runs `pip check`
before writing either lock. Run canonical generation and clean installs on Linux
with Python 3.13; Windows probes cannot install the committed Linux-only `uvloop`.

Commit both generated constraint files and the development entrypoint together.
Do not hand-edit generated locks, and do not merge a lock-only bot update over
changed input requirements. Keep intentional major-version bounds in the inputs;
protobuf is held below 8 after its reviewed move to 7 (#224). The reviewed test/tooling baseline pins
Ruff 0.17.7, Mypy 2.4.1, Syrupy 6.1.1, pytest-postgresql 9.1.1, Filelock 4.3.3 and
Setuptools 84.2.1; Setuptools retains the 84.1.0 fix for the legacy wheel namespace path escape;
these changes retain every unselected development/audit pin. The reviewed
web-framework family (#224) pins FastAPI 0.168.0, Starlette 1.10.0, HTTPX 0.29.0,
Pydantic 2.14.4, pydantic-settings 2.16.4 and the Prometheus instrumentator
8.1.1. `test_backend_runtime_fastapi_pin_avoids_mal_2026_4750` pins that exact
FastAPI release and rejects 0.136.3 (MAL-2026-4750), a `MAL-2026-4750` audit
exception, `fastapi[standard]` and `fastar` in every requirement file and hashed
lock; move the pin only after a fresh upstream review. FastAPI keeps included
routers as a route tree, so tests inspect mounted routes through
`tests/backend/pytest/_route_inventory.py`, not `router.routes`.
FastAPI's native OpenTelemetry instrumentation stays disabled in `create_app`.
The reviewed data-layer family (#224) pins SQLAlchemy 2.1.10 and asyncpg 0.32.0;
`sqlalchemy-utils` is no longer a dependency because nothing imports it. The reviewed
auth/infra family (#224) pins pwdlib 0.4.2, bcrypt 5.1.0, PyOTP 2.12.5,
argon2-cffi-bindings 26.2.0, structlog 26.1.0, redis 8.2.0, protobuf 7.37.0 and pip 26.3.1;
redis is pinned at 8.2.0 rather than 8.2.1, and #224 records why.
`tests/backend/pytest/test_dependency_baseline_docs.py` requires every version named in
these pins lists to equal the exact pin `backend/requirements-dev.txt`
installs, requires each reviewed package above to stay named, and requires the
ruff-pre-commit hook `rev` in `.pre-commit-config.yaml` to be the `v<version>` tag
of that Ruff pin. `tests/backend/pytest/test_pre_commit_tooling_alignment.py`
checks the other hooks: the Bandit rev and its high-severity threshold, the
Gitleaks rev, and that the Ruff hooks run the Backend Quality Ruff command.
Dependency-audit exceptions remain governed by the security contracts.

Action updates must retain verified immutable upstream SHAs and their version
comments. When the reviewed checkout, setup-python, Trivy or SARIF upload action
changes, update its exact identity in
`scripts/security/validate_frontend_container_gate.py` and the matching
mutation-test anchors. A Trivy scanner release bump (the `version:` input, not
the action) touches every one of these places in the same change:

- the three `version:` inputs of the backend, frontend and DB-tasks Trivy steps in
  `.github/workflows/security.yml` (the frontend validator pins the backend and
  frontend steps; `test_security_workflow_trivy_scans_share_one_explicit_scanner_version`
  requires all three to match);
- `TRIVY_VERSION` in `scripts/security/validate_frontend_container_gate.py`, from
  which the mutation-test anchor in
  `tests/backend/pytest/test_frontend_container_security_contract.py` is derived;
- `docs/security/frontend-container-vulnerability-policy.md`: the explicit
  reviewed release in the scan-input list and the SARIF schema-URI range ("through
  the pinned ..."), after re-confirming the new release still emits an accepted
  schema URI and driver identity.
  `test_vulnerability_policy_names_the_pinned_trivy_scanner_version` requires
  both lines to name `TRIVY_VERSION`.

A Syft or Grype release bump passes the release-age review above and pins the Docker
Hub index digest of the upstream release tag, after confirming that the image's
`org.opencontainers.image.revision` label is the commit the tag names in the upstream
repository and that the image's `linux/amd64` binary is byte-identical to the one in
the release's `linux_amd64` archive, whose SHA-256 matches the release's checksums
file. It touches every one of these places in the same change:

- the `anchore/syft` and `anchore/grype` refs of the backend and DB-tasks lanes in
  `.github/workflows/security.yml`;
- `SYFT_IMAGE` and `GRYPE_IMAGE` in `scripts/security/prod_readiness_audit/phases.py`;
- `REVIEWED_SYFT_IMAGE` and `REVIEWED_GRYPE_IMAGE` in
  `tests/backend/pytest/test_workflow_pin_validator.py`, whose drift checks fail on any
  other Syft/Grype ref or a changed occurrence count in either file;
- the `Generate Backend SBOM (Syft)` and `Run Grype on Backend SBOM` entries of
  `EXPECTED_BACKEND_RUN_STEP_SHA256`, and the `Generate and Scan Backend DB Tasks SBOM`
  entry of `EXPECTED_DBTASKS_RUN_STEP_SHA256`, in
  `scripts/security/validate_frontend_container_gate.py` (the SHA-256 of each step's
  exact `run:` text); confirm that swapping the old refs back into the new text
  reproduces the previous hashes, so only the image changed.

Before each scan, the pipeline tags the image with its Docker ID and checks
that Syft recorded the same image and the expected Python binary. It runs the
[CPython regression checks](../../backend/security/README.md) inside that image
and retains the resulting `cpython-<lane>.vex.json` with the SBOM. Grype applies
only the proven fixes for that image and Python component. The report retains
them under `ignoredMatches` with VEX status `fixed`. To inspect the raw version
matches, run Grype against the same SBOM without `--vex`.

Both Grype lanes print every match, at every severity and including matches that
`backend/security/grype-ignore.yaml` suppresses, as a table in the job log and have Grype
write the JSON report itself (`--show-suppressed -o table -o json=/repo/grype-<lane>.json`),
so the MEDIUM matches that pass the HIGH/CRITICAL gate can be read from the log as well as
from the retained artifact. The primary guard is the exact-text pin of both lanes' Grype
steps above: any rewrite of the command (a redirect, `exec`, a command substitution, a
wrapper function, `-a stderr`, a filter such as `--only-fixed`) fails the frontend
container gate validator, and the DB-tasks job and step must also stay blocking (no
`continue-on-error`, `if:` on the job or run `defaults`).
`test_grype_lanes_log_every_match_and_write_the_json_report` is a second line of defence:
it fails when either lane's Grype `docker run` command, or anything after it in the same
step, contains `>`, `|`, `&` or `;`, when the outputs are anything other than `table`
and `json=/repo/grype-<lane>.json`, when `--show-suppressed` is missing, or when it uses
`--file`.

When `.github/workflows/release.yml` changes, review its permissions, conditions
and negative security cases. Refresh both fields in `docs/development/ci-gate-contract.json`
from the same reviewed file and run the contributor contract check.
Use `git hash-object .github/workflows/release.yml` for `git_blob_sha` and
`sha256sum .github/workflows/release.yml` for `content_sha256`. The first
identifies the Git object. The second verifies the file contents independently.
`make -f scripts/Makefile quality-repo-contracts`, which the required `Frontend + Repo
Contracts` check runs, runs six whole test files that need no database:
`test_repo_hygiene_contracts.py`, `test_additive_evidence_docs_validator.py`,
`test_contributor_command_contract.py`, `test_dependabot_cooldown.py`,
`test_workflow_pin_validator.py` and `test_frontend_container_security_contract.py` (all
in `tests/backend/pytest/`). A stale `git_blob_sha`, `content_sha256` or other drift from
`ci-gate-contract.json`, a shortened Dependabot cooldown, a workflow that interpolates
untrusted data into a shell, or a rewritten Grype step fails a required check, not only
the backend suite.
`test_required_repo_contracts_target_runs_the_ci_contract_tests`, in
`test_repo_hygiene_contracts.py`, reads GNU make's own database for the target
(`make -f scripts/Makefile -pq quality-repo-contracts`, clean environment, `LC_ALL=C`)
rather than the Makefile text. It fails unless make reports no warnings, exactly one plain
phony rule with no prerequisites and no target- or pattern-specific variables (other
than make's own `.SHELLSTATUS`), no `.IGNORE`, `.ONESHELL` or `.POSIX`, no `i` or `k` in `MAKEFLAGS`, make's default
`SHELL` and `.SHELLFLAGS`, `AUTHZ_CONTRACT_BASE_REF` and `BACKEND_PYTHON` defined only
by the Makefile's own `?=` lines, and an effective recipe equal to the expected five lines,
the last running those six files whole. It also pins the lint step that runs the target
(`Repo artifact + script syntax contracts`) by the SHA-256 of its exact `run:` text
(`EXPECTED_REPO_CONTRACT_STEP_RUN_SHA256`; recompute it when that step changes on
purpose), requires the step's keys to be exactly `name`, `env` and `run` with only the
three event variables in `env`, and refuses `continue-on-error`, `if:` or run `defaults`
on the lint job and any make variable (`MAKEFLAGS`, `MFLAGS`, `GNUMAKEFLAGS`,
`MAKEFILES`, `BACKEND_PYTHON`) in the workflow or job `env`. Because the guard
runs inside the target, the required check reports any of the other five files leaving
it; removing `test_repo_hygiene_contracts.py` itself is caught when the backend suite
runs the guard.

Before merging a maintenance batch, require clean dependency installs, security
audits, frontend unit/lint/type/build checks, full backend regression, applicable
PostgreSQL/Redis and packaging contracts, and all four hosted Playwright shards
plus their aggregate on the final PR head. Close superseded grouped PRs only when
the maintenance replacement has merged and each deferred migration has a linked
issue. Review and remove temporary bounds as those migrations land.
