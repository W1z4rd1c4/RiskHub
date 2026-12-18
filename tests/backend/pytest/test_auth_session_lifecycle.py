from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.api import deps
from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.db.session import create_engine
from app.main import create_app
from app.models import User


class _UserResult:
    def __init__(self, user: User) -> None:
        self._user = user

    def scalar_one_or_none(self) -> User:
        return self._user


class _AuthSession:
    def __init__(self, user: User) -> None:
        self.user = user
        self.execute = AsyncMock(return_value=_UserResult(user))
        self.commit = AsyncMock()

    def add(self, value: object) -> None:
        assert value is self.user


@pytest.mark.parametrize(
    ("environment", "settings", "expected_echo"),
    [
        (
            {"SQLALCHEMY_ECHO": "true"},
            {"debug": False, "mock_auth_enabled": False, "auth_mode": "password"},
            False,
        ),
        (
            {"SQLALCHEMY_ECHO": "false"},
            {"debug": True, "mock_auth_enabled": False, "auth_mode": "hybrid_dev"},
            True,
        ),
        (
            {"E2E_SQLALCHEMY_ECHO": "false"},
            {"debug": True, "mock_auth_enabled": True, "auth_mode": "hybrid_dev"},
            False,
        ),
    ],
)
@pytest.mark.asyncio
async def test_statement_echo_override_is_scoped_to_canonical_e2e_runtime(
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    settings: dict[str, object],
    expected_echo: bool,
) -> None:
    monkeypatch.delenv("SQLALCHEMY_ECHO", raising=False)
    monkeypatch.delenv("E2E_SQLALCHEMY_ECHO", raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    engine = create_engine(Settings(**settings))  # type: ignore[arg-type]
    try:
        assert engine.echo is expected_echo
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stale_last_active_write_releases_the_auth_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    user = User(
        id=7,
        email="active@example.com",
        hashed_password="hash",
        name="Active User",
        role_id=1,
        is_active=True,
        token_version=0,
        last_active_at=utc_now() - timedelta(minutes=2),
    )
    db = _AuthSession(user)
    monkeypatch.setattr(
        deps,
        "decode_access_token",
        lambda _token, *, settings: {"user_id": user.id, "token_version": user.token_version},
    )

    resolved = await deps._resolve_bearer_user(
        db=db,  # type: ignore[arg-type]
        settings=Settings(),
        token="valid-token",
        update_last_active=True,
        optional=False,
    )

    assert resolved is user
    db.commit.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_debug_runtime_can_disable_statement_echo_without_disabling_mock_auth(
    monkeypatch: pytest.MonkeyPatch,
    client_factory,
    test_user: User,
) -> None:
    monkeypatch.setenv("E2E_SQLALCHEMY_ECHO", "false")
    settings = Settings(debug=True, mock_auth_enabled=True, auth_mode="hybrid_dev")
    runtime_app = create_app(settings)

    try:
        assert runtime_app.state.db_engine.echo is False
        async with client_factory(user=test_user, settings=settings) as client:
            response = await client.get("/api/v1/users/me/shell-summary")
        assert response.status_code == 200
    finally:
        await runtime_app.state.db_engine.dispose()

    monkeypatch.delenv("E2E_SQLALCHEMY_ECHO")
    default_app = create_app(
        Settings(debug=True, mock_auth_enabled=True, auth_mode="hybrid_dev")
    )
    try:
        assert default_app.state.db_engine.echo is True
    finally:
        await default_app.state.db_engine.dispose()


@pytest.mark.asyncio
async def test_load_auth_user_uses_two_queries_and_preserves_manager_scope_fallback(
    async_engine,
    db_session,
    test_user,
    test_user_employee,
    test_department,
) -> None:
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.core.permissions import get_effective_permissions, get_user_department_ids
    from app.models.user import AccessScope

    test_user_employee.manager_id = test_user.id
    await db_session.commit()

    session_maker = async_sessionmaker(async_engine, expire_on_commit=False)
    queries: list[str] = []

    def _capture(_conn, clauseelement, _multiparams, _params, _execution_options):
        queries.append(str(clauseelement))

    async with session_maker() as fresh_db:
        event.listen(async_engine.sync_engine, "before_execute", _capture)
        try:
            loaded = await deps._load_auth_user(fresh_db, test_user_employee.id)
        finally:
            event.remove(async_engine.sync_engine, "before_execute", _capture)

    assert loaded is not None
    assert len(queries) == 2
    assert loaded.role is not None
    assert loaded.department is not None
    assert get_effective_permissions(loaded)

    # Rare AccessScope.MANAGER without direct department_id still hydrates manager safely.
    test_user_employee.access_scope = AccessScope.MANAGER
    test_user_employee.department_id = None
    await db_session.commit()

    async with session_maker() as fresh_db:
        loaded_manager_scoped = await deps._load_auth_user(fresh_db, test_user_employee.id)
        assert loaded_manager_scoped is not None
        assert get_user_department_ids(loaded_manager_scoped) == [test_department.id]


@pytest.mark.asyncio
async def test_validate_native_session_uses_single_live_sql_query(
    native_context,
    async_engine,
    db_session,
    test_user_employee,
) -> None:
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.core.local_session import LocalSessionContext
    from app.models import InstallationIdentity, LocalAuthFactor
    from app.services._local_auth.sessions import validate_native_session

    now = utc_now()
    test_user_employee.local_enrollment_state = "enrolled"
    test_user_employee.local_email_verified_at = now
    test_user_employee.hashed_password = "stub-password-hash"
    binding = await db_session.get(InstallationIdentity, 1)
    assert binding is not None
    generation = "a" * 32
    factor = LocalAuthFactor(
        user_id=test_user_employee.id,
        generation=generation,
        key_id="v1",
        encrypted_seed="enc-seed",
        confirmed_at=now,
    )
    db_session.add(factor)
    await db_session.commit()

    payload = {
        **LocalSessionContext.completed(
            factor_generation=generation,
            installation_id=binding.installation_id,
        ).claims(),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
    }

    session_maker = async_sessionmaker(async_engine, expire_on_commit=False)
    queries: list[str] = []

    def _capture(_conn, clauseelement, _multiparams, _params, _execution_options):
        queries.append(str(clauseelement))

    async with session_maker() as fresh_db:
        loaded_user = await deps._load_auth_user(fresh_db, test_user_employee.id)
        assert loaded_user is not None
        queries.clear()
        event.listen(async_engine.sync_engine, "before_execute", _capture)
        try:
            ctx = await validate_native_session(
                fresh_db,
                settings=native_context,
                user=loaded_user,
                payload=payload,
            )
        finally:
            event.remove(async_engine.sync_engine, "before_execute", _capture)

    assert ctx.installation_id == binding.installation_id
    assert len(queries) == 1
