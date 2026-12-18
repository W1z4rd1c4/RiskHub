from contextlib import suppress

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

SCHEDULER_LOCK_CLASS_ID = 424242
SCHEDULER_LOCK_OBJECT_ID = 1


class SchedulerLockProvider:
    """Scheduler ownership abstraction."""

    provider_name = "noop"

    def __init__(self) -> None:
        self.lock_acquired = False

    async def acquire(self) -> bool:
        self.lock_acquired = True
        return True

    async def verify_ownership(self) -> bool:
        return self.lock_acquired

    async def release(self) -> None:
        self.lock_acquired = False


class PostgresAdvisoryLockProvider(SchedulerLockProvider):
    """Holds a Postgres advisory lock on a dedicated connection for scheduler ownership."""

    provider_name = "postgres_advisory_lock"

    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__()
        self._engine = engine
        self._connection: AsyncConnection | None = None

    async def _end_connection_transaction(self, connection: AsyncConnection) -> None:
        if connection.in_transaction():
            await connection.commit()

    async def _close_invalidated_connection(self, connection: AsyncConnection) -> None:
        try:
            with suppress(Exception):
                await connection.invalidate()
        finally:
            with suppress(Exception):
                await connection.close()

    async def _discard_connection(self, *, invalidate: bool = True) -> None:
        connection = self._connection
        self._connection = None
        self.lock_acquired = False
        if connection is not None:
            if invalidate:
                await self._close_invalidated_connection(connection)
            else:
                with suppress(Exception):
                    await connection.close()

    async def acquire(self) -> bool:
        if self._connection is not None:
            return self.lock_acquired

        connection = await self._engine.connect()
        try:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            acquired = bool(
                (
                    await connection.execute(
                        text("SELECT pg_try_advisory_lock(:class_id, :object_id)"),
                        {"class_id": SCHEDULER_LOCK_CLASS_ID, "object_id": SCHEDULER_LOCK_OBJECT_ID},
                    )
                ).scalar()
            )
            await self._end_connection_transaction(connection)
        except BaseException:
            self.lock_acquired = False
            await self._close_invalidated_connection(connection)
            raise

        if acquired:
            self._connection = connection
            self.lock_acquired = True
            return True

        await connection.close()
        self.lock_acquired = False
        return False

    async def verify_ownership(self) -> bool:
        if not self.lock_acquired or self._connection is None:
            self.lock_acquired = False
            return False

        try:
            still_owned = bool(
                (
                    await self._connection.execute(
                        text(
                            "SELECT EXISTS ("
                            "SELECT 1 FROM pg_locks "
                            "WHERE locktype = 'advisory' "
                            "AND pid = pg_backend_pid() "
                            "AND classid = CAST(CAST(:class_id AS int4) AS oid) "
                            "AND objid = CAST(CAST(:object_id AS int4) AS oid) "
                            "AND objsubid = 2 "
                            "AND granted"
                            ")"
                        ),
                        {"class_id": SCHEDULER_LOCK_CLASS_ID, "object_id": SCHEDULER_LOCK_OBJECT_ID},
                    )
                ).scalar()
            )
            await self._end_connection_transaction(self._connection)
        except Exception:
            await self._discard_connection()
            return False
        except BaseException:
            await self._discard_connection()
            raise

        if not still_owned:
            await self._discard_connection()
            return False
        return True

    async def release(self) -> None:
        if self._connection is None:
            self.lock_acquired = False
            return

        unlocked = False
        try:
            unlock_result = bool(
                (
                    await self._connection.execute(
                        text("SELECT pg_advisory_unlock(:class_id, :object_id)"),
                        {"class_id": SCHEDULER_LOCK_CLASS_ID, "object_id": SCHEDULER_LOCK_OBJECT_ID},
                    )
                ).scalar()
            )
            await self._end_connection_transaction(self._connection)
            unlocked = unlock_result
        finally:
            await self._discard_connection(invalidate=not unlocked)
