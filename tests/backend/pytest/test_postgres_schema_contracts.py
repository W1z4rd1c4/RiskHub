from __future__ import annotations

import pytest
from sqlalchemy import bindparam, text


def _require_postgres(db_session) -> None:  # type: ignore[no-untyped-def]
    if db_session.bind.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL schema introspection")


async def _schema_types(db_session, columns: list[tuple[str, str]]) -> dict[tuple[str, str], str]:  # type: ignore[no-untyped-def]
    result = await db_session.execute(
        text(
            """
            SELECT
                c.relname AS table_name,
                a.attname AS column_name,
                format_type(a.atttypid, a.atttypmod) AS type_name
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE
                c.relkind = 'r'
                AND n.nspname = current_schema()
                AND a.attnum > 0
                AND NOT a.attisdropped
                AND (c.relname, a.attname) IN :pairs
            """
        ).bindparams(bindparam("pairs", expanding=True)),
        {"pairs": columns},
    )

    return {(row.table_name, row.column_name): row.type_name for row in result.fetchall()}


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_partial_approval_index_contract(db_session) -> None:  # type: ignore[no-untyped-def]
    _require_postgres(db_session)

    result = await db_session.execute(
        text(
            """
            SELECT indexdef
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND tablename = 'approval_requests'
              AND indexname = 'ux_approval_pending'
            """
        )
    )
    row = result.one_or_none()

    assert row is not None, "ux_approval_pending index must exist in Postgres"

    indexdef = row.indexdef.lower()
    assert "unique" in indexdef
    assert "pending" in indexdef
    assert "pending_privileged" in indexdef


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_department_manager_index_contract(db_session) -> None:  # type: ignore[no-untyped-def]
    _require_postgres(db_session)

    result = await db_session.execute(
        text(
            """
            SELECT indexdef
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND tablename = 'departments'
              AND indexname = 'ix_departments_manager_id'
            """
        )
    )
    row = result.one_or_none()

    assert row is not None, "ix_departments_manager_id index must exist in Postgres"
    assert "(manager_id)" in row.indexdef.lower()


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_timestamp_columns_remain_timestamptz(db_session) -> None:  # type: ignore[no-untyped-def]
    _require_postgres(db_session)

    expected = {
        ("approval_requests", "created_at"): "timestamp with time zone",
        ("app_outbox_events", "available_at"): "timestamp with time zone",
        ("control_executions", "executed_at"): "timestamp with time zone",
    }

    actual = await _schema_types(db_session, list(expected))
    assert actual == expected


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_json_contracts_do_not_drift_to_text(db_session) -> None:  # type: ignore[no-untyped-def]
    _require_postgres(db_session)

    expected = {
        ("approval_requests", "pending_changes"): "json",
        ("activity_logs", "changes"): "json",
        ("app_outbox_events", "payload"): "json",
    }

    actual = await _schema_types(db_session, list(expected))
    assert actual == expected


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_schema_constraints_and_performance_indexes_contract(db_session) -> None:
    _require_postgres(db_session)

    expected_indexes = {
        ("quarterly_metric_snapshots", "ux_quarterly_snapshot_global_quarter"),
        ("issue_links", "ux_issue_links_issue_risk"),
        ("issue_links", "ux_issue_links_issue_control"),
        ("issue_links", "ux_issue_links_issue_kri"),
        ("issue_links", "ux_issue_links_issue_execution"),
        ("issue_links", "ux_issue_links_issue_vendor"),
        ("users", "ix_users_department_id"),
        ("users", "ix_users_role_id"),
        ("users", "ix_users_manager_id"),
        ("approval_requests", "ix_approval_requests_primary_approver_pending"),
        ("control_executions", "ix_control_executions_control_executed_id"),
        ("notifications", "ix_notifications_user_unread_created"),
        ("refresh_tokens", "ix_refresh_tokens_user_active_expires"),
        ("app_outbox_events", "ix_app_outbox_events_pending_created"),
        ("local_auth_deliveries", "ix_local_auth_deliveries_ciphertext_expires"),
        ("governed_mutation_proposals", "ix_governed_mutation_proposals_requested_by_id"),
    }
    dropped_indexes = {
        ("quarterly_metric_snapshots", "ix_quarterly_metric_snapshots_id"),
        ("issue_remediation_plans", "ix_issue_remediation_owner"),
        ("issue_remediation_plans", "ix_issue_remediation_plans_issue_id"),
        ("kri_value_history", "ix_kri_value_history_kri_period_end"),
    }
    idx_result = await db_session.execute(
        text(
            """
            SELECT tablename, indexname
            FROM pg_indexes
            WHERE schemaname = current_schema()
            """
        )
    )
    present_indexes = {(row.tablename, row.indexname) for row in idx_result.fetchall()}
    assert expected_indexes <= present_indexes
    assert dropped_indexes.isdisjoint(present_indexes)

    expected_constraints = {
        ("quarterly_metric_snapshots", "fk_quarterly_metric_snapshots_department_id_departments"),
        ("quarterly_metric_snapshots", "fk_quarterly_metric_snapshots_captured_by_user_id_users"),
        ("permissions", "uq_permissions_resource_action"),
        ("role_permissions", "uq_role_permissions_role_permission"),
        ("asset_asset_links", "ck_asset_asset_links_no_self_link"),
        ("controls", "ck_controls_frequency_allowed_values"),
    }
    con_result = await db_session.execute(
        text(
            """
            SELECT c.relname AS table_name, con.conname AS constraint_name
            FROM pg_constraint con
            JOIN pg_class c ON c.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
            """
        )
    )
    present_constraints = {(row.table_name, row.constraint_name) for row in con_result.fetchall()}
    assert expected_constraints <= present_constraints

    action_types = await _schema_types(db_session, [("activity_logs", "action")])
    assert action_types == {("activity_logs", "action"): "character varying(64)"}


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_quarterly_snapshot_department_fk_cascades_without_global_collision(
    db_session,
) -> None:
    _require_postgres(db_session)

    fk_result = await db_session.execute(
        text(
            """
            SELECT con.conname AS constraint_name, con.confdeltype::text AS delete_rule
            FROM pg_constraint con
            JOIN pg_class c ON c.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
              AND c.relname = 'quarterly_metric_snapshots'
              AND con.contype = 'f'
            """
        )
    )
    delete_rules = {row.constraint_name: row.delete_rule for row in fk_result.fetchall()}
    assert delete_rules["fk_quarterly_metric_snapshots_department_id_departments"] == "c"
    assert delete_rules["fk_quarterly_metric_snapshots_captured_by_user_id_users"] == "n"

    from sqlalchemy import delete, select

    from app.models.department import Department
    from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot, SnapshotType

    dept = Department(name="Cascade Snapshot Dept", code="SNAP-CASC")
    db_session.add(dept)
    await db_session.flush()

    global_snapshot = QuarterlyMetricSnapshot(
        quarter="2099-Q1",
        year=2099,
        quarter_number=1,
        snapshot_type=SnapshotType.MANUAL,
        department_id=None,
        metrics={"open_risks": 10},
    )
    dept_snapshot = QuarterlyMetricSnapshot(
        quarter="2099-Q1",
        year=2099,
        quarter_number=1,
        snapshot_type=SnapshotType.MANUAL,
        department_id=dept.id,
        metrics={"open_risks": 4},
    )
    db_session.add_all([global_snapshot, dept_snapshot])
    await db_session.commit()

    dept_id = dept.id
    await db_session.execute(delete(Department).where(Department.id == dept_id))
    await db_session.commit()

    remaining = (
        (
            await db_session.execute(
                select(QuarterlyMetricSnapshot).where(QuarterlyMetricSnapshot.quarter == "2099-Q1")
            )
        )
        .scalars()
        .all()
    )
    assert len(remaining) == 1
    assert remaining[0].department_id is None
    assert remaining[0].metrics == {"open_risks": 10}
