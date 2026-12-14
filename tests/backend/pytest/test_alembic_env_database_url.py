"""The Alembic environment must hand the configured database URL to its engine intact.

Operators percent-encode reserved characters in the database password (for example
``p%40ss`` for ``p@ss``). Alembic's ``Config`` stores main options through
``ConfigParser``, which treats ``%`` as interpolation syntax, so routing the URL
through ``set_main_option`` broke ``alembic upgrade head`` for such passwords.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import URL

from app.core.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"

# Password "p@ss%w:rd/1" percent-encoded the way docs/deployment tells operators to.
ENCODED_PASSWORD_URL = "postgresql+asyncpg://riskhub_app:p%40ss%25w%3Ard%2F1@db.internal:5432/riskhub"


class _EngineReached(Exception):
    def __init__(self, url: URL) -> None:
        super().__init__("engine creation intercepted")
        self.url = url


def _capture_engine_url(url: str | URL, **_kwargs: object) -> None:
    raise _EngineReached(sqlalchemy.engine.make_url(url))


@pytest.fixture
def online_migration_config(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
    monkeypatch.setenv("DATABASE_URL", ENCODED_PASSWORD_URL)
    monkeypatch.delenv("DATABASE_URL_FILE", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(sqlalchemy, "create_engine", _capture_engine_url)
    # No ini file: keeps env.py from calling logging.fileConfig() inside the test session.
    config = Config()
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    yield config
    get_settings.cache_clear()


def test_percent_encoded_password_reaches_migration_engine_intact(online_migration_config: Config) -> None:
    with pytest.raises(_EngineReached) as reached:
        command.upgrade(online_migration_config, "head")

    url = reached.value.url
    assert url.drivername == "postgresql+psycopg2"
    assert url.username == "riskhub_app"
    assert url.password == "p@ss%w:rd/1"
    assert (url.host, url.port, url.database) == ("db.internal", 5432, "riskhub")
