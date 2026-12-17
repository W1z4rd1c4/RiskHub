"""Persist the private integration policy and attributable activity.

Revision ID: a110b220c330
Revises: x3y4z5a6b7c8
"""

from alembic import op
import sqlalchemy as sa

revision = "a110b220c330"
down_revision = "x3y4z5a6b7c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_policy",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("epoch", sa.String(36), nullable=False),
        sa.Column("approved_registration", sa.String(64), nullable=True),
        sa.Column("blocked", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_plugin_policy_singleton"),
    )
    op.create_table(
        "plugin_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("correlation", sa.String(36), nullable=False, index=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("user_id", sa.Integer(), nullable=True, index=True),
        sa.Column("connection", sa.String(36), nullable=True, index=True),
        sa.Column("surface", sa.String(16), nullable=False),
        sa.Column("operation", sa.String(128), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("target", sa.String(128), nullable=True),
    )


def downgrade() -> None:
    raise RuntimeError("Preserve integration restrictions, revocation history and audit evidence")
