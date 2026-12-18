# RiskHub Development Makefile
# Usage: make -f scripts/Makefile <target>

AUTHZ_CONTRACT_BASE_REF ?= HEAD
# Caller-supplied values reach recipes only through the environment, quoted as
# "$$NAME", so the shell never parses them as code (review S4).
export AUTHZ_CONTRACT_BASE_REF IP
BACKEND_PYTHON ?= $(shell if [ -x backend/venv/bin/python ]; then printf './venv/bin/python'; elif command -v python3 >/dev/null 2>&1; then command -v python3; else command -v python; fi)

.PHONY: help dev dev-full docker docker-lan docker-reset stop clean test test-fast test-cov test-db-contracts test-postgres-ci test-benchmarks test-architecture-locks migrate logs shell db db-shell lint lint-frontend lint-backend lint-types quality-suppression-budget quality-repo-contracts readme-coverage docs-tree-audit docs-topology-consistency verify verify-prod-install-scripts verify-startup-scripts security-contract-probe security-redis-resilience security-gap-round5 public-repo-hygiene public-leak-audit prod-readiness-audit-local release-parity-audit release-parity-identity-lanes identity-negative-network

# Default target
help:
	@echo "RiskHub Development Commands"
	@echo "============================"
	@echo ""
	@echo "Run as: make -f scripts/Makefile <target>"
	@echo ""
	@echo "Development:"
	@echo "  ./scripts/install.sh demo     - Public first-run Docker onboarding entrypoint"
	@echo "  ./scripts/install.sh dev      - Public local contributor entrypoint"
	@echo "  ./scripts/install.sh production --target docker|linux - Public guided production install"
	@echo "  make dev          - Start local backend only via ./scripts/dev.sh --backend"
	@echo "  make dev-full     - Start local backend + frontend via ./scripts/dev.sh"
	@echo "  make docker       - Start Docker onboarding stack via ./scripts/compose.sh up"
	@echo "  make docker-reset - Reset Docker stack with deterministic E2E data"
	@echo "  make stop         - Stop Docker dev containers"
	@echo ""
	@echo "Database:"
	@echo "  make db           - Start only DB + Redis via ./scripts/compose.sh up --profile db-only"
	@echo "  make migrate      - Run Alembic migrations"
	@echo "  make db-shell     - Open psql shell in database"
	@echo ""
	@echo "Testing:"
	@echo "  make test         - Run backend regression (excludes benchmark marker)"
	@echo "  make test-fast    - Run the fast SQLite backend regression contract"
	@echo "  make test-db-contracts - Run the blocking Postgres DB-truth contract"
	@echo "  make test-benchmarks - Run environment-sensitive backend benchmark tests"
	@echo "  make test-postgres-ci - Run the blocking Postgres CI regression contract"
	@echo "  make test-architecture-locks - Run architecture invariant-lock tests"
	@echo "  make test-e2e     - Run Playwright E2E tests"
	@echo "  make lint         - Run frontend + backend lint"
	@echo "  make lint-frontend - Run frontend lint + typecheck + deadcode + build + debt budget"
	@echo "  make lint-backend - Run backend Ruff lint (app + tests/backend/pytest + backend/scripts) + suppression budget"
	@echo "  make lint-types   - Run backend mypy type checks"
	@echo "  make quality-suppression-budget - Enforce backend/app suppression allowlist budget"
	@echo "  make quality-repo-contracts - Enforce repo artifact hygiene + script syntax contracts"
	@echo ""
	@echo "Utilities:"
	@echo "  make logs         - Tail all Docker logs"
	@echo "  make shell        - Open shell in backend container"
	@echo "  make clean        - Remove containers, volumes, and caches"
	@echo "  make verify-prod-install-scripts - Validate Phase 500 prod scripts"
	@echo "  make verify-startup-scripts - Validate supported dev startup scripts"
	@echo "  make readme-coverage - Audit README coverage for all in-scope folders"
	@echo "  make docs-tree-audit - Audit canonical docs-tree topology/link integrity"
	@echo "  make docs-topology-consistency - Enforce docs topology, declared inventory accuracy and topology dates"
	@echo "  make verify       - Run fast repository verification checks"
	@echo "  make security-contract-probe - Run deterministic protocol/contract drift probe harness"
	@echo "  make security-redis-resilience - Run Redis fail-closed resilience tests"
	@echo "  make security-gap-round5 - Run Round-5 targeted security gap tests"
	@echo "  make public-repo-hygiene - Scan tracked files for public path/privacy leaks"
	@echo "  make public-leak-audit - Scan current tree + git history for public leak risks"
	@echo "  make prod-readiness-audit-local - Run local production-readiness deep audit runner"
	@echo "  make release-parity-audit - Run startup/dependency release parity audit"
	@echo "  make release-parity-identity-lanes [PARITY_LANES='lane ...'] - Run only the ADR-019 identity lane matrix (no GO decision)"
	@echo "  make identity-negative-network - Native Docker lanes: zero Microsoft identity egress (needs Docker, root/sudo iptables, TEST_DATABASE_URL, TEST_REDIS_URL)"

# =============================================================================
# Development
# =============================================================================

dev:
	./scripts/dev.sh --backend

dev-full:
	./scripts/dev.sh

docker:
	./scripts/compose.sh up

docker-lan:
	./scripts/compose.sh up --lan "$$IP"

docker-reset:
	./scripts/compose.sh reset --dataset test

stop:
	./scripts/compose.sh down

# =============================================================================
# Database
# =============================================================================

db:
	./scripts/compose.sh up --profile db-only

# Run migrations
migrate:
	cd backend && ./venv/bin/alembic upgrade head

# Open database shell
db-shell:
	@if docker compose version >/dev/null 2>&1; then \
		docker compose -f docker-compose.yml exec db psql -U riskhub -d riskhub; \
	elif command -v docker-compose >/dev/null 2>&1; then \
		docker-compose -f docker-compose.yml exec db psql -U riskhub -d riskhub; \
	else \
		echo "Docker Compose not found" >&2; exit 1; \
	fi

# =============================================================================
# Testing
# =============================================================================

# Run backend tests
test:
	cd backend && $(BACKEND_PYTHON) -m pytest -v -m "not postgres and not benchmark" --no-cov

test-fast:
	cd backend && $(BACKEND_PYTHON) -m pytest -q -m "not postgres and not benchmark" --no-cov

test-db-contracts: test-postgres-ci

test-benchmarks:
	cd backend && $(BACKEND_PYTHON) -m pytest -q -m benchmark --no-cov

test-postgres-ci:
	@test -n "$$TEST_DATABASE_URL" || (echo "TEST_DATABASE_URL is required for make test-postgres-ci" >&2; exit 1)
	@BACKEND_PYTHON="$(BACKEND_PYTHON)"; \
	count=$$(cd backend && TEST_DATABASE_URL="$$TEST_DATABASE_URL" $$BACKEND_PYTHON -m pytest --collect-only -q -m postgres --strict-markers --no-cov | grep -c "test_"); \
		if [ "$$count" -lt 1 ]; then echo "Expected at least one postgres-marked test, collected $$count" >&2; exit 1; fi
	BACKEND_PYTHON="$(BACKEND_PYTHON)"; cd backend && TEST_DATABASE_URL="$$TEST_DATABASE_URL" $$BACKEND_PYTHON -m pytest -m postgres -q --strict-markers --no-cov
	BACKEND_PYTHON="$(BACKEND_PYTHON)"; cd backend && TEST_DATABASE_URL="$$TEST_DATABASE_URL" $$BACKEND_PYTHON -m pytest -c pytest.ini -q \
		--strict-markers \
		--no-cov \
		../tests/backend/pytest/test_postgres_schema_contracts.py \
		../tests/backend/pytest/test_outbox_approval_flow.py \
		../tests/backend/pytest/test_approval_workflow.py \
		../tests/backend/pytest/test_health.py

test-architecture-locks:
	cd backend && $(BACKEND_PYTHON) -m pytest -q ../tests/backend/pytest/architecture ../tests/backend/pytest/test_w0_harness_contract_red.py --no-cov

# Run backend tests with coverage
test-cov:
	cd backend && COVERAGE_CORE=sysmon $(BACKEND_PYTHON) -m pytest --cov=app --cov-report=term-missing --cov-report=html:../tests/results/backend/coverage_html --cov-fail-under=69 -v

# Run E2E tests
test-e2e:
	@test "$${RISKHUB_E2E_TEST_DATABASE:-}" = "1" || (echo "Refusing E2E reset: export RISKHUB_E2E_TEST_DATABASE=1 and use a DATABASE_URL ending in _test" >&2; exit 1)
	cd backend && venv/bin/python -m scripts.run_playwright_matrix

# Run frontend lint, debt budget and UI-consistency ratchet
lint-frontend:
	cd frontend && npm run lint && npm run typecheck && npm run cleanup:deadcode && npm run build && npm run quality:debt && npm run quality:ui-ratchet

# Run backend lint
lint-backend:
	cd backend && $(BACKEND_PYTHON) -m ruff check app ../tests/backend/pytest scripts
	python3 scripts/tools/suppression_budget.py

lint-types:
	cd backend && $(BACKEND_PYTHON) -m mypy --config-file mypy.ini app

quality-suppression-budget:
	python3 scripts/tools/suppression_budget.py

quality-repo-contracts:
	bash -n scripts/install.sh scripts/compose.sh scripts/dev.sh scripts/deploy.sh
	python3 -m py_compile backend/scripts/migrate_controls.py backend/scripts/migrate_kris.py backend/scripts/migrate_risks.py backend/scripts/seed_users.py backend/scripts/seed_demo.py
	python3 scripts/security/validate_authz_capability_contract.py --base-ref="$$AUTHZ_CONTRACT_BASE_REF"
	python3 scripts/quality/validate_additive_evidence_docs.py --base-ref="$$AUTHZ_CONTRACT_BASE_REF"
	cd backend && $(BACKEND_PYTHON) -m pytest -q ../tests/backend/pytest/test_repo_hygiene_contracts.py ../tests/backend/pytest/test_additive_evidence_docs_validator.py ../tests/backend/pytest/test_contributor_command_contract.py ../tests/backend/pytest/test_dependabot_cooldown.py ../tests/backend/pytest/test_workflow_pin_validator.py ../tests/backend/pytest/test_frontend_container_security_contract.py ../tests/backend/pytest/test_tooling_security.py

# Run full lint suite
lint: lint-frontend lint-backend

# =============================================================================
# Utilities
# =============================================================================

# Tail Docker logs
logs:
	./scripts/compose.sh logs

# Backend container shell
shell:
	@if docker compose version >/dev/null 2>&1; then \
		docker compose -f docker-compose.yml exec backend /bin/bash; \
	elif command -v docker-compose >/dev/null 2>&1; then \
		docker-compose -f docker-compose.yml exec backend /bin/bash; \
	else \
		echo "Docker Compose not found" >&2; exit 1; \
	fi

# Clean everything
clean:
	./scripts/compose.sh down --volumes
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name "node_modules" -exec rm -rf {} + 2>/dev/null || true
	rm -rf frontend/dist backend/.coverage tests/results

# =============================================================================
# Production Deployment
# =============================================================================

verify-prod-install-scripts:
	bash -n scripts/deploy.sh scripts/deploy/lib/*.sh scripts/prod/*.sh scripts/prod/lib/*.sh scripts/release/build_linux_bundle.sh docker/redis/entrypoint.sh
	docker run --rm -v "$$(pwd)":/work -w /work koalaman/shellcheck:stable@sha256:bb596a0d169b85ddd81d8b6d3a2ff6d5baf5fca10b97f575ebc647c3dff62b3d -x scripts/deploy.sh scripts/deploy/lib/*.sh scripts/prod/*.sh scripts/prod/lib/*.sh scripts/release/build_linux_bundle.sh docker/redis/entrypoint.sh
	python3 -m py_compile scripts/deploy/lib/render.py scripts/deploy/lib/release_bundle.py
	docker build --target runtime -t riskhub-backend:verify-prod-install-scripts backend
	test "$$(docker image inspect --format '{{.Config.User}}' riskhub-backend:verify-prod-install-scripts)" = "10001:10001"
	docker run --rm --cap-drop=ALL riskhub-backend:verify-prod-install-scripts sh -ec 'test "$$(id -u)" = 10001 && test -w /app/logs'
	docker run --rm riskhub-backend:verify-prod-install-scripts sh -lc 'python -c "from pathlib import Path; assert not Path(\"/app/scripts\").exists()"'
	docker run --rm riskhub-backend:verify-prod-install-scripts sh -lc 'python -c "from pathlib import Path; root = Path(\"/app\"); hidden = sorted(str(path.relative_to(root)) for path in root.rglob(\".*\")); assert not hidden, hidden"'
	docker run --rm riskhub-backend:verify-prod-install-scripts sh -lc 'python -c "from pathlib import Path; from alembic.config import Config; assert Path(\"/app/alembic\").is_dir(); assert Path(\"/app/alembic.ini\").is_file(); import app.core.schema_guard; Config(\"/app/alembic.ini\")"'
	docker build --target dbtasks -t riskhub-backend-db:verify-prod-install-scripts backend
	test "$$(docker image inspect --format '{{.Config.User}}' riskhub-backend-db:verify-prod-install-scripts)" = "10001:10001"
	docker run --rm --cap-drop=ALL riskhub-backend-db:verify-prod-install-scripts sh -ec 'test "$$(id -u)" = 10001 && test -w /app/logs'
	docker run --rm riskhub-backend-db:verify-prod-install-scripts sh -lc 'test -f /app/scripts/seed_roles_permissions.py && test -f /app/scripts/seed_departments.py && test -f /app/scripts/bootstrap_sso_user.py && test -f /app/scripts/revoke_refresh_sessions.py'
	docker run --rm riskhub-backend-db:verify-prod-install-scripts sh -lc 'python -c "from pathlib import Path; scripts = Path(\"/app/scripts\"); expected = {\"__init__.py\", \"bootstrap_sso_user.py\", \"bootstrap_local_users.py\", \"identity_installation.py\", \"identity_preflight.py\", \"identity_restore.py\", \"local_recovery.py\", \"local_auth_keys.py\", \"revoke_refresh_sessions.py\", \"seed_departments.py\", \"seed_roles_permissions.py\"}; actual = {path.name for path in scripts.iterdir()}; assert actual == expected, actual"'
	docker run --rm riskhub-backend-db:verify-prod-install-scripts sh -lc 'python -c "from pathlib import Path; root = Path(\"/app\"); hidden = sorted(str(path.relative_to(root)) for path in root.rglob(\".*\")); assert not hidden, hidden"'
	docker run --rm riskhub-backend-db:verify-prod-install-scripts sh -lc 'python -c "import scripts.seed_roles_permissions, scripts.seed_departments, scripts.bootstrap_sso_user, scripts.bootstrap_local_users, scripts.identity_installation, scripts.identity_restore, scripts.revoke_refresh_sessions"'
	docker build -t riskhub-frontend:verify-prod-install-scripts frontend
	docker run --rm riskhub-frontend:verify-prod-install-scripts sh -lc 'test "$$(id -u)" != "0"'
	docker build -t riskhub-redis:verify-prod-install-scripts -f docker/redis/Dockerfile docker/redis
	docker run --rm riskhub-redis:verify-prod-install-scripts sh -lc 'test "$$(id -u)" != "0"'
	cd backend && RISKHUB_PRIVILEGE_TEST_IMAGE=python@sha256:00faa2debb87529f9f0764e9491d8ba400a3678976616c3bd7cb193745ac20d1 $(BACKEND_PYTHON) -m pytest ../tests/backend/pytest/test_native_deploy_contracts.py ../tests/backend/pytest/test_linux_release_bundle_security.py ../tests/backend/pytest/test_linux_release_lifecycle_security.py ../tests/backend/pytest/test_production_hardening.py ../tests/backend/pytest/test_phase500_script_contracts.py ../tests/backend/pytest/test_phase500_script_runtime_contracts.py ../tests/backend/pytest/test_deploy_renderer_contracts.py ../tests/backend/pytest/test_deploy_cli_contracts.py ../tests/backend/pytest/test_repo_hygiene_contracts.py ../tests/backend/pytest/test_settings_secret_files.py -q

verify-startup-scripts:
	bash -n scripts/install.sh scripts/compose.sh scripts/dev.sh scripts/deploy.sh
	docker run --rm -v "$$(pwd)":/work -w /work koalaman/shellcheck:stable@sha256:bb596a0d169b85ddd81d8b6d3a2ff6d5baf5fca10b97f575ebc647c3dff62b3d -x scripts/install.sh scripts/compose.sh scripts/dev.sh scripts/deploy.sh

readme-coverage:
	python3 scripts/tools/readme_coverage.py audit

docs-tree-audit:
	python3 scripts/tools/docs_tree_audit.py --scope canonical

docs-topology-consistency:
	python3 scripts/check_docs_contract.py
	python3 scripts/tools/validate_documentation_ownership.py
	python3 scripts/tools/readme_coverage.py audit
	python3 scripts/tools/docs_tree_audit.py --scope canonical --max-root-hops 3 --fail-on-unreachable
	python3 scripts/tools/structure_metrics_guard.py

verify: docs-topology-consistency quality-repo-contracts

security-contract-probe:
	bash scripts/security/run_protocol_contract_probe.sh

security-redis-resilience:
	cd backend && $(BACKEND_PYTHON) -m pytest ../tests/backend/pytest/test_rate_limit_redis_resilience.py ../tests/backend/pytest/test_auth_lockout_redis_resilience.py -q

security-gap-round5:
	cd backend && $(BACKEND_PYTHON) -m pytest \
		../tests/backend/pytest/test_rate_limit_redis_resilience.py \
		../tests/backend/pytest/test_auth_lockout_redis_resilience.py \
		../tests/backend/pytest/test_protocol_parser_security.py \
		../tests/backend/pytest/test_state_machine_valid_session.py \
		../tests/backend/pytest/test_rbac_write_surface.py \
		../tests/backend/pytest/test_outbound_egress_guards.py \
		../tests/backend/pytest/test_dev_auth_boundary.py -q

public-repo-hygiene:
	python3 scripts/security/validate_public_repo_hygiene.py

public-leak-audit:
	bash scripts/security/run_public_repo_leak_audit.sh

prod-readiness-audit-local:
	bash scripts/security/run_prod_readiness_audit_local.sh

release-parity-audit:
	python3 scripts/security/run_release_parity_audit.py

# ADR-019 identity deployment-method lanes only; PARITY_LANES restricts the matrix.
PARITY_LANES ?=
release-parity-identity-lanes:
	python3 scripts/security/run_release_parity_audit.py --identity-lanes-only --lane-summary $(foreach lane,$(PARITY_LANES),--identity-lane $(lane))

# ADR-019 section 5 negative-network evidence for custom-docker-{required,optional}:
# builds the backend runtime and DB-task images, then runs every native journey in
# them inside a network boundary (dedicated bridge network, DNS sinkhole, iptables
# reject; tests/backend/pytest/_native_network_boundary.py) and under the egress
# recorder. Writes tests/results/identity-negative-network/.
# Needs Docker, iptables as root or through passwordless `sudo -n` (the boundary
# fails closed otherwise), and disposable TEST_DATABASE_URL (PostgreSQL) and TEST_REDIS_URL.
NEGATIVE_NETWORK_IMAGE ?= riskhub-negative-network-backend
identity-negative-network:
	@# A default-directory result from an earlier run must not survive a run that fails
	@# before writing one (the lane test also removes its own file first).
	rm -f tests/results/identity-negative-network/custom-docker-required.json \
		tests/results/identity-negative-network/custom-docker-optional.json
	@test -n "$$TEST_DATABASE_URL" -a -n "$$TEST_REDIS_URL" || { echo "Set TEST_DATABASE_URL and TEST_REDIS_URL to disposable services" >&2; exit 2; }
	cd backend && $(BACKEND_PYTHON) ../tests/backend/pytest/_native_network_boundary.py preflight
	docker build --platform linux/amd64 --target runtime -t $(NEGATIVE_NETWORK_IMAGE):runtime backend
	docker build --platform linux/amd64 --target dbtasks -t $(NEGATIVE_NETWORK_IMAGE):dbtasks backend
	cd backend && NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE=$(NEGATIVE_NETWORK_IMAGE):runtime \
		NATIVE_NEGATIVE_NETWORK_DBTASKS_IMAGE=$(NEGATIVE_NETWORK_IMAGE):dbtasks \
		$(BACKEND_PYTHON) -m pytest ../tests/backend/pytest/test_native_negative_network.py -q --no-cov
