"""Private OAuth link requests, delegated connections, credentials and replay protection.

Revision ID: a110b220c331
Revises: a110b220c330
"""

from alembic import op
import sqlalchemy as sa

revision = "a110b220c331"
down_revision = "a110b220c330"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_link_requests",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("epoch", sa.String(36), nullable=False),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), index=True, nullable=False),
    )
    op.create_table(
        "plugin_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False),
        sa.Column("epoch", sa.String(36), index=True, nullable=False),
        sa.Column("registration", sa.String(64), nullable=False),
        sa.Column("identity", sa.String(64), nullable=False),
        sa.Column("baseline", sa.JSON(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used", sa.DateTime(timezone=True), nullable=True),
        sa.Column("surface", sa.String(16), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(32), nullable=True),
    )
    op.create_table(
        "plugin_credentials",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column(
            "connection_id",
            sa.String(36),
            sa.ForeignKey("plugin_connections.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("challenge", sa.String(43), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), index=True, nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "plugin_interactions",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), index=True, nullable=False),
    )


def downgrade() -> None:
    raise RuntimeError("Preserve delegated authority revocation and credential lineage")
