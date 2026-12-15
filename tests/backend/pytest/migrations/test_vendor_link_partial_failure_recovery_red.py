"""RED Phase 4: a midway upgrade failure must roll back fully."""

from unittest.mock import patch

import pytest
from alembic import op
from sqlalchemy import text

from tests.backend.pytest.migrations.conftest import run_vendor_migration_upgrade

pytestmark = [pytest.mark.contract, pytest.mark.postgres]


@pytest.mark.asyncio
async def test_failure_midway_rolls_back_to_pre_upgrade(postgres_engine_pre_migration) -> None:
    original_create_fk = op.create_foreign_key
    calls = []

    def patched_create_fk(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 2:
            raise RuntimeError("synthetic mid-upgrade failure")
        return original_create_fk(*args, **kwargs)

    # Let the exception reach begin() so PostgreSQL rolls back both DDL statements.
    with patch.object(op, "create_foreign_key", side_effect=patched_create_fk):
        with pytest.raises(RuntimeError, match="synthetic"):
            async with postgres_engine_pre_migration.begin() as conn:
                await conn.run_sync(run_vendor_migration_upgrade)
    assert calls == ["fk_vendor_risk_links_vendor_id_vendors", "fk_vendor_risk_links_risk_id_risks"]

    async with postgres_engine_pre_migration.connect() as conn:
        col = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='vendors' AND column_name='status'"
            )
        )
        assert col.first() is not None, "Partial failure left vendors.status dropped"

        delcode = await conn.execute(
            text(
                "SELECT confdeltype FROM pg_constraint "
                "WHERE conname='fk_vendor_risk_links_vendor_id_vendors'"
            )
        )
        row = delcode.first()
        assert row is not None, "FK was dropped without rebuild - partial state"
        assert row[0] != "c", "CASCADE applied despite mid-upgrade failure"
