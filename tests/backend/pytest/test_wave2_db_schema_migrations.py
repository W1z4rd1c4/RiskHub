"""Wave 2 Track C regression tests for DB constraints, indexes, concurrency, and migration y4z5a6b7c8d9."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.snapshot_service import save_quarter_snapshot
from app.db.base import Base
from app.models import (
    Control,
    Department,
    Issue,
    IssueException,
    KeyRiskIndicator,
    OrphanedItem,
    Permission,
    QuarterlyMetricSnapshot,
    Risk,
    Role,
    RolePermission,
    User,
)
from app.models.issue import IssueExceptionStatus
from app.models.quarterly_metric_snapshot import SnapshotType
from app.services._orphaned_items.core import _already_flagged, _create_orphan

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPO_ROOT / "backend"
MIGRATION_PATH = BACKEND_ROOT / "alembic" / "versions" / "y4z5a6b7c8d9_wave2_integrity_constraints_and_indexes.py"

EXPECTED_NEW_INDEXES: dict[str, set[str]] = {
    "quarterly_metric_snapshots": {"uq_quarterly_snapshot_global_quarter"},
    "orphaned_items": {"uq_orphaned_items_pending_item_null_role"},
    "issue_exceptions": {"uq_issue_exceptions_one_approved_per_issue"},
    "users": {"ix_users_department_id", "ix_users_role_id", "ix_users_manager_id"},
    "approval_requests": {
        "ix_approval_requests_primary_approver_id",
        "ix_approval_requests_resolved_by_id",
        "ix_approval_requests_privileged_approver_id",
    },
    "control_executions": {"ix_control_executions_control_executed_id"},
    "notifications": {"ix_notifications_deadline_lookup"},
    "app_outbox_events": {"ix_app_outbox_events_failures_created"},
    "scheduler_job_runs": {"ix_scheduler_job_runs_started_at"},
}

DROPPED_REDUNDANT_INDEXES: tuple[tuple[str, str], ...] = (
    ("activity_logs", "ix_activity_logs_actor_id"),
    ("activity_logs", "ix_activity_logs_department_id"),
    ("activity_logs", "ix_activity_logs_entity_type"),
    ("app_outbox_events", "ix_app_outbox_events_status"),
    ("approval_requests", "ix_approval_status"),
    ("asset_asset_links", "ix_asset_asset_links_dependent_asset_id"),
    ("asset_vendor_links", "ix_asset_vendor_links_asset_id"),
    ("control_risk_links", "ix_control_risk_links_control_id"),
    ("governed_mutation_proposals", "ix_governed_mutation_proposals_proposal_id"),
    ("issue_remediation_plans", "ix_issue_remediation_plans_issue_id"),
    ("issue_remediation_plans", "ix_issue_remediation_plans_owner_user_id"),
    ("issues", "ix_issues_department_id"),
    ("issues", "ix_issues_due_at"),
    ("issues", "ix_issues_owner_user_id"),
    ("kri_value_history", "ix_kri_value_history_kri_id"),
    ("kri_value_history", "ix_kri_value_history_kri_period_end"),
    ("notifications", "ix_notifications_user_id"),
    ("process_asset_links", "ix_process_asset_links_process_id"),
    ("process_vendor_links", "ix_process_vendor_links_process_id"),
    ("quarterly_metric_snapshots", "ix_quarterly_metric_snapshots_id"),
    ("quarterly_metric_snapshots", "ix_quarterly_metric_snapshots_quarter"),
    ("risk_asset_links", "ix_risk_asset_links_risk_id"),
    ("risk_process_links", "ix_risk_process_links_risk_id"),
    ("risk_questionnaire_clarifications", "ix_risk_questionnaire_clarifications_questionnaire_id"),
    ("risk_questionnaires", "ix_risk_questionnaires_assigned_to_user_id"),
    ("risk_questionnaires", "ix_risk_questionnaires_risk_id"),
    ("scheduler_job_runs", "ix_scheduler_job_runs_job_name"),
    ("scheduler_job_runs", "ix_scheduler_job_runs_status"),
    ("threat_risk_links", "ix_threat_risk_links_threat_id"),
    ("vendor_control_links", "ix_vendor_control_links_vendor_id"),
    ("vendor_kri_links", "ix_vendor_kri_links_vendor_id"),
    ("vendor_risk_links", "ix_vendor_risk_links_vendor_id"),
    ("permissions", "ix_permissions_resource"),
    ("role_permissions", "ix_role_permissions_role_id"),
    ("control_executions", "ix_control_executions_control_id"),
)


def _load_wave2_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("riskhub_wave2_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["riskhub_wave2_migration"] = module
    spec.loader.exec_module(module)
    return module


def _run_alembic(sync_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = sync_url
    env["TEST_DATABASE_URL"] = sync_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    env.setdefault("SECRET_KEY", "test-secret-key-32-chars-minimum-value")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )


# ---------------------------------------------------------------------------
# C-A3-07: ArchivableMixin.mark_archived idempotency
# ---------------------------------------------------------------------------


def test_mark_archived_is_idempotent_and_preserves_original_audit_fields() -> None:
    risk = Risk(
        risk_id_code="R-ARCH-IDEM-1",
        name="Archive Idempotency Risk",
        process="Ops",
        description="Test",
        category="Operational",
        department_id=1,
        owner_id=1,
    )
    t1 = datetime(2026, 1, 10, 9, 0, tzinfo=UTC)
    t2 = datetime(2026, 2, 15, 12, 30, tzinfo=UTC)
    audit_calls: list[object] = []

    risk.mark_archived(101, when=t1, on_audit=audit_calls.append)
    assert risk.is_archived is True
    assert risk.archived_by_id == 101
    assert risk.archived_at == t1
    assert len(audit_calls) == 1

    # Re-archiving must NOT overwrite original archived_by_id / archived_at or re-fire on_audit.
    risk.mark_archived(202, when=t2, on_audit=audit_calls.append)
    assert risk.is_archived is True
    assert risk.archived_by_id == 101
    assert risk.archived_at == t1
    assert len(audit_calls) == 1

    # After restoring, a subsequent archive records the new actor and timestamp.
    risk.mark_restored(202)
    assert risk.is_archived is False
    assert risk.archived_at is None
    assert risk.archived_by_id is None

    risk.mark_archived(202, when=t2, on_audit=audit_calls.append)
    assert risk.is_archived is True
    assert risk.archived_by_id == 202
    assert risk.archived_at == t2
    assert len(audit_calls) == 2


def test_mark_archived_coerces_naive_timestamp_to_utc() -> None:
    risk = Risk(
        risk_id_code="R-ARCH-TZ-1",
        name="Archive TZ Risk",
        process="Ops",
        description="Test",
        category="Operational",
        department_id=1,
        owner_id=1,
    )
    naive = datetime(2026, 3, 1, 8, 15, 0)
    risk.mark_archived(7, when=naive)
    assert risk.archived_at == datetime(2026, 3, 1, 8, 15, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# C-A4-03: QuarterlyMetricSnapshot partial unique index & savepoint retry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_quarterly_snapshot_global_partial_unique_index_rejects_duplicate_global_row(
    db_session: AsyncSession,
    test_department: Department,
) -> None:
    first = QuarterlyMetricSnapshot(
        quarter="2026-Q1",
        year=2026,
        quarter_number=1,
        snapshot_type=SnapshotType.QUARTER_END,
        department_id=None,
        metrics={"active_risks": 10},
    )
    db_session.add(first)
    await db_session.commit()

    # Department-scoped snapshot for the same quarter is allowed.
    dept_snap = QuarterlyMetricSnapshot(
        quarter="2026-Q1",
        year=2026,
        quarter_number=1,
        snapshot_type=SnapshotType.QUARTER_END,
        department_id=test_department.id,
        metrics={"active_risks": 4},
    )
    db_session.add(dept_snap)
    await db_session.commit()

    # A second global (department_id IS NULL) snapshot for the same quarter must fail at DB level.
    duplicate_global = QuarterlyMetricSnapshot(
        quarter="2026-Q1",
        year=2026,
        quarter_number=1,
        snapshot_type=SnapshotType.MANUAL,
        department_id=None,
        metrics={"active_risks": 11},
    )
    db_session.add(duplicate_global)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_save_quarter_snapshot_recovers_from_concurrent_insert_race_via_savepoint(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate a concurrent inserter winning between initial lookup and flush."""
    existing_winner = QuarterlyMetricSnapshot(
        quarter="2026-Q2",
        year=2026,
        quarter_number=2,
        snapshot_type=SnapshotType.QUARTER_END,
        department_id=None,
        metrics={"active_risks": 1},
    )
    db_session.add(existing_winner)
    await db_session.commit()

    real_execute = db_session.execute
    lookup_calls = 0

    class _EmptyScalarResult:
        def scalar_one_or_none(self) -> None:
            return None

    async def raced_execute(statement, *args, **kwargs):
        nonlocal lookup_calls
        lookup_calls += 1
        if lookup_calls == 1:
            # Pretend the row was not visible on first lookup so save_quarter_snapshot attempts INSERT.
            return _EmptyScalarResult()
        return await real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", raced_execute)

    saved = await save_quarter_snapshot(
        db=db_session,
        quarter_label="2026-Q2",
        year=2026,
        quarter_number=2,
        metrics={"active_risks": 42},
        department_id=None,
        snapshot_type=SnapshotType.MANUAL,
        notes="Updated after race",
    )
    await db_session.commit()

    assert lookup_calls >= 2
    assert saved.id == existing_winner.id
    assert saved.metrics == {"active_risks": 42}
    assert saved.notes == "Updated after race"

    rows = (
        await real_execute(
            select(QuarterlyMetricSnapshot).where(
                QuarterlyMetricSnapshot.quarter == "2026-Q2",
                QuarterlyMetricSnapshot.department_id.is_(None),
            )
        )
    ).scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
@pytest.mark.postgres
@pytest.mark.parametrize("scoped", [False, True], ids=["global_null_dept", "department_scoped"])
async def test_save_quarter_snapshot_concurrent_captures_serialize_on_postgres(
    db_session: AsyncSession,
    test_department: Department,
    scoped: bool,
) -> None:
    if db_session.bind.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL concurrent connections")

    target_dept_id = test_department.id if scoped else None
    quarter_label = "2026-Q4" if not scoped else "2026-Q3"
    quarter_number = 4 if not scoped else 3

    engine = create_async_engine(os.environ["TEST_DATABASE_URL"])
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    barrier = asyncio.Barrier(2)
    try:

        async def worker(metric_value: int) -> int:
            async with session_factory() as sess:
                await barrier.wait()
                snap = await save_quarter_snapshot(
                    db=sess,
                    quarter_label=quarter_label,
                    year=2026,
                    quarter_number=quarter_number,
                    metrics={"active_risks": metric_value},
                    department_id=target_dept_id,
                    snapshot_type=SnapshotType.MANUAL,
                )
                await sess.commit()
                return snap.id

        first_id, second_id = await asyncio.gather(worker(10), worker(20))
        assert first_id == second_id

        dept_predicate = (
            QuarterlyMetricSnapshot.department_id == target_dept_id
            if target_dept_id is not None
            else QuarterlyMetricSnapshot.department_id.is_(None)
        )
        async with session_factory() as verify_sess:
            rows = (
                await verify_sess.execute(
                    select(QuarterlyMetricSnapshot).where(
                        QuarterlyMetricSnapshot.quarter == quarter_label,
                        dept_predicate,
                    )
                )
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].metrics["active_risks"] in {10, 20}
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# C-A4-05: OrphanedItem partial unique index for NULL role + _already_flagged
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orphaned_items_null_role_partial_unique_index_and_already_flagged_safety(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    user_id = test_user.id
    first_pending = OrphanedItem(
        item_type="risk",
        item_id=777,
        responsibility_role=None,
        previous_owner_id=user_id,
        status="pending",
    )
    db_session.add(first_pending)
    await db_session.commit()

    # Duplicate pending NULL-role row for same (item_type, item_id) must fail at DB level.
    duplicate_pending = OrphanedItem(
        item_type="risk",
        item_id=777,
        responsibility_role=None,
        previous_owner_id=user_id,
        status="pending",
    )
    db_session.add(duplicate_pending)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Resolved history rows (even multiple) remain allowed and _already_flagged never crashes.
    db_session.add_all(
        [
            OrphanedItem(
                item_type="risk",
                item_id=777,
                responsibility_role=None,
                previous_owner_id=user_id,
                status="resolved",
            ),
            OrphanedItem(
                item_type="risk",
                item_id=777,
                responsibility_role=None,
                previous_owner_id=user_id,
                status="resolved",
            ),
        ]
    )
    await db_session.commit()

    assert await _already_flagged(db_session, "risk", 777, status="pending", responsibility_role=None) is True
    assert await _already_flagged(db_session, "risk", 777, status="resolved", responsibility_role=None) is True
    assert await _already_flagged(db_session, "risk", 778, status="pending", responsibility_role=None) is False


@pytest.mark.asyncio
async def test_create_orphan_recovers_from_duplicate_insert_without_aborting_batch(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    """_create_orphan must use a savepoint so a concurrent unique violation returns the existing row."""
    user_id = test_user.id
    existing_null_role = await _create_orphan(db_session, "risk", 801, user_id, responsibility_role=None)
    existing_named_role = await _create_orphan(
        db_session, "vendor", 802, user_id, responsibility_role="outsourcing_owner"
    )
    await db_session.commit()

    # Re-inserting duplicates inside a batch must not abort the enclosing transaction.
    reused_null_role = await _create_orphan(db_session, "risk", 801, user_id, responsibility_role=None)
    reused_named_role = await _create_orphan(
        db_session, "vendor", 802, user_id, responsibility_role="outsourcing_owner"
    )
    sibling = await _create_orphan(db_session, "risk", 803, user_id, responsibility_role=None)
    await db_session.commit()

    assert reused_null_role.id == existing_null_role.id
    assert reused_named_role.id == existing_named_role.id
    assert sibling.id is not None

    pending_rows = (
        await db_session.execute(
            select(OrphanedItem).where(
                OrphanedItem.item_id.in_([801, 802, 803]),
                OrphanedItem.status == "pending",
            )
        )
    ).scalars().all()
    assert len(pending_rows) == 3


# ---------------------------------------------------------------------------
# C-A3-18: IssueException one approved per issue partial unique index
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_issue_exceptions_partial_unique_index_allows_at_most_one_approved(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
) -> None:
    issue = Issue(
        title="Exception Uniqueness Test Issue",
        department_id=test_department.id,
        owner_user_id=test_user.id,
        created_by_id=test_user.id,
    )
    db_session.add(issue)
    await db_session.commit()
    issue_id = issue.id

    db_session.add_all(
        [
            IssueException(
                issue_id=issue_id,
                status=IssueExceptionStatus.approved,
                reason="First approved exception",
                requested_by_id=test_user.id,
                approved_by_id=test_user.id,
            ),
            IssueException(
                issue_id=issue_id,
                status=IssueExceptionStatus.revoked,
                reason="Earlier revoked exception",
                requested_by_id=test_user.id,
            ),
            IssueException(
                issue_id=issue_id,
                status=IssueExceptionStatus.requested,
                reason="Pending follow-up request",
                requested_by_id=test_user.id,
            ),
        ]
    )
    await db_session.commit()

    db_session.add(
        IssueException(
            issue_id=issue_id,
            status=IssueExceptionStatus.approved,
            reason="Duplicate approved exception must fail",
            requested_by_id=test_user.id,
            approved_by_id=test_user.id,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


# ---------------------------------------------------------------------------
# C-A3-09: KeyRiskIndicator limit order check constraint
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_kri_limit_order_check_constraint_blocks_inverted_and_allows_zero_tolerance(
    db_session: AsyncSession,
    test_risk: Risk,
) -> None:
    # Normal range and zero-tolerance (lower_limit == upper_limit == 0.0) are accepted.
    db_session.add_all(
        [
            KeyRiskIndicator(
                risk_id=test_risk.id,
                metric_name="Normal KRI",
                description="Standard bounds",
                current_value=50.0,
                lower_limit=0.0,
                upper_limit=100.0,
            ),
            KeyRiskIndicator(
                risk_id=test_risk.id,
                metric_name="Zero Tolerance KRI",
                description="Zero breaches tolerated",
                current_value=0.0,
                lower_limit=0.0,
                upper_limit=0.0,
            ),
        ]
    )
    await db_session.commit()

    # Inverted bounds must be rejected at DB level.
    db_session.add(
        KeyRiskIndicator(
            risk_id=test_risk.id,
            metric_name="Inverted KRI",
            description="Invalid bounds",
            current_value=50.0,
            lower_limit=80.0,
            upper_limit=20.0,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


# ---------------------------------------------------------------------------
# C-A4-15: Permission & RolePermission unique constraints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_permission_and_role_permission_unique_constraints(db_session: AsyncSession) -> None:
    role = Role(name="wave2_perm_role", display_name="Wave2 Role")
    perm = Permission(resource="wave2_resource", action="read", description="Read")
    db_session.add_all([role, perm])
    await db_session.commit()
    role_id, perm_id = role.id, perm.id

    db_session.add(Permission(resource="wave2_resource", action="read", description="Duplicate"))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    db_session.add(RolePermission(role_id=role_id, permission_id=perm_id))
    await db_session.commit()

    db_session.add(RolePermission(role_id=role_id, permission_id=perm_id))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


# ---------------------------------------------------------------------------
# C-A4-19: Control frequency check constraint in ORM metadata & DB
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_control_frequency_check_constraint_enforced_in_db(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
) -> None:
    allowed = ("daily", "weekly", "monthly", "quarterly", "semi-annually", "annually", "ad_hoc", "continuous")
    for freq in allowed:
        db_session.add(
            Control(
                name=f"Control {freq}",
                description="Allowed frequency",
                department_id=test_department.id,
                control_owner_id=test_user.id,
                frequency=freq,
            )
        )
    await db_session.commit()

    db_session.add(
        Control(
            name="Invalid Frequency Control",
            description="Should fail check constraint",
            department_id=test_department.id,
            control_owner_id=test_user.id,
            frequency="biweekly",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


# ---------------------------------------------------------------------------
# C-A4-16 / C-A3-05 / C-A4-10 / C-A4-12 / C-A4-14: Metadata & PG index audits
# ---------------------------------------------------------------------------


def test_orm_metadata_has_all_wave2_indexes_and_zero_redundant_indexes() -> None:
    for table_name, expected_names in EXPECTED_NEW_INDEXES.items():
        table = Base.metadata.tables[table_name]
        actual_names = {idx.name for idx in table.indexes}
        assert expected_names <= actual_names, f"{table_name} missing {expected_names - actual_names}"

    for table_name, dropped_name in DROPPED_REDUNDANT_INDEXES:
        table = Base.metadata.tables[table_name]
        actual_names = {idx.name for idx in table.indexes}
        assert dropped_name not in actual_names, f"Redundant index {table_name}.{dropped_name} still in metadata"

    # Global zero-redundancy invariant across ALL ORM tables.
    redundant: list[str] = []
    for table_name, table in sorted(Base.metadata.tables.items()):
        entries: list[tuple[str, str | None, bool, tuple[str, ...]]] = []
        pk_cols = tuple(c.name for c in table.primary_key.columns)
        if pk_cols:
            entries.append(("PK", f"{table_name}_pkey", True, pk_cols))
        for constraint in table.constraints:
            if constraint.__class__.__name__ == "UniqueConstraint":
                entries.append(("UQ", constraint.name, True, tuple(col.name for col in constraint.columns)))
        for idx in sorted(table.indexes, key=lambda item: item.name or ""):
            if idx.dialect_options.get("postgresql", {}).get("where") is not None:
                continue
            cols = tuple(getattr(expr, "name", str(expr)) for expr in idx.expressions)
            entries.append(("IX", idx.name, bool(idx.unique), cols))

        for kind, name, is_uniq, cols in entries:
            if kind != "IX":
                continue
            for okind, oname, ouniq, ocols in entries:
                if (okind, oname) == (kind, name):
                    continue
                if ocols == cols and (
                    okind in ("PK", "UQ")
                    or (ouniq and not is_uniq)
                    or (ouniq == is_uniq and (oname or "") < (name or ""))
                ):
                    redundant.append(f"{table_name}.{name} dup of {oname}")
                elif not is_uniq and len(ocols) > len(cols) and ocols[: len(cols)] == cols:
                    redundant.append(f"{table_name}.{name} left-prefix of {oname}")

    assert redundant == []


@pytest.mark.asyncio
@pytest.mark.postgres
async def test_postgres_catalog_has_all_wave2_constraints_indexes_and_no_dropped_indexes(
    db_session: AsyncSession,
) -> None:
    if db_session.bind.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL catalog introspection")

    idx_rows = (
        await db_session.execute(
            text(
                "SELECT tablename, indexname, indexdef "
                "FROM pg_indexes "
                "WHERE schemaname = current_schema()"
            )
        )
    ).fetchall()
    by_table: dict[str, dict[str, str]] = {}
    for row in idx_rows:
        by_table.setdefault(row.tablename, {})[row.indexname] = row.indexdef.lower()

    for table_name, expected_names in EXPECTED_NEW_INDEXES.items():
        actual = by_table.get(table_name, {})
        for idx_name in expected_names:
            assert idx_name in actual, f"Missing index {table_name}.{idx_name} in PostgreSQL"

    assert "where (department_id is null)" in by_table["quarterly_metric_snapshots"][
        "uq_quarterly_snapshot_global_quarter"
    ]
    assert "unique" in by_table["orphaned_items"]["uq_orphaned_items_pending_item_null_role"]
    assert "responsibility_role is null" in by_table["orphaned_items"]["uq_orphaned_items_pending_item_null_role"]
    assert "unique" in by_table["issue_exceptions"]["uq_issue_exceptions_one_approved_per_issue"]
    assert "dead_letter" in by_table["app_outbox_events"]["ix_app_outbox_events_failures_created"]

    for table_name, dropped_name in DROPPED_REDUNDANT_INDEXES:
        assert dropped_name not in by_table.get(table_name, {}), (
            f"Redundant index {table_name}.{dropped_name} still exists in PostgreSQL"
        )

    con_rows = (
        await db_session.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conname IN ("
                "  'ck_key_risk_indicators_limit_order',"
                "  'uq_permissions_resource_action',"
                "  'uq_role_permissions_role_permission',"
                "  'ck_controls_frequency_allowed_values'"
                ")"
            )
        )
    ).scalars().all()
    assert set(con_rows) == {
        "ck_key_risk_indicators_limit_order",
        "uq_permissions_resource_action",
        "uq_role_permissions_role_permission",
        "ck_controls_frequency_allowed_values",
    }


# ---------------------------------------------------------------------------
# Migration y4z5a6b7c8d9 contract, preflight & ADR-010 PostgreSQL rehearsal
# ---------------------------------------------------------------------------


def test_wave2_migration_contract_linear_head_and_forward_only() -> None:
    migration = _load_wave2_migration()
    assert migration.revision == "y4z5a6b7c8d9"
    assert migration.down_revision == "x3y4z5a6b7c8"

    with pytest.raises(NotImplementedError, match="ADR-010"):
        migration.downgrade()

    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["y4z5a6b7c8d9"]


def test_wave2_migration_preflight_rejects_inverted_kri_limits() -> None:
    migration = _load_wave2_migration()

    class _FakeResult:
        def mappings(self):
            return self

        def all(self):
            return [{"id": 99, "lower_limit": 50.0, "upper_limit": 10.0}]

    class _FakeBind:
        def execute(self, _stmt):
            return _FakeResult()

    with pytest.raises(RuntimeError, match=r"id=99 \(50\.0 > 10\.0\)"):
        migration._preflight_kri_limit_order(_FakeBind())


@pytest.mark.postgres
def test_wave2_migration_rehearsal_deduplicates_legacy_rows_and_passes_alembic_check() -> None:
    """ADR-010 previous-head (x3y4z5a6b7c8) -> head (y4z5a6b7c8d9) rehearsal with dirty duplicate data."""
    raw_url = os.environ.get("TEST_DATABASE_URL", "")
    if not raw_url.startswith(("postgresql", "postgres://")):
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL")

    parsed = make_url(raw_url)
    admin_url = parsed.set(drivername="postgresql+psycopg2", database="postgres")
    disposable_db = f"riskhub_wave2_rehearsal_{uuid4().hex[:12]}"
    target_url = parsed.set(drivername="postgresql+psycopg2", database=disposable_db)
    target_url_str = target_url.render_as_string(hide_password=False)

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{disposable_db}"'))

        # Upgrade to recorded previous head x3y4z5a6b7c8.
        pre = _run_alembic(target_url_str, "upgrade", "x3y4z5a6b7c8")
        assert pre.returncode == 0, f"{pre.stdout}\n{pre.stderr}"

        # Seed legacy duplicates that were possible before y4z5a6b7c8d9.
        target_engine = create_engine(target_url_str)
        try:
            with target_engine.begin() as conn:
                role_id = conn.execute(
                    text("INSERT INTO roles (name, display_name) VALUES ('rehearsal_role', 'Rehearsal') RETURNING id")
                ).scalar_one()
                dept_id = conn.execute(
                    text("INSERT INTO departments (name, code) VALUES ('Rehearsal Dept', 'REH') RETURNING id")
                ).scalar_one()
                user_id = conn.execute(
                    text(
                        "INSERT INTO users (email, name, is_active, access_scope, role_id, department_id) "
                        "VALUES ('rehearsal@example.com', 'Rehearsal User', true, 'global', :role_id, :dept_id) "
                        "RETURNING id"
                    ),
                    {"role_id": role_id, "dept_id": dept_id},
                ).scalar_one()

                # 1) Duplicate global quarterly snapshots
                conn.execute(
                    text(
                        "INSERT INTO quarterly_metric_snapshots "
                        "(quarter, year, quarter_number, snapshot_type, captured_at, department_id, metrics) VALUES "
                        "('2026-Q1', 2026, 1, 'quarter_end', '2026-03-31 10:00:00+00', NULL, '{\"v\": 1}'), "
                        "('2026-Q1', 2026, 1, 'manual', '2026-03-31 12:00:00+00', NULL, '{\"v\": 2}')"
                    )
                )

                # 2) Duplicate pending null-role orphaned items
                conn.execute(
                    text(
                        "INSERT INTO orphaned_items "
                        "(item_type, item_id, responsibility_role, previous_owner_id, orphaned_at, status) VALUES "
                        "('risk', 501, NULL, :uid, '2026-01-01 08:00:00+00', 'pending'), "
                        "('risk', 501, NULL, :uid, '2026-01-02 08:00:00+00', 'pending')"
                    ),
                    {"uid": user_id},
                )

                # 3) Duplicate approved issue exceptions
                issue_id = conn.execute(
                    text(
                        "INSERT INTO issues (title, severity, status, source_type, department_id, opened_at) "
                        "VALUES ('Dup Exc Issue', 'medium', 'open', 'manual', :dept_id, NOW()) RETURNING id"
                    ),
                    {"dept_id": dept_id},
                ).scalar_one()
                conn.execute(
                    text(
                        "INSERT INTO issue_exceptions (issue_id, status, reason, approved_at) VALUES "
                        "(:iid, 'approved', 'Older approved', '2026-01-01 00:00:00+00'), "
                        "(:iid, 'approved', 'Newer approved', '2026-02-01 00:00:00+00')"
                    ),
                    {"iid": issue_id},
                )

                # 4) Duplicate permissions + duplicate role_permissions pointing to both
                p1 = conn.execute(
                    text("INSERT INTO permissions (resource, action) VALUES ('dup_res', 'read') RETURNING id")
                ).scalar_one()
                p2 = conn.execute(
                    text("INSERT INTO permissions (resource, action) VALUES ('dup_res', 'read') RETURNING id")
                ).scalar_one()
                conn.execute(
                    text(
                        "INSERT INTO role_permissions (role_id, permission_id) VALUES "
                        "(:rid, :p1), (:rid, :p2), (:rid, :p2)"
                    ),
                    {"rid": role_id, "p1": p1, "p2": p2},
                )

            # Now upgrade to head y4z5a6b7c8d9!
            upgraded = _run_alembic(target_url_str, "upgrade", "head")
            assert upgraded.returncode == 0, f"{upgraded.stdout}\n{upgraded.stderr}"

            # Verify deduplicated outcomes!
            with target_engine.connect() as conn:
                snaps = conn.execute(
                    text(
                        "SELECT metrics FROM quarterly_metric_snapshots "
                        "WHERE quarter = '2026-Q1' AND department_id IS NULL"
                    )
                ).scalars().all()
                assert snaps == [{"v": 2}]

                orphans = conn.execute(
                    text("SELECT orphaned_at FROM orphaned_items WHERE item_type = 'risk' AND item_id = 501")
                ).scalars().all()
                assert len(orphans) == 1
                assert orphans[0] == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)

                exceptions = conn.execute(
                    text("SELECT reason, status FROM issue_exceptions WHERE issue_id = :iid ORDER BY id"),
                    {"iid": issue_id},
                ).fetchall()
                assert [(r.reason, r.status) for r in exceptions] == [
                    ("Older approved", "revoked"),
                    ("Newer approved", "approved"),
                ]

                perms = conn.execute(
                    text("SELECT id FROM permissions WHERE resource = 'dup_res' AND action = 'read'")
                ).scalars().all()
                assert perms == [p1]

                role_perms = conn.execute(
                    text("SELECT permission_id FROM role_permissions WHERE role_id = :rid"),
                    {"rid": role_id},
                ).scalars().all()
                assert role_perms == [p1]

            # Verify zero diff via alembic check!
            check = _run_alembic(target_url_str, "check")
            assert check.returncode == 0, f"{check.stdout}\n{check.stderr}"
            assert "No new upgrade operations detected" in f"{check.stdout}\n{check.stderr}"
        finally:
            target_engine.dispose()
    finally:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) "
                    "FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": disposable_db},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{disposable_db}"'))
        admin_engine.dispose()


@pytest.mark.postgres
def test_wave2_migration_rehearsal_remaps_role_permissions_with_preexisting_unique_constraint() -> None:
    """Rehearse y4z5a6b7c8d9 when uq_role_permissions_role_permission already exists before dedup."""
    raw_url = os.environ.get("TEST_DATABASE_URL", "")
    if not raw_url.startswith(("postgresql", "postgres://")):
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL")

    parsed = make_url(raw_url)
    admin_url = parsed.set(drivername="postgresql+psycopg2", database="postgres")
    disposable_db = f"riskhub_wave2_rp_uq_{uuid4().hex[:12]}"
    target_url = parsed.set(drivername="postgresql+psycopg2", database=disposable_db)
    target_url_str = target_url.render_as_string(hide_password=False)

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{disposable_db}"'))

        pre = _run_alembic(target_url_str, "upgrade", "x3y4z5a6b7c8")
        assert pre.returncode == 0, f"{pre.stdout}\n{pre.stderr}"

        target_engine = create_engine(target_url_str)
        try:
            with target_engine.begin() as conn:
                # Pre-create uq_role_permissions_role_permission before y4z5a6b7c8d9 runs.
                conn.execute(
                    text(
                        "ALTER TABLE role_permissions "
                        "ADD CONSTRAINT uq_role_permissions_role_permission UNIQUE (role_id, permission_id)"
                    )
                )

                role_both_keep_and_dup = conn.execute(
                    text(
                        "INSERT INTO roles (name, display_name) "
                        "VALUES ('role_keep_dup', 'Role Keep Dup') RETURNING id"
                    )
                ).scalar_one()
                role_multi_dup_only = conn.execute(
                    text(
                        "INSERT INTO roles (name, display_name) "
                        "VALUES ('role_multi_dup', 'Role Multi Dup') RETURNING id"
                    )
                ).scalar_one()
                dept_id = conn.execute(
                    text("INSERT INTO departments (name, code) VALUES ('RP UQ Dept', 'RPUQ') RETURNING id")
                ).scalar_one()

                # Three duplicate permissions for the same (resource, action): p1 is canonical keep_id.
                p1 = conn.execute(
                    text("INSERT INTO permissions (resource, action) VALUES ('panel_c_res', 'read') RETURNING id")
                ).scalar_one()
                p2 = conn.execute(
                    text("INSERT INTO permissions (resource, action) VALUES ('panel_c_res', 'read') RETURNING id")
                ).scalar_one()
                p3 = conn.execute(
                    text("INSERT INTO permissions (resource, action) VALUES ('panel_c_res', 'read') RETURNING id")
                ).scalar_one()

                # Case A: role already holds (role_id, keep_id=p1) AND duplicate (role_id, p2).
                # Case B: role holds TWO duplicates (role_id, p2) AND (role_id, p3) without p1.
                conn.execute(
                    text(
                        "INSERT INTO role_permissions (role_id, permission_id) VALUES "
                        "(:r1, :p1), (:r1, :p2), (:r2, :p2), (:r2, :p3)"
                    ),
                    {"r1": role_both_keep_and_dup, "r2": role_multi_dup_only, "p1": p1, "p2": p2, "p3": p3},
                )

                # Also verify issue_exceptions dedup refreshes updated_at when revoking older approved rows.
                issue_id = conn.execute(
                    text(
                        "INSERT INTO issues (title, severity, status, source_type, department_id, opened_at) "
                        "VALUES ('UpdatedAt Issue', 'medium', 'open', 'manual', :dept_id, NOW()) RETURNING id"
                    ),
                    {"dept_id": dept_id},
                ).scalar_one()
                old_ts = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
                conn.execute(
                    text(
                        "INSERT INTO issue_exceptions (issue_id, status, reason, approved_at, updated_at) VALUES "
                        "(:iid, 'approved', 'Older approved', '2026-01-01 00:00:00+00', :old_ts), "
                        "(:iid, 'approved', 'Newer approved', '2026-02-01 00:00:00+00', :old_ts)"
                    ),
                    {"iid": issue_id, "old_ts": old_ts},
                )

            upgraded = _run_alembic(target_url_str, "upgrade", "head")
            assert upgraded.returncode == 0, f"{upgraded.stdout}\n{upgraded.stderr}"

            with target_engine.connect() as conn:
                perms = conn.execute(
                    text("SELECT id FROM permissions WHERE resource = 'panel_c_res' AND action = 'read'")
                ).scalars().all()
                assert perms == [p1]

                r1_perms = conn.execute(
                    text("SELECT permission_id FROM role_permissions WHERE role_id = :rid"),
                    {"rid": role_both_keep_and_dup},
                ).scalars().all()
                assert r1_perms == [p1]

                r2_perms = conn.execute(
                    text("SELECT permission_id FROM role_permissions WHERE role_id = :rid"),
                    {"rid": role_multi_dup_only},
                ).scalars().all()
                assert r2_perms == [p1]

                exc_rows = conn.execute(
                    text("SELECT reason, status, updated_at FROM issue_exceptions WHERE issue_id = :iid ORDER BY id"),
                    {"iid": issue_id},
                ).fetchall()
                assert [(r.reason, r.status) for r in exc_rows] == [
                    ("Older approved", "revoked"),
                    ("Newer approved", "approved"),
                ]
                assert exc_rows[0].updated_at > old_ts
                assert exc_rows[1].updated_at == old_ts

            check = _run_alembic(target_url_str, "check")
            assert check.returncode == 0, f"{check.stdout}\n{check.stderr}"
            assert "No new upgrade operations detected" in f"{check.stdout}\n{check.stderr}"
        finally:
            target_engine.dispose()
    finally:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) "
                    "FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": disposable_db},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{disposable_db}"'))
        admin_engine.dispose()
