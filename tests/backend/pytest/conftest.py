"""
Pytest configuration and fixtures for backend tests.
"""
# ruff: noqa: E402

import os
import re
import secrets
from pathlib import Path

# Ensure app can import in test runs without requiring production secrets.
# Must run before importing any app modules that call get_settings() at import time.
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault("SECRET_KEY", "test-secret-key-32-chars-minimum-value")
# Use fast Argon2id parameters by default in tests; @pytest.mark.prod_kdf restores production cost.
os.environ.setdefault("RISKHUB_FAST_TEST_KDF", "1")

# Isolate audit/application log directories per pytest-xdist worker so parallel
# workers never race on backend/logs/audit.json.log (serial runs keep default).
_XDIST_WORKER_ID = os.environ.get("PYTEST_XDIST_WORKER", "").strip()
if _XDIST_WORKER_ID and _XDIST_WORKER_ID.lower() != "master":
    _CLEAN_XDIST_WORKER = re.sub(r"[^a-z0-9_]", "_", _XDIST_WORKER_ID.lower()).strip("_")
    if _CLEAN_XDIST_WORKER:
        os.environ.setdefault(
            "RISKHUB_LOG_DIR",
            str(Path(__file__).resolve().parents[3] / "backend" / "logs" / f"pytest-{_CLEAN_XDIST_WORKER}"),
        )


def _normalize_async_database_url(url: str) -> str:
    """Normalize a DB URL to an async SQLAlchemy URL suitable for create_async_engine()."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgresql+psycopg2://"):
        return url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    if url.startswith("sqlite://"):
        return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
    return url


def _derive_xdist_postgres_url(base_url: str, worker_id: str) -> tuple[str, str | None]:
    """Return ``(worker_url, worker_db_name)`` for a pytest-xdist worker on PostgreSQL."""
    cleaned_worker = re.sub(r"[^a-z0-9_]", "_", worker_id.strip().lower()).strip("_")
    if not cleaned_worker or cleaned_worker == "master":
        return base_url, None
    from sqlalchemy.engine import make_url

    parsed = make_url(base_url)
    base_db = parsed.database or ""
    if not base_db:
        return base_url, None
    suffix = f"_{cleaned_worker}"
    worker_db = f"{base_db[: 63 - len(suffix)]}{suffix}"
    worker_url = parsed.set(database=worker_db).render_as_string(hide_password=False)
    return worker_url, worker_db


# Default is fast SQLite in-memory. Override by exporting TEST_DATABASE_URL.
_RAW_TEST_DATABASE_URL = _normalize_async_database_url(
    os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
)
_USING_POSTGRES = _RAW_TEST_DATABASE_URL.startswith("postgresql")
_POSTGRES_BASE_DATABASE_URL: str | None = _RAW_TEST_DATABASE_URL if _USING_POSTGRES else None
_POSTGRES_WORKER_DB_NAME: str | None = None
if _USING_POSTGRES:
    TEST_DATABASE_URL, _POSTGRES_WORKER_DB_NAME = _derive_xdist_postgres_url(
        _RAW_TEST_DATABASE_URL,
        os.environ.get("PYTEST_XDIST_WORKER", ""),
    )
else:
    TEST_DATABASE_URL = _RAW_TEST_DATABASE_URL
os.environ["TEST_DATABASE_URL"] = TEST_DATABASE_URL
# Ensure app settings and Alembic use the test database during test runs.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import asyncio
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime
from typing import Any, AsyncGenerator, AsyncIterator, Callable, Generator
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pwdlib.hashers.bcrypt import BcryptHasher
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool
from syrupy.assertion import SnapshotAssertion
from syrupy.extensions.amber import AmberSnapshotExtension
from syrupy.location import PyTestLocation

# Tests now live outside /backend, so add backend root explicitly for imports.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKEND_ROOT = _REPO_ROOT / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Department, Risk, Role, User
from app.models.risk import RiskStatus
from app.models.user import AccessScope
from tests.backend.pytest._app_state_test_support import StatePatch

_ALEMBIC_INI_PATH = _BACKEND_ROOT / "alembic.ini"
# Existing SQLite test fixtures intentionally insert detached synthetic FK IDs
# (e.g., test_vendors.py::test_vendors_list_scoping_includes_cross_department_owner,
# test_controls.py::test_control_linked_risks_show_direct_owner_risk_and_redact_hidden_risk),
# so keep SQLite's default PRAGMA foreign_keys=OFF semantics; Postgres enforces FKs in CI.
_SQLITE_FOREIGN_KEYS_ENABLED = False
_POSTGRES_DIRTY: list[bool] = [True]

_FAST_TEST_PASSWORD_HASHER = PasswordHash((Argon2Hasher(memory_cost=8, time_cost=1, parallelism=1), BcryptHasher()))
_FAST_TEST_DUMMY_PASSWORD_HASH = _FAST_TEST_PASSWORD_HASHER.hash(secrets.token_urlsafe(32))
_PROD_PASSWORD_HASHER = PasswordHash((Argon2Hasher(memory_cost=65536, time_cost=3, parallelism=1), BcryptHasher()))
_PROD_DUMMY_PASSWORD_HASH: str | None = None


@dataclass(frozen=True)
class AlembicLiveDb:
    database_url: str
    current_revision: str | None
    head_revision: str | None


@pytest.fixture(scope="session")
def _alembic_live_db_template(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str | None]:
    """Create and stamp one reusable SQLite template DB at Alembic head per pytest session."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    template_dir = tmp_path_factory.mktemp("alembic_live_template")
    template_path = template_dir / "riskhub-alembic-live-template.db"
    alembic_cfg = Config(str(_ALEMBIC_INI_PATH))
    script = ScriptDirectory.from_config(alembic_cfg)
    head_revision = script.get_current_head()

    engine = create_engine(f"sqlite:///{template_path}")
    try:
        with engine.begin() as connection:
            Base.metadata.create_all(connection)
            connection.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(text("DELETE FROM alembic_version"))
            connection.execute(
                text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
                {"revision": head_revision},
            )
    finally:
        engine.dispose()
    return template_path, head_revision


@pytest.fixture
def alembic_live_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _alembic_live_db_template: tuple[Path, str | None],
) -> Generator[AlembicLiveDb, None, None]:
    """Create a disposable migration-versioned DB and report revision state.

    SQLite cannot execute several historical ALTER CONSTRAINT migrations. The fast
    harness therefore creates metadata and stamps the disposable DB at head. The
    Postgres gate remains responsible for exercising the real Alembic migration
    chain against a production-like dialect.
    """
    import shutil

    from alembic.runtime.migration import MigrationContext

    from app.core.settings import get_settings

    template_path, head_revision = _alembic_live_db_template
    db_path = tmp_path / "riskhub-alembic-live.db"
    shutil.copy2(template_path, db_path)
    database_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("TEST_DATABASE_URL", database_url.replace("sqlite://", "sqlite+aiosqlite://", 1))
    get_settings.cache_clear()

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            current_revision = MigrationContext.configure(connection).get_current_revision()
        yield AlembicLiveDb(
            database_url=database_url,
            current_revision=current_revision,
            head_revision=head_revision,
        )
    finally:
        engine.dispose()
        get_settings.cache_clear()


@pytest.fixture
def unprivileged_write_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse in-process writes the unprivileged CI runner's kernel would refuse (R3-CI-1).

    The release audits run the deploy contract suites as a non-root runner, where
    opening an owner-read-only file (a 0400/0440 protected secret) for writing, or
    creating a file in an owner-read-only directory, fails with EACCES. Root's
    CAP_DAC_OVERRIDE hides that, so a root run applies the owner-bit rule to
    ``Path.open`` (which ``write_text``/``write_bytes`` use). Unprivileged, the
    kernel already enforces it and nothing is patched. Subprocesses are untouched.
    """
    import errno
    import stat as stat_module

    if os.geteuid() != 0:
        return
    original_open = Path.open

    def _owner_read_only(target: Path) -> bool:
        info = target.stat()
        return info.st_uid == os.geteuid() and not info.st_mode & stat_module.S_IWUSR

    def guarded_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if any(flag in mode for flag in "wax+"):
            # An existing file needs its own write bit (O_EXCL fails on it first);
            # a new file needs its directory's.
            if self.exists():
                refused = "x" not in mode and _owner_read_only(self)
            else:
                refused = self.parent.exists() and _owner_read_only(self.parent)
            if refused:
                raise PermissionError(errno.EACCES, "Permission denied (unprivileged runner semantics)", str(self))
        return original_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)


@pytest.fixture
def frozen_clock():
    from freezegun import freeze_time

    frozen_now = datetime(2026, 5, 7, 12, 0, 0, tzinfo=UTC)
    with freeze_time(frozen_now):
        yield


@pytest.fixture
def stable_uuid():
    counter = 0

    def next_uuid() -> UUID:
        nonlocal counter
        counter += 1
        return UUID(f"00000000-0000-7000-8000-{counter:012d}")

    return next_uuid


_REDACT_EXACT = {"id", "trace_id", "request_id", "ip", "email"}


class RedactingSnapshotExtension(AmberSnapshotExtension):
    """Syrupy extension that redacts volatile identity and timestamp fields."""

    @classmethod
    def _redact(cls, data: Any) -> Any:
        # Normalize dataclasses before Amber sees them: Syrupy 6 serializes their
        # fields natively, while older versions use repr, bypassing dict redaction.
        if is_dataclass(data) and not isinstance(data, type):
            return cls._redact({field.name: getattr(data, field.name) for field in fields(data)})
        if isinstance(data, dict):
            return {
                key: "<redacted>" if cls._should_redact_key(str(key)) else cls._redact(value)
                for key, value in data.items()
            }
        if isinstance(data, list):
            return [cls._redact(value) for value in data]
        if isinstance(data, tuple):
            return tuple(cls._redact(value) for value in data)
        return data

    @staticmethod
    def _should_redact_key(key: str) -> bool:
        return key in _REDACT_EXACT or key.endswith("_at")

    def serialize(self, data: Any, **kwargs: Any) -> str:
        return super().serialize(self._redact(data), **kwargs)


@pytest.fixture
def snapshot(request: pytest.FixtureRequest) -> SnapshotAssertion:
    return SnapshotAssertion(
        update_snapshots=request.config.option.update_snapshots,
        extension_class=RedactingSnapshotExtension,
        test_location=PyTestLocation(request.node),
        session=request.session.config._syrupy,
    )


@pytest.fixture
def redacting_snapshot_extension() -> type[RedactingSnapshotExtension]:
    return RedactingSnapshotExtension


def pytest_configure(config: pytest.Config) -> None:
    # Ensure marker availability even when pytest rootdir resolves to repository root.
    config.addinivalue_line(
        "markers",
        "redis_integration: Tests that require Docker-backed Redis fault-injection/integration",
    )
    config.addinivalue_line(
        "markers",
        "postgres: Tests that require PostgreSQL behavior or a Postgres test database",
    )
    config.addinivalue_line(
        "markers",
        "contract: Architecture, documentation, and repository invariant-lock tests",
    )
    config.addinivalue_line(
        "markers",
        "prod_kdf: Tests that require production Argon2id password hashing parameters",
    )


def _get_prod_dummy_password_hash() -> str:
    global _PROD_DUMMY_PASSWORD_HASH
    if _PROD_DUMMY_PASSWORD_HASH is None:
        _PROD_DUMMY_PASSWORD_HASH = _PROD_PASSWORD_HASHER.hash(secrets.token_urlsafe(32))
    return _PROD_DUMMY_PASSWORD_HASH


@pytest.fixture(autouse=True)
def _configure_test_password_kdf(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use fast Argon2id in ordinary tests; restore production cost when marked prod_kdf."""
    from app.core import security

    use_prod_kdf = request.node.get_closest_marker("prod_kdf") is not None
    if use_prod_kdf:
        monkeypatch.setattr(security, "password_hasher", _PROD_PASSWORD_HASHER)
        monkeypatch.setattr(security, "DUMMY_PASSWORD_HASH", _get_prod_dummy_password_hash())
    else:
        monkeypatch.setattr(security, "password_hasher", _FAST_TEST_PASSWORD_HASHER)
        monkeypatch.setattr(security, "DUMMY_PASSWORD_HASH", _FAST_TEST_DUMMY_PASSWORD_HASH)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """
    Debug-only thread dump for diagnosing interpreter exit hangs.

    Enable by setting PYTEST_THREAD_DEBUG=1.
    """
    if os.getenv("PYTEST_THREAD_DEBUG") != "1":
        return

    import threading
    import traceback

    non_daemon_threads = [
        t for t in threading.enumerate() if t is not threading.main_thread() and t.is_alive() and not t.daemon
    ]
    if non_daemon_threads:
        print("\nNon-daemon threads still alive at pytest_sessionfinish (will hang interpreter exit):")
        frames = sys._current_frames()
        for t in non_daemon_threads:
            print(f"- {t.name} ident={t.ident}")
            frame = frames.get(t.ident)
            if frame is not None:
                traceback.print_stack(frame)


def _sync_psycopg_dsn(url_str: str, *, database: str | None = None) -> str:
    parsed = make_url(url_str)
    if database is not None:
        parsed = parsed.set(database=database)
    return parsed.set(drivername="postgresql").render_as_string(hide_password=False)


def _run_alembic_upgrade_head(database_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    from app.core.config import get_settings

    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    get_settings.cache_clear()
    try:
        # No ini file: with one, env.py calls logging.config.fileConfig(), which disables every
        # logger that already exists. The app is imported by then, so caplog would see no app logs
        # for the whole Postgres session.
        alembic_cfg = Config()
        alembic_cfg.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
        command.upgrade(alembic_cfg, "head")
    finally:
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url
        get_settings.cache_clear()


def _is_postgres_at_alembic_head(database_url: str) -> bool:
    import psycopg
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    alembic_cfg = Config()
    alembic_cfg.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    heads = set(ScriptDirectory.from_config(alembic_cfg).get_heads())
    if not heads:
        return False
    try:
        with psycopg.connect(_sync_psycopg_dsn(database_url), autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version_num FROM alembic_version")
                current = {row[0] for row in cur.fetchall()}
        return current == heads
    except psycopg.Error:
        return False


def _clone_worker_postgres_db(base_url: str, worker_db: str) -> None:
    import time

    import psycopg
    from psycopg import sql

    base_db = make_url(base_url).database
    if not base_db:
        raise RuntimeError("TEST_DATABASE_URL must include a database name for PostgreSQL xdist isolation")
    admin_dsn = _sync_psycopg_dsn(base_url, database="postgres")
    with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
        with admin_conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(hashtext('riskhub_pytest_xdist_bootstrap'))")
        try:
            if not _is_postgres_at_alembic_head(base_url):
                _run_alembic_upgrade_head(base_url)
            with admin_conn.cursor() as cur:
                cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(worker_db)))
            cloned = False
            for attempt in range(5):
                try:
                    with admin_conn.cursor() as cur:
                        cur.execute(
                            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                                sql.Identifier(worker_db),
                                sql.Identifier(base_db),
                            )
                        )
                    cloned = True
                    break
                except psycopg.errors.ObjectInUse:
                    if attempt < 4:
                        time.sleep(0.25)
            if not cloned:
                with admin_conn.cursor() as cur:
                    cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(worker_db)))
                _run_alembic_upgrade_head(TEST_DATABASE_URL)
        finally:
            with admin_conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(hashtext('riskhub_pytest_xdist_bootstrap'))")


def _drop_worker_postgres_db(base_url: str, worker_db: str) -> None:
    import psycopg
    from psycopg import sql

    admin_dsn = _sync_psycopg_dsn(base_url, database="postgres")
    with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
        with admin_conn.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(worker_db)))


@pytest.fixture(scope="session", autouse=True)
def migrate_postgres_db() -> Generator[None, None, None]:
    """Apply Alembic migrations once per test session (and clone per-worker DB under xdist)."""
    if not _USING_POSTGRES or _POSTGRES_BASE_DATABASE_URL is None:
        yield
        return

    if _POSTGRES_WORKER_DB_NAME is not None:
        _clone_worker_postgres_db(_POSTGRES_BASE_DATABASE_URL, _POSTGRES_WORKER_DB_NAME)
        try:
            yield
        finally:
            _drop_worker_postgres_db(_POSTGRES_BASE_DATABASE_URL, _POSTGRES_WORKER_DB_NAME)
        return

    _run_alembic_upgrade_head(_POSTGRES_BASE_DATABASE_URL)
    yield


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def _dispose_app_engine_at_session_end(migrate_postgres_db: None) -> AsyncGenerator[None, None]:
    """
    Ensure the app-global SQLAlchemy engine is disposed at end-of-session.

    The app constructs an AsyncEngine during app creation and stores it on
    app.state. If any test path causes it to open a SQLite+aiosqlite connection,
    the aiosqlite worker thread can keep the interpreter alive unless the engine
    is disposed.
    """
    yield
    db_engine = getattr(app.state, "db_engine", None)
    if db_engine is not None:
        await db_engine.dispose()


def _configure_sqlite_savepoint_listeners(engine: AsyncEngine, *, enable_foreign_keys: bool = False) -> None:
    """Disable sqlite3 implicit transactions so SAVEPOINT rollbacks cannot leak committed rows."""

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: Any, _connection_record: Any) -> None:
        dbapi_connection.isolation_level = None
        if enable_foreign_keys:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def _on_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def _sqlite_session_engine() -> AsyncGenerator[AsyncEngine | None, None]:
    """Create and initialize one shared in-memory SQLite engine for the pytest session."""
    if _USING_POSTGRES:
        yield None
        return

    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    _configure_sqlite_savepoint_listeners(engine, enable_foreign_keys=_SQLITE_FOREIGN_KEYS_ENABLED)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def _postgres_session_engine(
    migrate_postgres_db: None,
) -> AsyncGenerator[tuple[AsyncEngine, asyncio.AbstractEventLoop] | None, None]:
    """Reuse one pooled AsyncEngine for session-loop PostgreSQL tests."""
    if not _USING_POSTGRES:
        yield None
        return

    engine = create_async_engine(TEST_DATABASE_URL, pool_use_lifo=True)
    loop = asyncio.get_running_loop()
    try:
        yield (engine, loop)
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def _postgres_nullpool_engine(migrate_postgres_db: None) -> Generator[AsyncEngine | None, None, None]:
    """Loop-independent AsyncEngine fallback when tests run on function-scoped event loops."""
    if not _USING_POSTGRES:
        yield None
        return

    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    yield engine


def _resolve_postgres_engine(
    session_bundle: tuple[AsyncEngine, asyncio.AbstractEventLoop] | None,
    nullpool_engine: AsyncEngine | None,
) -> AsyncEngine:
    if session_bundle is not None:
        engine, session_loop = session_bundle
        if asyncio.get_running_loop() is session_loop:
            return engine
    assert nullpool_engine is not None
    return nullpool_engine


async def _truncate_postgres_tables(engine: AsyncEngine) -> None:
    from psycopg import sql

    tables = [sql.Identifier(table.name) for table in Base.metadata.sorted_tables]
    if not tables:
        return
    truncate = sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY CASCADE").format(sql.SQL(", ").join(tables))
    async with engine.begin() as conn:
        await conn.exec_driver_sql(truncate.as_string())


@pytest_asyncio.fixture(scope="function")
async def async_engine(
    _postgres_session_engine: tuple[AsyncEngine, asyncio.AbstractEventLoop] | None,
    _postgres_nullpool_engine: AsyncEngine | None,
) -> AsyncGenerator[AsyncEngine, None]:
    """Provide an isolated AsyncEngine for tests that explicitly manage independent sessions."""
    if _USING_POSTGRES:
        engine = _resolve_postgres_engine(_postgres_session_engine, _postgres_nullpool_engine)
        if _POSTGRES_DIRTY[0]:
            await _truncate_postgres_tables(engine)
        _POSTGRES_DIRTY[0] = True
        try:
            yield engine
        finally:
            _POSTGRES_DIRTY[0] = True
            await engine.dispose()
        return

    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    try:
        yield engine
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.fixture(scope="function")
def _direct_async_engine(request: pytest.FixtureRequest) -> AsyncEngine | None:
    """Resolve ``async_engine`` outside the running event loop only when requested by the test."""
    if "async_engine" in request.fixturenames:
        return request.getfixturevalue("async_engine")
    return None


def _clear_test_caches() -> None:
    from app.services._ict_register_lifecycle import dq_cache

    dq_cache.clear_caches()


@pytest_asyncio.fixture(scope="function")
async def db_session(
    _direct_async_engine: AsyncEngine | None,
    _sqlite_session_engine: AsyncEngine | None,
    _postgres_session_engine: tuple[AsyncEngine, asyncio.AbstractEventLoop] | None,
    _postgres_nullpool_engine: AsyncEngine | None,
) -> AsyncGenerator[AsyncSession, None]:
    """Create a new database session for each test.

    Single-session tests run inside an outer transaction with SAVEPOINT rollback
    against a session-scoped engine. Tests requesting ``async_engine`` directly
    keep isolated SQLite engines or PostgreSQL ``TRUNCATE`` isolation.
    """
    _clear_test_caches()
    try:
        if _direct_async_engine is not None:
            maker = async_sessionmaker(
                _direct_async_engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            async with maker() as session:
                yield session
            return

        if _USING_POSTGRES:
            engine = _resolve_postgres_engine(_postgres_session_engine, _postgres_nullpool_engine)
            if _POSTGRES_DIRTY[0]:
                await _truncate_postgres_tables(engine)
                _POSTGRES_DIRTY[0] = False
            async with engine.connect() as conn:
                outer_tx = await conn.begin()
                session = AsyncSession(
                    bind=conn,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
                try:
                    yield session
                finally:
                    try:
                        await session.close()
                    except BaseException:
                        _POSTGRES_DIRTY[0] = True
                        raise
                    finally:
                        if outer_tx.is_active:
                            try:
                                await outer_tx.rollback()
                            except BaseException:
                                _POSTGRES_DIRTY[0] = True
                                raise
                        else:
                            _POSTGRES_DIRTY[0] = True
            return

        assert _sqlite_session_engine is not None
        async with _sqlite_session_engine.connect() as conn:
            outer_tx = await conn.begin()
            session = AsyncSession(
                bind=conn,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                try:
                    await session.close()
                finally:
                    if outer_tx.is_active:
                        await outer_tx.rollback()
                    raw = await conn.get_raw_connection()
                    driver_conn = getattr(raw, "driver_connection", None)
                    if driver_conn is not None and getattr(driver_conn, "in_transaction", False):
                        await driver_conn.rollback()
    finally:
        _clear_test_caches()


# Entity factories


@pytest_asyncio.fixture
async def test_department(db_session: AsyncSession) -> Department:
    """Create a test department."""
    dept = Department(name="Test Department", code="TEST", description="Test department for testing")
    db_session.add(dept)
    await db_session.commit()
    await db_session.refresh(dept)
    return dept


@pytest_asyncio.fixture
async def seed_risk_types(db_session: AsyncSession):
    """Seed default risk types for API validation."""
    from app.models.risk_type import RiskTypeConfig

    risk_types = [
        RiskTypeConfig(
            code="operational",
            display_name="Operational",
            description="Operational risk",
            color="#3b82f6",
            is_system=True,
            sort_order=1,
        ),
        RiskTypeConfig(
            code="strategic",
            display_name="Strategic",
            description="Strategic risk",
            color="#8b5cf6",
            is_system=True,
            sort_order=2,
        ),
    ]
    for rt in risk_types:
        db_session.add(rt)
    await db_session.commit()
    return risk_types


async def _get_or_create_permission(
    db_session: AsyncSession,
    *,
    resource: str,
    action: str,
    description: str | None = None,
):
    from sqlalchemy import select

    from app.models import Permission

    existing = (
        await db_session.execute(
            select(Permission).where(
                Permission.resource == resource,
                Permission.action == action,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    perm = Permission(resource=resource, action=action, description=description)
    db_session.add(perm)
    await db_session.flush()
    return perm


@pytest_asyncio.fixture
async def test_role(db_session: AsyncSession) -> Role:
    """Legacy wildcard superuser role fixture (backward-compatible)."""
    from app.models import RolePermission

    role = Role(name="admin", display_name="Administrator", description="Admin role for testing")
    db_session.add(role)
    await db_session.commit()  # Commit to get ID

    # Create wildcard permission
    perm = await _get_or_create_permission(
        db_session, resource="*", action="*", description="Super admin access"
    )
    await db_session.commit()

    # Link
    role_perm = RolePermission(role_id=role.id, permission_id=perm.id)
    db_session.add(role_perm)
    await db_session.commit()

    await db_session.refresh(role)
    return role


@pytest_asyncio.fixture
async def test_role_superuser_wildcard(test_role: Role) -> Role:
    """Explicit alias for wildcard superuser role fixture."""
    return test_role


@pytest_asyncio.fixture
async def test_role_platform_admin(db_session: AsyncSession) -> Role:
    """Create a canonical platform-admin role fixture (non-wildcard)."""
    from app.models import RolePermission

    role = Role(name="admin", display_name="Administrator", description="Platform admin role for testing")
    db_session.add(role)
    await db_session.commit()

    permission_specs = [
        ("users", "read", "View users"),
        ("users", "write", "Manage users"),
        ("activity_log", "read", "View activity log"),
        ("departments", "read", "View departments"),
        ("admin", "session.revoke", "Revoke user sessions"),
    ]
    permissions = [
        await _get_or_create_permission(
            db_session, resource=resource, action=action, description=description
        )
        for resource, action, description in permission_specs
    ]
    await db_session.commit()

    for perm in permissions:
        db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db_session.commit()

    await db_session.refresh(role)
    return role


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession, test_department: Department, test_role: Role) -> User:
    """Legacy wildcard superuser test user fixture (backward-compatible)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    user = User(
        name="Test Admin",
        email="admin@test.com",
        department_id=test_department.id,
        role_id=test_role.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(user)
    await db_session.commit()

    # Reload with all relationships
    from app.models import Role, RolePermission

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
            selectinload(User.manager),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_user_superuser_wildcard(test_user: User) -> User:
    """Explicit alias for wildcard superuser test user fixture."""
    return test_user


@pytest_asyncio.fixture
async def test_user_platform_admin(
    db_session: AsyncSession,
    test_department: Department,
    test_role_platform_admin: Role,
) -> User:
    """Create a canonical platform-admin test user fixture."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role as RoleModel
    from app.models import RolePermission

    user = User(
        name="Test Platform Admin",
        email="platform.admin@test.com",
        department_id=test_department.id,
        role_id=test_role_platform_admin.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(user)
    await db_session.commit()

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(RoleModel.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
            selectinload(User.manager),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_role_employee(db_session: AsyncSession) -> Role:
    """Create the canonical seeded employee role."""
    from app.models import RolePermission

    role = Role(name="employee", display_name="Employee", description="Standard employee role")
    db_session.add(role)
    await db_session.commit()

    permission_specs = [
        ("risks", "read", "Read risks"),
        ("controls", "read", "Read controls"),
        ("controls", "execute", "Execute controls"),
        ("vendors", "read", "Read vendors"),
        ("vendor_contracts", "read", "Read vendor contracts"),
        ("processes", "read", "Read ICT Register processes"),
        ("assets", "read", "Read ICT Register assets"),
        ("threats", "read", "Read ICT Register threats"),
        ("departments", "read", "Read departments"),
        ("reports", "read", "Read reports"),
    ]
    permissions = [
        await _get_or_create_permission(
            db_session, resource=resource, action=action, description=description
        )
        for resource, action, description in permission_specs
    ]
    await db_session.commit()

    for p in permissions:
        db_session.add(RolePermission(role_id=role.id, permission_id=p.id))
    await db_session.commit()

    return role


@pytest_asyncio.fixture
async def test_user_employee(db_session: AsyncSession, test_department: Department, test_role_employee: Role) -> User:
    """Create an employee user."""
    user = User(
        name="Test Employee",
        email="employee@test.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add(user)
    await db_session.commit()

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role, RolePermission

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_role_approval_requester(db_session: AsyncSession) -> Role:
    """Create a department-scoped non-privileged user that can initiate approval-bound edits/deletes."""
    from app.models import RolePermission

    role = Role(
        name="approval_requester",
        display_name="Approval Requester",
        description="Department-scoped requester for approval workflow tests",
    )
    db_session.add(role)
    await db_session.commit()

    permission_specs = [
        ("risks", "read", "Read risks"),
        ("risks", "write", "Request risk edits"),
        ("risks", "delete", "Request risk deletions"),
        ("controls", "read", "Read controls"),
        ("controls", "write", "Request control edits"),
        ("controls", "delete", "Request control deletions"),
        ("controls", "execute", "Execute controls"),
        ("vendors", "read", "Read vendors"),
        ("departments", "read", "Read departments"),
        ("reports", "read", "Read reports"),
    ]
    permissions = [
        await _get_or_create_permission(
            db_session, resource=resource, action=action, description=description
        )
        for resource, action, description in permission_specs
    ]
    await db_session.commit()

    for permission in permissions:
        db_session.add(RolePermission(role_id=role.id, permission_id=permission.id))
    await db_session.commit()

    return role


@pytest_asyncio.fixture
async def test_user_approval_requester(
    db_session: AsyncSession,
    test_department: Department,
    test_role_approval_requester: Role,
) -> User:
    """Create a non-privileged approval requester user."""
    user = User(
        name="Test Approval Requester",
        email="approval.requester@test.com",
        department_id=test_department.id,
        role_id=test_role_approval_requester.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add(user)
    await db_session.commit()

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role, RolePermission

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_role_directory_reader(db_session: AsyncSession) -> Role:
    """Create a test-only directory reader role with users:read and no access-view powers."""
    from app.models import RolePermission

    role = Role(name="directory_reader", display_name="Directory Reader", description="Test-only directory reader role")
    db_session.add(role)
    await db_session.commit()

    permission = await _get_or_create_permission(
        db_session, resource="users", action="read", description="Read user directory"
    )
    await db_session.commit()

    db_session.add(RolePermission(role_id=role.id, permission_id=permission.id))
    await db_session.commit()

    return role


@pytest_asyncio.fixture
async def test_user_directory_reader(
    db_session: AsyncSession,
    test_department: Department,
    test_role_directory_reader: Role,
) -> User:
    """Create a department-scoped directory-only reader."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role as RoleModel
    from app.models import RolePermission

    user = User(
        name="Directory Reader",
        email="directory.reader@test.com",
        department_id=test_department.id,
        role_id=test_role_directory_reader.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add(user)
    await db_session.commit()

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(RoleModel.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
            selectinload(User.manager),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_role_risk_manager(db_session: AsyncSession) -> Role:
    """Create a risk manager role."""
    from app.models import RolePermission

    role = Role(name="risk_manager", display_name="Risk Manager", description="Risk Manager role")
    db_session.add(role)
    await db_session.commit()

    perm_specs = [
        ("approvals", "*", "Manage approvals"),
        ("risks", "read", "Read risks"),
        ("users", "read", "View user directory"),
    ]
    perms = [
        await _get_or_create_permission(
            db_session, resource=resource, action=action, description=description
        )
        for resource, action, description in perm_specs
    ]
    await db_session.commit()
    for p in perms:
        await db_session.refresh(p)

    db_session.add_all([RolePermission(role_id=role.id, permission_id=p.id) for p in perms])
    await db_session.commit()

    return role


@pytest_asyncio.fixture
async def test_user_risk_manager(
    db_session: AsyncSession, test_department: Department, test_role_risk_manager: Role
) -> User:
    """Create a risk manager user."""
    user = User(
        name="Test Risk Manager",
        email="rm@test.com",
        department_id=test_department.id,
        role_id=test_role_risk_manager.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(user)
    await db_session.commit()

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role, RolePermission

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_role_cro(db_session: AsyncSession) -> Role:
    """Create a CRO role."""
    from app.models import RolePermission

    role = Role(name="cro", display_name="CRO", description="CRO role")
    db_session.add(role)
    await db_session.commit()

    # CRO has full wildcard access like admin
    perm = await _get_or_create_permission(
        db_session, resource="*", action="*", description="Full access"
    )
    await db_session.commit()

    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db_session.commit()

    return role


@pytest_asyncio.fixture
async def test_user_cro(db_session: AsyncSession, test_department: Department, test_role_cro: Role) -> User:
    """Create a CRO user."""
    user = User(
        name="Test CRO",
        email="cro@test.com",
        department_id=test_department.id,
        role_id=test_role_cro.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(user)
    await db_session.commit()

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role, RolePermission

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_role_department_head(db_session: AsyncSession) -> Role:
    """Create a department head role."""
    role = Role(name="department_head", display_name="Department Head", description="Department head role")
    db_session.add(role)
    await db_session.commit()
    # Dashboard and committee endpoints require risks:read.
    from app.models import RolePermission

    perm = await _get_or_create_permission(
        db_session, resource="risks", action="read", description="Read risks"
    )
    await db_session.commit()
    await db_session.refresh(perm)
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db_session.commit()
    return role


@pytest_asyncio.fixture
async def test_user_department_head(
    db_session: AsyncSession,
    test_department: Department,
    test_role_department_head: Role,
) -> User:
    """Create a department head user."""
    user = User(
        name="Test Department Head",
        email="depthead@test.com",
        department_id=test_department.id,
        role_id=test_role_department_head.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add(user)
    await db_session.commit()

    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models import Role, RolePermission

    result = await db_session.execute(
        select(User)
        .options(
            selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
            selectinload(User.department),
        )
        .where(User.id == user.id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def test_risk(db_session: AsyncSession, test_department: Department, test_user_cro: User) -> Risk:
    """Create a test risk."""
    risk = Risk(
        risk_id_code="R-TEST-001",
        name="Test Risk",
        process="Test Process",
        description="Test Risk Description",
        category="Test Category",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=3,
        gross_impact=3,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.commit()
    await db_session.refresh(risk)
    return risk


_DEFAULT_MOCK_AUTH_SETTINGS_CACHE: dict[tuple[tuple[str, str], ...], Any] = {}


def _get_default_mock_auth_settings() -> Any:
    """Return an isolated copy of Settings(mock_auth_enabled=True, debug=True) without re-parsing .env."""
    from app.core.config import Settings

    env_key = tuple(sorted(os.environ.items()))
    cached = _DEFAULT_MOCK_AUTH_SETTINGS_CACHE.get(env_key)
    if cached is None:
        cached = Settings(mock_auth_enabled=True, debug=True)
        if len(_DEFAULT_MOCK_AUTH_SETTINGS_CACHE) >= 32:
            _DEFAULT_MOCK_AUTH_SETTINGS_CACHE.clear()
        _DEFAULT_MOCK_AUTH_SETTINGS_CACHE[env_key] = cached
    return cached.model_copy(deep=True)


@pytest_asyncio.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create an unauthenticated async test client."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest.fixture
def state_patch() -> Generator[StatePatch, None, None]:
    """Patch Starlette ``State`` (``app.state``); use instead of ``monkeypatch.setattr``.

    See ``_app_state_test_support`` for why monkeypatch cannot restore ``State``.
    """
    patch = StatePatch()
    yield patch
    patch.undo()


@pytest.fixture
def client_factory(db_session: AsyncSession):
    """Create async clients while centralizing app dependency overrides."""
    from app.api import deps
    from app.core import security
    from app.core.config import Settings, get_settings

    SettingsProvider = Settings | Callable[[], Settings] | None
    DbProvider = Callable[[], AsyncIterator[Any]] | None

    @asynccontextmanager
    async def _client_factory(
        *,
        user: User | None = None,
        current_user: User | None = None,
        settings: SettingsProvider = None,
        headers: dict[str, str] | None = None,
        db_override: DbProvider = None,
        raise_app_exceptions: bool = True,
    ) -> AsyncIterator[AsyncClient]:
        def override_settings() -> Settings:
            if callable(settings):
                return settings()
            return settings or _get_default_mock_auth_settings()

        async def override_get_db() -> AsyncIterator[Any]:
            if db_override is not None:
                async for session in db_override():
                    yield session
                return
            yield db_session

        previous_overrides = dict(app.dependency_overrides)
        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_settings] = override_settings

        if current_user is not None:

            async def override_get_current_user() -> User:
                return current_user

            app.dependency_overrides[deps.get_current_user] = override_get_current_user
            app.dependency_overrides[security.get_current_user] = override_get_current_user

        client_headers = dict(headers or {})
        if user is not None:
            client_headers.setdefault("X-Mock-User-Id", str(user.id))

        transport = ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
        try:
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                headers=client_headers or None,
            ) as ac:
                yield ac
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)

    return _client_factory


@pytest_asyncio.fixture(scope="function")
async def auth_client(db_session: AsyncSession, test_user: User) -> AsyncGenerator[AsyncClient, None]:
    """Create authenticated client using legacy wildcard superuser fixture."""
    from app.api import deps
    from app.core import security

    async def override_get_db():
        yield db_session

    # IMPORTANT: Dependencies must be async if they perform DB operations or are used in async contexts
    async def override_get_current_user():
        return test_user

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[deps.get_current_user] = override_get_current_user
    app.dependency_overrides[security.get_current_user] = override_get_current_user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def auth_client_superuser(
    db_session: AsyncSession,
    test_user_superuser_wildcard: User,
) -> AsyncGenerator[AsyncClient, None]:
    """Explicit wildcard-superuser auth client fixture."""
    from app.api import deps
    from app.core import security

    async def override_get_db():
        yield db_session

    async def override_get_current_user():
        return test_user_superuser_wildcard

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[deps.get_current_user] = override_get_current_user
    app.dependency_overrides[security.get_current_user] = override_get_current_user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def client_platform_admin(
    db_session: AsyncSession,
    test_user_platform_admin: User,
) -> AsyncGenerator[AsyncClient, None]:
    """Client for canonical platform admin role using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_platform_admin.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def client_employee(db_session: AsyncSession, test_user_employee: User) -> AsyncGenerator[AsyncClient, None]:
    """Client for employee user using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_employee.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def client_approval_requester(
    db_session: AsyncSession,
    test_user_approval_requester: User,
) -> AsyncGenerator[AsyncClient, None]:
    """Client for non-privileged approval-request workflow tests using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_approval_requester.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def client_risk_manager(
    db_session: AsyncSession, test_user_risk_manager: User
) -> AsyncGenerator[AsyncClient, None]:
    """Client for risk manager user using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_risk_manager.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def client_directory_reader(
    db_session: AsyncSession,
    test_user_directory_reader: User,
) -> AsyncGenerator[AsyncClient, None]:
    """Client for the test-only directory reader using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_directory_reader.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers(test_user: User) -> dict:
    """Convenience headers for mock-authenticated requests using the default test user."""
    return {"X-Mock-User-Id": str(test_user.id)}


@pytest_asyncio.fixture(scope="function")
async def client_cro(db_session: AsyncSession, test_user_cro: User) -> AsyncGenerator[AsyncClient, None]:
    """Client for CRO user using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_cro.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def client_department_head(
    db_session: AsyncSession,
    test_user_department_head: User,
) -> AsyncGenerator[AsyncClient, None]:
    """Client for department head user using header-based mock auth."""
    from app.core.config import get_settings

    def override_settings():
        return _get_default_mock_auth_settings()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_settings

    transport = ASGITransport(app=app)
    headers = {"X-Mock-User-Id": str(test_user_department_head.id)}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as ac:
        yield ac

    app.dependency_overrides.clear()


# Native fixtures are inert unless explicitly requested by a test.
pytest_plugins = ["tests.backend.pytest._local_identity_fixtures"]
