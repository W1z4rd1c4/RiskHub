from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ROOT = REPO_ROOT / "backend"


def _async_test_url(database_url: str) -> str:
    if database_url.startswith("sqlite://"):
        return database_url.replace("sqlite://", "sqlite+aiosqlite://", 1)
    if database_url.startswith("postgresql+psycopg2://"):
        return database_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return database_url


def _run_alembic(database_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    env["TEST_DATABASE_URL"] = _async_test_url(database_url)
    env.setdefault("SECRET_KEY", "test-secret-key-32-chars-minimum-value")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )


def test_alembic_chain_is_clean(alembic_live_db) -> None:
    result = _run_alembic(alembic_live_db.database_url, "check")

    output = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, output
    assert "No new upgrade operations detected" in output


@pytest.mark.postgres
def test_alembic_upgrade_head_matches_metadata_on_postgres() -> None:
    """Rehearse zero-to-head Alembic upgrade on a fresh PostgreSQL DB and verify zero diff."""
    raw_url = os.environ.get("TEST_DATABASE_URL", "")
    if not raw_url.startswith(("postgresql", "postgres://")):
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL")

    parsed = make_url(raw_url)
    sync_driver = "postgresql+psycopg2"
    admin_url = parsed.set(drivername=sync_driver, database="postgres")
    disposable_db = f"riskhub_alembic_check_{uuid4().hex[:12]}"
    target_url = parsed.set(drivername=sync_driver, database=disposable_db)

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{disposable_db}"'))

        target_url_str = target_url.render_as_string(hide_password=False)
        upgrade = _run_alembic(target_url_str, "upgrade", "head")
        upgrade_output = f"{upgrade.stdout}\n{upgrade.stderr}"
        assert upgrade.returncode == 0, upgrade_output

        check = _run_alembic(target_url_str, "check")
        check_output = f"{check.stdout}\n{check.stderr}"
        assert check.returncode == 0, check_output
        assert "No new upgrade operations detected" in check_output
    finally:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) "
                    "FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": disposable_db},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{disposable_db}"'))
        admin_engine.dispose()
