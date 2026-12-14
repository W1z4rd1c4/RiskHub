# Technology Stack

**Analysis Date:** 2026-05-25

## Languages

**Primary:**
- Python 3.13+ - backend API and services (`backend/app/`, `backend/Dockerfile`)
- TypeScript 6.0 - frontend application (`frontend/src/`, `frontend/package.json`)

**Secondary:**
- JavaScript - tooling/config (`frontend/*.js`)
- SQL - Alembic migrations (`backend/alembic/versions/`)
- Shell/Make - local orchestration (`scripts/dev.sh`, `scripts/compose.sh`, `scripts/Makefile`)

## Runtime and Infrastructure

- Backend runtime: `python:3.13-alpine` (`backend/Dockerfile`)
- Frontend build runtime: `node:24-alpine` (`frontend/Dockerfile`)
- Frontend serving runtime: `nginx:alpine` (`frontend/Dockerfile`, `frontend/nginx.conf`)
- Local Node parity baseline: Node 24.15 or a later 24.x, set by `engines.node` (`^24.15.0`) in `frontend/package.json`; `.nvmrc` and `.node-version` select major `24` for startup/runtime script parity with CI/Docker
- Database: PostgreSQL 16 (dev stack via `docker-compose.yml` orchestrated by `scripts/compose.sh`; production contract requires external PostgreSQL)
- Cache/rate-limit backend: Redis 7 (dev stack via `docker-compose.yml` orchestrated by `scripts/compose.sh`; production runtime via supported docker/linux deployment targets and `backend/app/main.py`)

## Core Frameworks and Libraries

**Backend:**
- FastAPI + Uvicorn (`backend/app/main.py`, `backend/requirements.txt`)
- SQLAlchemy async + `asyncpg` (`backend/app/db/session.py`, `backend/requirements.txt`)
- Alembic migrations (`backend/alembic/`)
- Pydantic v2 + pydantic-settings (`backend/app/core/config.py`)
- APScheduler for background jobs with split lock/runtime/tracking helpers (`backend/app/core/scheduler.py`, `backend/app/core/scheduler_locks.py`, `backend/app/core/scheduler_runtime.py`, `backend/app/core/scheduler_tracking.py`)

**Frontend:**
- React 19 + React Router 7 (`frontend/src/main.tsx`, `frontend/src/App.tsx`, `frontend/package.json`)
- TanStack Query for server-state caching (`frontend/src/App.tsx`, `frontend/package.json`)
- Tailwind CSS + PostCSS (`frontend/tailwind.config.js`, `frontend/postcss.config.js`)
- i18next + react-i18next for localization (`frontend/src/i18n/`, `frontend/package.json`)
- Entra ID (SSO) client via MSAL (`frontend/src/services/entraAuth.ts`, `frontend/package.json`)

## Key Dependency Highlights

**Backend highlights (`backend/requirements.txt`):**
- `fastapi`, `uvicorn[standard]`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`
- `PyJWT[crypto]`, `pwdlib` with the `bcrypt` and `argon2-cffi` backends, `pyotp`
- `redis`, `APScheduler`, `structlog`, `prometheus-fastapi-instrumentator`, `opentelemetry-sdk`
- Runtime dependency set is pinned to exact versions in `backend/requirements.txt` for release reproducibility

**Frontend highlights (`frontend/package.json`):**
- `react`, `react-dom`, `react-router-dom`, `@tanstack/react-query`
- `framer-motion`, `recharts`, `i18next`
- `@azure/msal-browser` (Entra ID SSO)
- `vitest`, `@playwright/test`, Testing Library, MSW

## Tooling and Quality Gates

- Backend testing: `pytest`, `pytest-asyncio`, `pytest-cov` (`backend/pytest.ini`)
- Backend linting: Ruff (`backend/ruff.toml`, `backend/requirements-dev.txt`)
- Frontend testing: Vitest + Playwright (`frontend/vitest.config.ts`, `frontend/playwright.config.ts`)
- Frontend linting: ESLint (`frontend/eslint.config.js`)
- Repo-level security checks: Bandit, pip-audit, Trivy, Syft+Grype correlation, gitleaks (`.pre-commit-config.yaml`, `.github/workflows/security.yml`)

## Configuration Model

- Backend settings centralized in `Settings` (`backend/app/core/config.py`)
- Local API routing defaults to relative `/api/v1` (`frontend/src/services/apiClient.ts`)
- Vite dev proxy forwards `/api` to backend (`frontend/vite.config.ts`)
- Production hardening checks enforced at startup (`backend/app/main.py`)

## Scale Metrics Source

- Current repository-size metrics live in `.planning/codebase/STRUCTURE.md`.
- Use git-tracked file counts for those metrics and validate them with `python3 scripts/tools/structure_metrics_guard.py`.
- Do not duplicate numeric scale snapshots here; this file documents runtime and dependency choices.
- The TypeScript, React and React Router versions above are checked against `frontend/package.json` and `frontend/package-lock.json` by `tests/backend/pytest/test_planning_stack_versions.py`.

---

*Stack analysis refreshed on 2026-05-25*
