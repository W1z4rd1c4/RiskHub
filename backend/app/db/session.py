from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    url = make_url(settings.database_url)
    backend_name = url.get_backend_name()
    driver_name = url.get_driver_name()

    engine_kwargs: dict[str, Any] = {
        "echo": (
            settings.e2e_sqlalchemy_echo
            if settings.debug
            and settings.mock_auth_enabled
            and settings.auth_mode == "hybrid_dev"
            and settings.e2e_sqlalchemy_echo is not None
            else settings.debug
        ),
        "future": True,
        "pool_pre_ping": True,
        "pool_recycle": 1800,
    }

    if backend_name != "sqlite":
        engine_kwargs["pool_size"] = settings.pool_size
        engine_kwargs["max_overflow"] = settings.max_overflow
        engine_kwargs["pool_timeout"] = settings.pool_timeout_seconds

    if backend_name == "postgresql" and driver_name == "asyncpg":
        engine_kwargs["connect_args"] = {
            "command_timeout": settings.command_timeout_seconds,
            "server_settings": {
                "statement_timeout": str(settings.statement_timeout_ms),
                "lock_timeout": str(settings.lock_timeout_ms),
                "idle_in_transaction_session_timeout": str(settings.idle_in_transaction_session_timeout_ms),
            },
        }

    return create_async_engine(settings.database_url, **engine_kwargs)


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


def init_app_db(app: FastAPI, settings: Settings) -> None:
    engine = create_engine(settings)
    sessionmaker = create_sessionmaker(engine)
    app.state.db_engine = engine
    app.state.db_sessionmaker = sessionmaker


@asynccontextmanager
async def session_context(settings: Settings) -> AsyncGenerator[AsyncSession, None]:
    engine = create_engine(settings)
    sessionmaker = create_sessionmaker(engine)
    try:
        async with sessionmaker() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
    finally:
        await engine.dispose()


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """Dependency for getting async database session."""
    sessionmaker = getattr(request.app.state, "db_sessionmaker", None)
    if sessionmaker is None:
        raise RuntimeError("Database not initialized; call init_app_db() during app creation.")

    async with sessionmaker() as session:
        try:
            yield session
            # Note: No auto-commit here. Endpoints must explicitly commit changes.
        except Exception:
            await session.rollback()
            raise
