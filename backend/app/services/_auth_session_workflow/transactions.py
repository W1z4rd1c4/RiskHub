from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.transaction_boundary import commit_service_boundary


class AuthCommitSession(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


def _is_savepoint_joined_session(db: object) -> bool:
    sync_session = getattr(db, "sync_session", None)
    return getattr(sync_session, "join_transaction_mode", None) == "create_savepoint"


async def commit_auth_transaction(db: AuthCommitSession, *, boundary: str) -> None:
    """Commit an auth/session transaction boundary and rollback if commit fails."""
    await commit_service_boundary(db, boundary=f"auth.{boundary}")


async def release_clean_read_transaction(db: AsyncSession, *, boundary: str = "read_release") -> None:
    """Release a clean read-only transaction before slow CPU/network work.

    Commits rather than rolling back so already-loaded ORM objects are not expired
    when ``expire_on_commit=False``, and skips savepoint-joined test sessions where
    an outer test transaction owns the database connection.
    """
    if (
        not _is_savepoint_joined_session(db)
        and db.in_transaction()
        and not db.in_nested_transaction()
        and not db.new
        and not db.dirty
        and not db.deleted
    ):
        await commit_auth_transaction(db, boundary=boundary)
