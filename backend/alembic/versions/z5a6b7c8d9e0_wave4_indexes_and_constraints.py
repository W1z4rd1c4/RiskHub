"""Wave 4 indexes, partial unique constraints, and KRI limit check constraint.

Revision ID: z5a6b7c8d9e0
Revises: y4z5a6b7c8d9
Create Date: 2026-12-18 08:30:00.000000
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "z5a6b7c8d9e0"
down_revision: Union[str, Sequence[str], None] = "y4z5a6b7c8d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _cleanup_before_constraints() -> None:
    bind = op.get_bind()

    # Deduplicate pending orphaned_items with NULL responsibility_role, keeping MIN(id).
    bind.execute(
        sa.text(
            """
            DELETE FROM orphaned_items
            WHERE status = 'pending'
              AND responsibility_role IS NULL
              AND id NOT IN (
                  SELECT MIN(id)
                  FROM orphaned_items
                  WHERE status = 'pending'
                    AND responsibility_role IS NULL
                  GROUP BY item_type, item_id
              )
            """
        )
    )

    # Transition past-expires_at approved issue_exceptions to 'expired' first.
    issue_exceptions = sa.table(
        "issue_exceptions",
        sa.column("status", sa.String),
        sa.column("expires_at", sa.DateTime(timezone=True)),
    )
    bind.execute(
        sa.update(issue_exceptions)
        .where(
            issue_exceptions.c.status == "approved",
            issue_exceptions.c.expires_at.is_not(None),
            issue_exceptions.c.expires_at <= datetime.now(timezone.utc),
        )
        .values(status="expired")
    )

    # Deduplicate any remaining multiple approved exceptions per issue, keeping the latest.
    bind.execute(
        sa.text(
            """
            UPDATE issue_exceptions
            SET status = 'expired'
            WHERE status = 'approved'
              AND id NOT IN (
                  SELECT id FROM (
                      SELECT id,
                             ROW_NUMBER() OVER (
                                 PARTITION BY issue_id
                                 ORDER BY approved_at DESC NULLS LAST, id DESC
                             ) AS rn
                      FROM issue_exceptions
                      WHERE status = 'approved'
                  ) ranked
                  WHERE rn = 1
              )
            """
        )
    )

    # Normalize any legacy KRI rows where lower_limit >= upper_limit before adding CHECK.
    bind.execute(
        sa.text(
            """
            UPDATE key_risk_indicators
            SET lower_limit = CASE
                    WHEN lower_limit > upper_limit THEN upper_limit
                    ELSE lower_limit
                END,
                upper_limit = CASE
                    WHEN lower_limit > upper_limit THEN lower_limit
                    WHEN lower_limit = upper_limit THEN upper_limit + 1.0
                    ELSE upper_limit
                END
            WHERE lower_limit >= upper_limit
            """
        )
    )


def upgrade() -> None:
    _cleanup_before_constraints()

    op.create_index(
        "ix_notifications_resource_type_id_type_created",
        "notifications",
        ["resource_type", "resource_id", "type", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_activity_logs_entity_type_created_at",
        "activity_logs",
        ["entity_type", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_orphaned_items_pending_item_null_role",
        "orphaned_items",
        ["item_type", "item_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending' AND responsibility_role IS NULL"),
        sqlite_where=sa.text("status = 'pending' AND responsibility_role IS NULL"),
    )
    op.create_index(
        "uq_issue_exceptions_active_approved",
        "issue_exceptions",
        ["issue_id"],
        unique=True,
        postgresql_where=sa.text("status = 'approved'"),
        sqlite_where=sa.text("status = 'approved'"),
    )

    with op.batch_alter_table("key_risk_indicators", schema=None) as batch_op:
        batch_op.create_check_constraint(
            "ck_kris_lower_lt_upper",
            "lower_limit < upper_limit",
        )


def downgrade() -> None:
    with op.batch_alter_table("key_risk_indicators", schema=None) as batch_op:
        batch_op.drop_constraint("ck_kris_lower_lt_upper", type_="check")

    op.drop_index(
        "uq_issue_exceptions_active_approved",
        table_name="issue_exceptions",
        if_exists=True,
    )
    op.drop_index(
        "uq_orphaned_items_pending_item_null_role",
        table_name="orphaned_items",
        if_exists=True,
    )
    op.drop_index(
        "ix_activity_logs_entity_type_created_at",
        table_name="activity_logs",
        if_exists=True,
    )
    op.drop_index(
        "ix_notifications_resource_type_id_type_created",
        table_name="notifications",
        if_exists=True,
    )
