"""PostgreSQL DDL for the disposable restore, network and browser test databases."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import asyncpg


def _check_name(name: str) -> None:
    # PostgreSQL truncates identifiers past 63 bytes. Reject them before a
    # create or a forced cleanup can affect a different run's database.
    if len(name) > 63 or not re.fullmatch(
        r"riskhub_restore_drill_[0-9a-f]{32}"
        r"|[A-Za-z0-9_-]+_negnet_(?:required|optional)_[0-9a-f]{8}(?:_verify|_restore)?"
        r"|riskhub_native_e2e_[a-z0-9_]+",
        name,
    ):
        raise ValueError("Expected a disposable RiskHub test database name of at most 63 bytes")


async def create_database(admin: asyncpg.Connection, name: str) -> None:
    _check_name(name)
    # Database identifiers cannot be bind parameters in DDL. Bind the name
    # as a value and let PostgreSQL quote it with its identifier formatter.
    statement = await admin.fetchval("SELECT format('CREATE DATABASE %I', $1::text)", name)
    await admin.execute(statement)


async def drop_database(admin: asyncpg.Connection, name: str, *, missing_ok: bool = False) -> None:
    _check_name(name)
    if missing_ok:
        statement = await admin.fetchval("SELECT format('DROP DATABASE IF EXISTS %I WITH (FORCE)', $1::text)", name)
    else:
        statement = await admin.fetchval("SELECT format('DROP DATABASE %I WITH (FORCE)', $1::text)", name)
    await admin.execute(statement)
