"""Normalize notification_type enum values to SQLAlchemy Enum names.

This project uses SQLAlchemy's default Enum persistence for Python Enums, which
stores the Enum member *names* (e.g. "APPROVAL_PENDING") in Postgres.

Some older migrations added enum labels using the Enum *values* (e.g.
"approval_cancelled", "questionnaire_sent"), which causes runtime 500s when we
attempt to insert via the ORM (it inserts "APPROVAL_CANCELLED",
"QUESTIONNAIRE_SENT", etc).

This migration renames any value-based labels to their name-based equivalents
and ensures the expected name-based labels exist.
"""

from alembic import op


revision = "c14d0e1f2a3b"
down_revision = "b14c1d2e3f4a"
branch_labels = None
depends_on = None


def upgrade():
    # Keep the five original pairs inside a constant statement. PostgreSQL
    # quotes each enum label as a literal when executing the conditional DDL.
    op.execute(
        """
DO $$
DECLARE
  old_label text;
  new_label text;
BEGIN
  FOR old_label, new_label IN VALUES
    ('approval_cancelled', 'APPROVAL_CANCELLED'),
    ('questionnaire_sent', 'QUESTIONNAIRE_SENT'),
    ('questionnaire_due_soon', 'QUESTIONNAIRE_DUE_SOON'),
    ('questionnaire_overdue', 'QUESTIONNAIRE_OVERDUE'),
    ('questionnaire_submitted', 'QUESTIONNAIRE_SUBMITTED')
  LOOP
    IF EXISTS (
      SELECT 1 FROM pg_type t JOIN pg_enum e ON t.oid = e.enumtypid
      WHERE t.typname = 'notification_type' AND e.enumlabel = old_label
    ) AND NOT EXISTS (
      SELECT 1 FROM pg_type t JOIN pg_enum e ON t.oid = e.enumtypid
      WHERE t.typname = 'notification_type' AND e.enumlabel = new_label
    ) THEN
      EXECUTE format('ALTER TYPE notification_type RENAME VALUE %L TO %L', old_label, new_label);
    END IF;
  END LOOP;
END $$;
"""
    )

    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'APPROVAL_CANCELLED'")
    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'QUESTIONNAIRE_SENT'")
    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'QUESTIONNAIRE_DUE_SOON'")
    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'QUESTIONNAIRE_OVERDUE'")
    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'QUESTIONNAIRE_SUBMITTED'")


def downgrade():
    """Cannot safely remove/rename enum values in PostgreSQL - this is a no-op."""
    pass

