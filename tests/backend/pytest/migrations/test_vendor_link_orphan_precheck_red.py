"""RED Phase 4: before applying the migration, run an FK-orphan precheck.

The orphan fixture uses session_replication_role when the test role is a
superuser. Non-superuser lanes temporarily drop the vendor FK in the same
transaction as the orphan insert and precheck so PostgreSQL FK enforcement does
not own the expected failure.
"""

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from tests.backend.pytest.migrations.conftest import load_vendor_migration

pytestmark = [pytest.mark.contract, pytest.mark.postgres]


async def _vendor_id_fk_name(conn) -> str | None:
    return await conn.scalar(
        text(
            """
            SELECT c.conname
            FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
            WHERE c.contype = 'f'
              AND c.conrelid = to_regclass('vendor_risk_links')
              AND c.confrelid = to_regclass('vendors')
              AND a.attname = 'vendor_id'
            LIMIT 1
            """
        )
    )


async def _insert_orphan_vendor_link(conn) -> None:
    # A fresh historical schema has no risks and cannot be seeded with today's ORM.
    # Keep one valid risk and the intentionally invalid vendor link in this rollback.
    await conn.execute(
        text(
            "INSERT INTO risks (id, risk_id_code, name, process, risk_type, description, "
            "gross_probability, gross_impact, gross_score, net_probability, net_impact, net_score, "
            "status, is_priority) VALUES (-1, 'MIG-TEST', 'Migration', 'Test', 'Operational', "
            "'Migration fixture', 1, 1, 1, 1, 1, 1, 'open', false)"
        )
    )
    insert_sql = text(
        "INSERT INTO vendor_risk_links (id, vendor_id, risk_id, created_at) "
        "VALUES (-1, 99999, -1, now())"
    )
    fk_name = await _vendor_id_fk_name(conn)
    if fk_name is not None:

        def drop_fixture_constraint(sync_connection):
            operations = Operations(MigrationContext.configure(sync_connection))
            operations.drop_constraint(fk_name, "vendor_risk_links", type_="foreignkey")

        await conn.run_sync(drop_fixture_constraint)
    await conn.execute(insert_sql)


@pytest.mark.asyncio
async def test_precheck_reports_orphans_before_migration(postgres_engine_pre_migration) -> None:
    check_no_link_orphans = load_vendor_migration().check_no_link_orphans

    async with postgres_engine_pre_migration.connect() as conn:
        transaction = await conn.begin()
        try:
            await _insert_orphan_vendor_link(conn)
            with pytest.raises(ValueError, match="orphan"):
                await conn.run_sync(lambda sync: check_no_link_orphans(sync))
        finally:
            await transaction.rollback()

    async with postgres_engine_pre_migration.connect() as conn:
        assert await conn.scalar(text("SELECT COUNT(*) FROM vendor_risk_links WHERE id = -1")) == 0
        assert await conn.scalar(text("SELECT COUNT(*) FROM risks WHERE id = -1")) == 0
