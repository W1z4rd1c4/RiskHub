"""Tests for approval request uniqueness constraint.

Verifies that the ux_approval_pending partial unique index correctly prevents
duplicate PENDING/PENDING_PRIVILEGED approvals for the same (resource_type, resource_id, action_type).

Postgres gets the index from migration n8o9p0q1r2s3; SQLite gets it from the model's
``__table_args__`` through Base.metadata.create_all. The behaviour tests therefore run on both
dialects: the Postgres case is selected by the CI Postgres lane (``-m postgres``). The pg_indexes
check is Postgres-only.
"""

import re
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateSchema

from app.db.base import Base
from app.models.approval_request import (
    ApprovalActionType,
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
)

_ON_BOTH_DIALECTS = pytest.mark.parametrize(
    "dialect", ["sqlite", pytest.param("postgresql", marks=pytest.mark.postgres)]
)


def _skip_other_dialect(db_session, dialect: str) -> None:
    if db_session.bind.dialect.name != dialect:
        pytest.skip(f"{dialect} case runs only against a {dialect} test database")


@pytest.mark.asyncio
@_ON_BOTH_DIALECTS
async def test_duplicate_pending_approval_blocked_at_db_level(db_session, test_user, dialect):
    """Test that database blocks duplicate pending approvals for same resource/action.

    This tests the ux_approval_pending partial unique index directly.
    The index should prevent two PENDING approvals for the same triple.
    """
    _skip_other_dialect(db_session, dialect)

    # Create first pending approval
    approval1 = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=999,
        resource_name="Test Risk for Uniqueness",
        action_type=ApprovalActionType.DELETE,
        requested_by_id=test_user.id,
        reason="First approval request",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(approval1)
    await db_session.commit()

    # Attempt to create duplicate pending approval - should fail
    approval2 = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=999,  # Same resource
        resource_name="Test Risk for Uniqueness",
        action_type=ApprovalActionType.DELETE,  # Same action
        requested_by_id=test_user.id,
        reason="Duplicate approval request",
        status=ApprovalStatus.PENDING,  # Also PENDING
    )
    db_session.add(approval2)

    with pytest.raises(IntegrityError) as exc_info:
        await db_session.commit()

    # Verify it's the uniqueness constraint that failed
    assert "ux_approval_pending" in str(exc_info.value) or "unique" in str(exc_info.value).lower()

    # Rollback and verify we can still create approvals for different resources
    await db_session.rollback()


@pytest.mark.asyncio
@_ON_BOTH_DIALECTS
async def test_pending_privileged_also_blocked(db_session, test_user, dialect):
    """Test that PENDING_PRIVILEGED status is also covered by uniqueness constraint."""
    _skip_other_dialect(db_session, dialect)

    # Create PENDING_PRIVILEGED approval
    approval1 = ApprovalRequest(
        resource_type=ApprovalResourceType.CONTROL,
        resource_id=888,
        resource_name="Test Control",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user.id,
        reason="First approval",
        status=ApprovalStatus.PENDING_PRIVILEGED,
    )
    db_session.add(approval1)
    await db_session.commit()

    stored_status = await db_session.scalar(
        text("SELECT status FROM approval_requests WHERE id = :id"), {"id": approval1.id}
    )
    assert stored_status == "PENDING_PRIVILEGED"

    # Attempt duplicate with PENDING status - should also fail
    # (same resource/action, both are in "pending queue")
    approval2 = ApprovalRequest(
        resource_type=ApprovalResourceType.CONTROL,
        resource_id=888,
        resource_name="Test Control",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user.id,
        reason="Duplicate approval",
        status=ApprovalStatus.PENDING,  # Different pending status
    )
    db_session.add(approval2)

    with pytest.raises(IntegrityError):
        await db_session.commit()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_different_action_types_allowed(db_session, test_user):
    """Test that same resource can have pending approvals for different action types."""
    # Create pending DELETE approval
    delete_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=777,
        resource_name="Test KRI",
        action_type=ApprovalActionType.DELETE,
        requested_by_id=test_user.id,
        reason="Delete request",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(delete_approval)
    await db_session.commit()

    # Create pending EDIT approval for same resource - should succeed
    edit_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=777,  # Same resource
        resource_name="Test KRI",
        action_type=ApprovalActionType.EDIT,  # Different action
        requested_by_id=test_user.id,
        reason="Edit request",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(edit_approval)
    await db_session.commit()  # Should succeed

    # Verify both exist
    assert delete_approval.id is not None
    assert edit_approval.id is not None


@pytest.mark.asyncio
@_ON_BOTH_DIALECTS
async def test_resolved_approval_allows_new_pending(db_session, test_user, test_user_cro, dialect):
    """Test that after resolving an approval, a new pending one can be created."""
    _skip_other_dialect(db_session, dialect)

    # Create and resolve first approval
    approval1 = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=666,
        resource_name="Test Risk",
        action_type=ApprovalActionType.DELETE,
        requested_by_id=test_user.id,
        reason="First request",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(approval1)
    await db_session.commit()

    # Resolve it (APPROVED status is not in the pending queue)
    approval1.status = ApprovalStatus.APPROVED
    approval1.resolved_by_id = test_user_cro.id
    await db_session.commit()

    # Now we should be able to create new pending approval for same resource/action
    approval2 = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=666,
        resource_name="Test Risk",
        action_type=ApprovalActionType.DELETE,
        requested_by_id=test_user.id,
        reason="Second request after first was approved",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(approval2)
    await db_session.commit()  # Should succeed

    assert approval2.id is not None


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_index_exists_in_database(db_session):
    """Verify the migrated ux_approval_pending index exists and matches the model declaration.

    Requires PostgreSQL: it queries pg_indexes. The model copy is what SQLite test schemas
    get, so it must keep the migration's columns, uniqueness and pending-status predicate.
    """
    dialect_name = db_session.bind.dialect.name
    if dialect_name != "postgresql":
        pytest.skip(f"Requires PostgreSQL (current: {dialect_name})")

    result = await db_session.execute(
        text("""
        SELECT indexname, indexdef
        FROM pg_indexes
        WHERE tablename = 'approval_requests'
        AND indexname = 'ux_approval_pending'
    """)
    )
    rows = result.fetchall()

    assert len(rows) == 1, "ux_approval_pending index should exist"

    index_def = rows[0][1].lower()
    # Verify the predicate covers all pending statuses
    assert "pending" in index_def
    assert "unique" in index_def

    model_index = next(
        index for index in ApprovalRequest.__table__.indexes if index.name == "ux_approval_pending"
    )
    live_def = rows[0][1]
    live_columns = re.search(r"USING btree \(([^)]*)\)", live_def).group(1).split(", ")
    assert [column.name for column in model_index.columns] == live_columns
    assert model_index.unique is True and live_def.startswith("CREATE UNIQUE INDEX")
    live_statuses = set(re.findall(r"'([^']+)'::approval_status", live_def))
    for dialect_name in ("postgresql", "sqlite"):
        model_predicate = str(model_index.dialect_options[dialect_name]["where"])
        assert set(re.findall(r"'([^']+)'", model_predicate)) == live_statuses


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_fresh_postgres_metadata_creates_pending_index(async_engine):
    """The index's historical label must also exist without the migration history."""
    if async_engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL enum types")

    # Keep the new types and tables in a transaction-local, disposable schema.
    schema = f"approval_metadata_{uuid4().hex}"
    async with async_engine.connect() as conn:
        await conn.execute(CreateSchema(schema))
        await conn.execute(text("SELECT set_config('search_path', quote_ident(:schema), true)"), {"schema": schema})
        await conn.run_sync(Base.metadata.create_all)
        index = await conn.scalar(
            text(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
                "AND tablename = 'approval_requests' AND indexname = 'ux_approval_pending'"
            )
        )
        assert index is not None and "pending_privileged" in index
        historical = await conn.scalar(
            text("SELECT 'pending_privileged'::approval_status AS status").columns(
                status=ApprovalRequest.__table__.c.status.type
            )
        )
        assert historical is ApprovalStatus.PENDING_PRIVILEGED
        await conn.rollback()
