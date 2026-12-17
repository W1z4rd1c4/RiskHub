"""Encrypted change previews and per-step atomic outcomes."""

from alembic import op
import sqlalchemy as sa

revision = "a110b220c332"
down_revision = "a110b220c331"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "connection_id", sa.String(36), sa.ForeignKey("plugin_connections.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("surface", sa.String(16), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("authority", sa.String(64), nullable=False),
        sa.Column("material", sa.Text(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("presented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    for field in ("connection_id", "user_id", "expires_at"):
        op.create_index(f"ix_plugin_plans_{field}", "plugin_plans", [field])
    op.create_table(
        "plugin_receipts",
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("plugin_plans.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("operation", sa.String(128), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    raise RuntimeError("Preserve delegated action receipts and replay protection")
