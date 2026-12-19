"""Add Wave 2 integrity constraints, hot-path/FK indexes, and drop redundant indexes.

Revision ID: y4z5a6b7c8d9
Revises: x3y4z5a6b7c8
Create Date: 2026-12-18 23:45:00.000000

Forward-only migration per ADR-010. Rollback is snapshot restore only.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "y4z5a6b7c8d9"
down_revision: str | Sequence[str] | None = "x3y4z5a6b7c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_REDUNDANT_INDEXES_TO_DROP: tuple[tuple[str, str], ...] = (
    # 32 pre-existing exact-duplicate / left-prefix redundant indexes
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
    # 3 single-column indexes superseded by Wave 2 unique/composite indexes above
    ("permissions", "ix_permissions_resource"),
    ("role_permissions", "ix_role_permissions_role_id"),
    ("control_executions", "ix_control_executions_control_id"),
)


def _pg_constraint_exists(bind: sa.Connection, table_name: str, constraint_name: str) -> bool:
    """Check whether a PostgreSQL table constraint already exists using parameterized pg_constraint lookup."""
    row = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_constraint "
            "WHERE conname = :conname AND conrelid = to_regclass(:table_name)"
        ),
        {"conname": constraint_name, "table_name": table_name},
    ).first()
    return row is not None


def _deduplicate_before_constraints(bind: sa.Connection) -> None:
    """Safely deduplicate pre-existing rows before enforcing new uniqueness invariants."""
    # C-A4-03: keep latest global quarterly metric snapshot per quarter.
    bind.execute(
        sa.text(
            """
            DELETE FROM quarterly_metric_snapshots
            WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY quarter
                               ORDER BY captured_at DESC, id DESC
                           ) AS rn
                    FROM quarterly_metric_snapshots
                    WHERE department_id IS NULL
                ) ranked
                WHERE rn > 1
            )
            """
        )
    )

    # C-A4-05: keep earliest pending null-role orphan row per (item_type, item_id).
    bind.execute(
        sa.text(
            """
            DELETE FROM orphaned_items
            WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY item_type, item_id
                               ORDER BY orphaned_at ASC, id ASC
                           ) AS rn
                    FROM orphaned_items
                    WHERE status = 'pending' AND responsibility_role IS NULL
                ) ranked
                WHERE rn > 1
            )
            """
        )
    )

    # C-A3-18: preserve audit history by revoking older duplicate approved exceptions per issue.
    bind.execute(
        sa.text(
            """
            UPDATE issue_exceptions
            SET status = 'revoked',
                updated_at = CURRENT_TIMESTAMP
            WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY issue_id
                               ORDER BY approved_at DESC NULLS LAST, id DESC
                           ) AS rn
                    FROM issue_exceptions
                    WHERE status = 'approved'
                ) ranked
                WHERE rn > 1
            )
            """
        )
    )

    # C-A4-15: remove conflicting role_permissions rows BEFORE remapping so UPDATE never
    # violates a pre-existing uq_role_permissions_role_permission constraint.
    # For each (role_id, canonical keep_id), keep the row already pointing to keep_id if one
    # exists, otherwise keep the lowest-id row pointing to a duplicate permission_id.
    bind.execute(
        sa.text(
            """
            DELETE FROM role_permissions
            WHERE id IN (
                SELECT id FROM (
                    SELECT rp.id,
                           ROW_NUMBER() OVER (
                               PARTITION BY rp.role_id, canonical.keep_id
                               ORDER BY
                                   CASE WHEN rp.permission_id = canonical.keep_id THEN 0 ELSE 1 END ASC,
                                   rp.id ASC
                           ) AS rn
                    FROM role_permissions rp
                    JOIN permissions p
                      ON p.id = rp.permission_id
                    JOIN (
                        SELECT resource, action, MIN(id) AS keep_id
                        FROM permissions
                        GROUP BY resource, action
                    ) canonical
                      ON canonical.resource = p.resource
                     AND canonical.action = p.action
                ) ranked
                WHERE rn > 1
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            UPDATE role_permissions
            SET permission_id = (
                SELECT MIN(p2.id)
                FROM permissions p1
                JOIN permissions p2
                  ON p2.resource = p1.resource
                 AND p2.action = p1.action
                WHERE p1.id = role_permissions.permission_id
            )
            WHERE permission_id IN (
                SELECT p.id
                FROM permissions p
                JOIN (
                    SELECT resource, action, MIN(id) AS keep_id
                    FROM permissions
                    GROUP BY resource, action
                    HAVING COUNT(*) > 1
                ) dup
                  ON p.resource = dup.resource
                 AND p.action = dup.action
                WHERE p.id <> dup.keep_id
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM permissions
            WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY resource, action
                               ORDER BY id ASC
                           ) AS rn
                    FROM permissions
                ) ranked
                WHERE rn > 1
            )
            """
        )
    )


def _preflight_kri_limit_order(bind: sa.Connection) -> None:
    """Fail clearly if existing KRI rows have inverted limits (lower_limit > upper_limit)."""
    invalid_rows = bind.execute(
        sa.text(
            """
            SELECT id, lower_limit, upper_limit
            FROM key_risk_indicators
            WHERE lower_limit IS NOT NULL
              AND upper_limit IS NOT NULL
              AND lower_limit > upper_limit
            ORDER BY id
            """
        )
    ).mappings().all()
    if invalid_rows:
        details = ", ".join(
            f"id={row['id']} ({row['lower_limit']} > {row['upper_limit']})" for row in invalid_rows
        )
        raise RuntimeError(
            "Cannot add ck_key_risk_indicators_limit_order: inverted KRI limits found: "
            f"{details}"
        )


def upgrade() -> None:
    """Apply Wave 2 DB integrity constraints, missing FK/hot-path indexes, and index cleanup."""
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    _deduplicate_before_constraints(bind)
    _preflight_kri_limit_order(bind)

    # 1. Partial unique indexes (C-A4-03, C-A4-05, C-A3-18)
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_quarterly_snapshot_global_quarter "
            "ON quarterly_metric_snapshots (quarter) "
            "WHERE department_id IS NULL"
        )
    )
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_orphaned_items_pending_item_null_role "
            "ON orphaned_items (item_type, item_id) "
            "WHERE status = 'pending' AND responsibility_role IS NULL"
        )
    )
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_issue_exceptions_one_approved_per_issue "
            "ON issue_exceptions (issue_id) "
            "WHERE status = 'approved'"
        )
    )

    # 2. Check & Unique constraints (C-A3-09, C-A4-15, C-A4-19)
    if is_postgres:
        if not _pg_constraint_exists(bind, "key_risk_indicators", "ck_key_risk_indicators_limit_order"):
            op.create_check_constraint(
                "ck_key_risk_indicators_limit_order",
                "key_risk_indicators",
                "lower_limit IS NULL OR upper_limit IS NULL OR lower_limit <= upper_limit",
            )
        if not _pg_constraint_exists(bind, "permissions", "uq_permissions_resource_action"):
            op.create_unique_constraint(
                "uq_permissions_resource_action",
                "permissions",
                ["resource", "action"],
            )
        if not _pg_constraint_exists(bind, "role_permissions", "uq_role_permissions_role_permission"):
            op.create_unique_constraint(
                "uq_role_permissions_role_permission",
                "role_permissions",
                ["role_id", "permission_id"],
            )
        if not _pg_constraint_exists(bind, "controls", "ck_controls_frequency_allowed_values"):
            op.create_check_constraint(
                "ck_controls_frequency_allowed_values",
                "controls",
                "frequency IN ('daily', 'weekly', 'monthly', 'quarterly', "
                "'semi-annually', 'annually', 'ad_hoc', 'continuous')",
            )

        # Reconcile pre-existing Postgres metadata drift so `alembic check` is 100% clean.
        bind.execute(sa.text("UPDATE vendor_control_links SET created_at = NOW() WHERE created_at IS NULL"))
        bind.execute(sa.text("UPDATE vendor_risk_links SET created_at = NOW() WHERE created_at IS NULL"))
        bind.execute(sa.text("UPDATE vendors SET created_at = NOW() WHERE created_at IS NULL"))
        bind.execute(sa.text("UPDATE vendors SET updated_at = NOW() WHERE updated_at IS NULL"))
        op.alter_column("vendor_control_links", "created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        op.alter_column("vendor_risk_links", "created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        op.alter_column("vendors", "created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        op.alter_column("vendors", "updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        op.alter_column(
            "vendors",
            "materiality_assessed_max_impact_pct_own_funds",
            existing_type=sa.Numeric(6, 2),
            existing_nullable=True,
            comment="Evidence input for materiality (percent of own funds, if assessed).",
        )
    else:
        inspector = sa.inspect(bind)
        kri_checks = {c["name"] for c in inspector.get_check_constraints("key_risk_indicators")}
        if "ck_key_risk_indicators_limit_order" not in kri_checks:
            with op.batch_alter_table("key_risk_indicators") as batch_op:
                batch_op.create_check_constraint(
                    "ck_key_risk_indicators_limit_order",
                    "lower_limit IS NULL OR upper_limit IS NULL OR lower_limit <= upper_limit",
                )
        perm_uqs = {c["name"] for c in inspector.get_unique_constraints("permissions")}
        if "uq_permissions_resource_action" not in perm_uqs:
            with op.batch_alter_table("permissions") as batch_op:
                batch_op.create_unique_constraint("uq_permissions_resource_action", ["resource", "action"])
        rp_uqs = {c["name"] for c in inspector.get_unique_constraints("role_permissions")}
        if "uq_role_permissions_role_permission" not in rp_uqs:
            with op.batch_alter_table("role_permissions") as batch_op:
                batch_op.create_unique_constraint("uq_role_permissions_role_permission", ["role_id", "permission_id"])
        control_checks = {c["name"] for c in inspector.get_check_constraints("controls")}
        if "ck_controls_frequency_allowed_values" not in control_checks:
            with op.batch_alter_table("controls") as batch_op:
                batch_op.create_check_constraint(
                    "ck_controls_frequency_allowed_values",
                    "frequency IN ('daily', 'weekly', 'monthly', 'quarterly', "
                    "'semi-annually', 'annually', 'ad_hoc', 'continuous')",
                )

    # 3. Missing leading FK indexes (C-A4-16)
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_users_department_id ON users (department_id)"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_users_role_id ON users (role_id)"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_users_manager_id ON users (manager_id)"))
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_approval_requests_primary_approver_id "
            "ON approval_requests (primary_approver_id)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_approval_requests_resolved_by_id "
            "ON approval_requests (resolved_by_id)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_approval_requests_privileged_approver_id "
            "ON approval_requests (privileged_approver_id)"
        )
    )

    # 4. Missing hot-path indexes (C-A4-14, C-A4-10, C-A4-12, C-A3-05)
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_control_executions_control_executed_id "
            "ON control_executions (control_id, executed_at, id)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_notifications_deadline_lookup "
            "ON notifications (resource_type, resource_id, type, created_at)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_app_outbox_events_failures_created "
            "ON app_outbox_events (created_at) "
            "WHERE status = 'dead_letter' OR last_error IS NOT NULL"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_scheduler_job_runs_started_at "
            "ON scheduler_job_runs (started_at)"
        )
    )

    # 5. Drop all 35 redundant exact-duplicate / left-prefix indexes AFTER creating superseding indexes/constraints
    for _table_name, index_name in _REDUNDANT_INDEXES_TO_DROP:
        op.execute(sa.text(f"DROP INDEX IF EXISTS {index_name}"))


def downgrade() -> None:
    """Forward-only migration per ADR-010."""
    raise NotImplementedError("Forward-only migration. Restore from snapshot per ADR-010.")
