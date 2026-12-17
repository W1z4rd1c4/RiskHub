"""Add schema constraints, partial unique indexes, hot query indexes, and drop redundant indexes.

Revision ID: y4z5a6b7c8d9
Revises: x3y4z5a6b7c8
Create Date: 2026-12-17 19:40:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "y4z5a6b7c8d9"
down_revision: Union[str, Sequence[str], None] = "x3y4z5a6b7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _deduplicate_before_constraints() -> None:
    bind = op.get_bind()

    # Clean orphaned quarterly snapshot foreign key references before adding FKs.
    bind.execute(
        sa.text(
            """
            UPDATE quarterly_metric_snapshots
            SET department_id = NULL
            WHERE department_id IS NOT NULL
              AND department_id NOT IN (SELECT id FROM departments)
            """
        )
    )
    bind.execute(
        sa.text(
            """
            UPDATE quarterly_metric_snapshots
            SET captured_by_user_id = NULL
            WHERE captured_by_user_id IS NOT NULL
              AND captured_by_user_id NOT IN (SELECT id FROM users)
            """
        )
    )

    # Deduplicate global quarterly snapshots (department_id IS NULL), keeping the latest row per quarter.
    bind.execute(
        sa.text(
            """
            DELETE FROM quarterly_metric_snapshots
            WHERE department_id IS NULL
              AND id NOT IN (
                  SELECT id FROM (
                      SELECT id,
                             ROW_NUMBER() OVER (
                                 PARTITION BY quarter
                                 ORDER BY captured_at DESC, id DESC
                             ) AS rn
                      FROM quarterly_metric_snapshots
                      WHERE department_id IS NULL
                  ) ranked
                  WHERE rn = 1
              )
            """
        )
    )

    # Deduplicate permissions by (resource, action), repointing role_permissions to MIN(id) first.
    bind.execute(
        sa.text(
            """
            UPDATE role_permissions
            SET permission_id = (
                SELECT MIN(p2.id)
                FROM permissions p1
                JOIN permissions p2
                  ON p2.resource = p1.resource AND p2.action = p1.action
                WHERE p1.id = role_permissions.permission_id
            )
            WHERE permission_id IN (
                SELECT p.id
                FROM permissions p
                WHERE p.id <> (
                    SELECT MIN(p2.id)
                    FROM permissions p2
                    WHERE p2.resource = p.resource AND p2.action = p.action
                )
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM permissions
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM permissions
                GROUP BY resource, action
            )
            """
        )
    )

    # Deduplicate role_permissions by (role_id, permission_id), keeping MIN(id).
    bind.execute(
        sa.text(
            """
            DELETE FROM role_permissions
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM role_permissions
                GROUP BY role_id, permission_id
            )
            """
        )
    )

    # Remove invalid asset self-links before adding the no-self-link check constraint.
    bind.execute(
        sa.text(
            """
            DELETE FROM asset_asset_links
            WHERE dependent_asset_id = supporting_asset_id
            """
        )
    )

    # Deduplicate issue_links per target column before adding partial unique indexes.
    bind.execute(
        sa.text(
            """
            DELETE FROM issue_links
            WHERE risk_id IS NOT NULL
              AND id NOT IN (
                  SELECT MIN(id)
                  FROM issue_links
                  WHERE risk_id IS NOT NULL
                  GROUP BY issue_id, risk_id
              )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM issue_links
            WHERE control_id IS NOT NULL
              AND id NOT IN (
                  SELECT MIN(id)
                  FROM issue_links
                  WHERE control_id IS NOT NULL
                  GROUP BY issue_id, control_id
              )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM issue_links
            WHERE kri_id IS NOT NULL
              AND id NOT IN (
                  SELECT MIN(id)
                  FROM issue_links
                  WHERE kri_id IS NOT NULL
                  GROUP BY issue_id, kri_id
              )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM issue_links
            WHERE execution_id IS NOT NULL
              AND id NOT IN (
                  SELECT MIN(id)
                  FROM issue_links
                  WHERE execution_id IS NOT NULL
                  GROUP BY issue_id, execution_id
              )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM issue_links
            WHERE vendor_id IS NOT NULL
              AND id NOT IN (
                  SELECT MIN(id)
                  FROM issue_links
                  WHERE vendor_id IS NOT NULL
                  GROUP BY issue_id, vendor_id
              )
            """
        )
    )


def upgrade() -> None:
    _deduplicate_before_constraints()

    # Drop strictly redundant duplicate / left-prefix indexes first so SQLite batch rebuilds do not copy them.
    op.drop_index("ix_quarterly_metric_snapshots_id", table_name="quarterly_metric_snapshots", if_exists=True)
    op.drop_index("ix_quarterly_metric_snapshots_quarter", table_name="quarterly_metric_snapshots", if_exists=True)
    op.drop_index("ix_permissions_resource", table_name="permissions", if_exists=True)
    op.drop_index("ix_role_permissions_role_id", table_name="role_permissions", if_exists=True)
    op.drop_index("ix_issues_department_id", table_name="issues", if_exists=True)
    op.drop_index("ix_issues_owner_user_id", table_name="issues", if_exists=True)
    op.drop_index("ix_issues_due_at", table_name="issues", if_exists=True)
    op.drop_index("ix_issue_remediation_plans_issue_id", table_name="issue_remediation_plans", if_exists=True)
    op.drop_index("ix_issue_remediation_owner", table_name="issue_remediation_plans", if_exists=True)
    op.drop_index("ix_activity_logs_entity_type", table_name="activity_logs", if_exists=True)
    op.drop_index("ix_activity_logs_actor_id", table_name="activity_logs", if_exists=True)
    op.drop_index("ix_activity_logs_department_id", table_name="activity_logs", if_exists=True)
    op.drop_index("ix_kri_value_history_kri_period_end", table_name="kri_value_history", if_exists=True)
    op.drop_index("ix_kri_value_history_kri_id", table_name="kri_value_history", if_exists=True)
    op.drop_index("ix_approval_status", table_name="approval_requests", if_exists=True)
    op.drop_index("ix_control_executions_control_id", table_name="control_executions", if_exists=True)
    op.drop_index("ix_notifications_user_id", table_name="notifications", if_exists=True)
    op.drop_index("ix_app_outbox_events_status", table_name="app_outbox_events", if_exists=True)
    op.drop_index(
        "ix_governed_mutation_proposals_proposal_id",
        table_name="governed_mutation_proposals",
        if_exists=True,
    )
    op.drop_index("ix_scheduler_job_runs_job_name", table_name="scheduler_job_runs", if_exists=True)
    op.drop_index("ix_scheduler_job_runs_status", table_name="scheduler_job_runs", if_exists=True)

    # Add missing foreign keys on quarterly_metric_snapshots.
    with op.batch_alter_table("quarterly_metric_snapshots", schema=None) as batch_op:
        batch_op.create_foreign_key(
            "fk_quarterly_metric_snapshots_department_id_departments",
            "departments",
            ["department_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_quarterly_metric_snapshots_captured_by_user_id_users",
            "users",
            ["captured_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Add missing uniqueness constraints on RBAC tables.
    with op.batch_alter_table("permissions", schema=None) as batch_op:
        batch_op.create_unique_constraint("uq_permissions_resource_action", ["resource", "action"])

    with op.batch_alter_table("role_permissions", schema=None) as batch_op:
        batch_op.create_unique_constraint("uq_role_permissions_role_permission", ["role_id", "permission_id"])

    # Prevent asset self-links at database level.
    with op.batch_alter_table("asset_asset_links", schema=None) as batch_op:
        batch_op.create_check_constraint(
            "ck_asset_asset_links_no_self_link",
            "dependent_asset_id != supporting_asset_id",
        )

    # Widen activity_logs.action to VARCHAR(64) to match entity_type and avoid future truncation.
    with op.batch_alter_table("activity_logs", schema=None) as batch_op:
        batch_op.alter_column(
            "action",
            existing_type=sa.Enum(name="activity_action", native_enum=False),
            type_=sa.String(length=64),
            existing_nullable=False,
        )

    # Create partial unique indexes preventing NULL-key duplicate bugs.
    op.create_index(
        "ux_quarterly_snapshot_global_quarter",
        "quarterly_metric_snapshots",
        ["quarter"],
        unique=True,
        postgresql_where=sa.text("department_id IS NULL"),
        sqlite_where=sa.text("department_id IS NULL"),
    )
    op.create_index(
        "ux_issue_links_issue_risk",
        "issue_links",
        ["issue_id", "risk_id"],
        unique=True,
        postgresql_where=sa.text("risk_id IS NOT NULL"),
        sqlite_where=sa.text("risk_id IS NOT NULL"),
    )
    op.create_index(
        "ux_issue_links_issue_control",
        "issue_links",
        ["issue_id", "control_id"],
        unique=True,
        postgresql_where=sa.text("control_id IS NOT NULL"),
        sqlite_where=sa.text("control_id IS NOT NULL"),
    )
    op.create_index(
        "ux_issue_links_issue_kri",
        "issue_links",
        ["issue_id", "kri_id"],
        unique=True,
        postgresql_where=sa.text("kri_id IS NOT NULL"),
        sqlite_where=sa.text("kri_id IS NOT NULL"),
    )
    op.create_index(
        "ux_issue_links_issue_execution",
        "issue_links",
        ["issue_id", "execution_id"],
        unique=True,
        postgresql_where=sa.text("execution_id IS NOT NULL"),
        sqlite_where=sa.text("execution_id IS NOT NULL"),
    )
    op.create_index(
        "ux_issue_links_issue_vendor",
        "issue_links",
        ["issue_id", "vendor_id"],
        unique=True,
        postgresql_where=sa.text("vendor_id IS NOT NULL"),
        sqlite_where=sa.text("vendor_id IS NOT NULL"),
    )

    # Create missing hot-path FK, composite, and partial indexes.
    op.create_index("ix_users_department_id", "users", ["department_id"], unique=False)
    op.create_index("ix_users_role_id", "users", ["role_id"], unique=False)
    op.create_index("ix_users_manager_id", "users", ["manager_id"], unique=False)
    op.create_index(
        "ix_approval_requests_primary_approver_pending",
        "approval_requests",
        ["primary_approver_id"],
        unique=False,
        postgresql_where=sa.text("status IN ('PENDING', 'PENDING_PRIVILEGED')"),
        sqlite_where=sa.text("status IN ('PENDING', 'PENDING_PRIVILEGED')"),
    )
    op.create_index(
        "ix_control_executions_control_executed_id",
        "control_executions",
        ["control_id", "executed_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_user_unread_created",
        "notifications",
        ["user_id", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text("is_read = false"),
        sqlite_where=sa.text("is_read = 0"),
    )
    op.create_index(
        "ix_refresh_tokens_user_active_expires",
        "refresh_tokens",
        ["user_id", "expires_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
        sqlite_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_app_outbox_events_pending_created",
        "app_outbox_events",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'processing')"),
        sqlite_where=sa.text("status IN ('pending', 'processing')"),
    )
    op.create_index(
        "ix_local_auth_deliveries_ciphertext_expires",
        "local_auth_deliveries",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("ciphertext IS NOT NULL"),
        sqlite_where=sa.text("ciphertext IS NOT NULL"),
    )
    op.create_index(
        "ix_governed_mutation_proposals_requested_by_id",
        "governed_mutation_proposals",
        ["requested_by_id"],
        unique=False,
    )


def downgrade() -> None:
    # Drop new hot-path indexes.
    op.drop_index(
        "ix_governed_mutation_proposals_requested_by_id",
        table_name="governed_mutation_proposals",
        if_exists=True,
    )
    op.drop_index(
        "ix_local_auth_deliveries_ciphertext_expires",
        table_name="local_auth_deliveries",
        if_exists=True,
    )
    op.drop_index("ix_app_outbox_events_pending_created", table_name="app_outbox_events", if_exists=True)
    op.drop_index("ix_refresh_tokens_user_active_expires", table_name="refresh_tokens", if_exists=True)
    op.drop_index("ix_notifications_user_unread_created", table_name="notifications", if_exists=True)
    op.drop_index("ix_control_executions_control_executed_id", table_name="control_executions", if_exists=True)
    op.drop_index(
        "ix_approval_requests_primary_approver_pending",
        table_name="approval_requests",
        if_exists=True,
    )
    op.drop_index("ix_users_manager_id", table_name="users", if_exists=True)
    op.drop_index("ix_users_role_id", table_name="users", if_exists=True)
    op.drop_index("ix_users_department_id", table_name="users", if_exists=True)

    # Drop partial unique indexes.
    op.drop_index("ux_issue_links_issue_vendor", table_name="issue_links", if_exists=True)
    op.drop_index("ux_issue_links_issue_execution", table_name="issue_links", if_exists=True)
    op.drop_index("ux_issue_links_issue_kri", table_name="issue_links", if_exists=True)
    op.drop_index("ux_issue_links_issue_control", table_name="issue_links", if_exists=True)
    op.drop_index("ux_issue_links_issue_risk", table_name="issue_links", if_exists=True)
    op.drop_index("ux_quarterly_snapshot_global_quarter", table_name="quarterly_metric_snapshots", if_exists=True)

    # Revert activity_logs.action column length.
    with op.batch_alter_table("activity_logs", schema=None) as batch_op:
        batch_op.alter_column(
            "action",
            existing_type=sa.String(length=64),
            type_=sa.String(length=14),
            existing_nullable=False,
        )

    # Drop added constraints.
    with op.batch_alter_table("asset_asset_links", schema=None) as batch_op:
        batch_op.drop_constraint("ck_asset_asset_links_no_self_link", type_="check")

    with op.batch_alter_table("role_permissions", schema=None) as batch_op:
        batch_op.drop_constraint("uq_role_permissions_role_permission", type_="unique")

    with op.batch_alter_table("permissions", schema=None) as batch_op:
        batch_op.drop_constraint("uq_permissions_resource_action", type_="unique")

    with op.batch_alter_table("quarterly_metric_snapshots", schema=None) as batch_op:
        batch_op.drop_constraint("fk_quarterly_metric_snapshots_captured_by_user_id_users", type_="foreignkey")
        batch_op.drop_constraint("fk_quarterly_metric_snapshots_department_id_departments", type_="foreignkey")

    # Restore previously existing redundant indexes.
    op.create_index("ix_scheduler_job_runs_status", "scheduler_job_runs", ["status"], unique=False)
    op.create_index("ix_scheduler_job_runs_job_name", "scheduler_job_runs", ["job_name"], unique=False)
    op.create_index(
        "ix_governed_mutation_proposals_proposal_id",
        "governed_mutation_proposals",
        ["proposal_id"],
        unique=False,
    )
    op.create_index("ix_app_outbox_events_status", "app_outbox_events", ["status"], unique=False)
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"], unique=False)
    op.create_index("ix_control_executions_control_id", "control_executions", ["control_id"], unique=False)
    op.create_index("ix_approval_status", "approval_requests", ["status"], unique=False)
    op.create_index("ix_kri_value_history_kri_id", "kri_value_history", ["kri_id"], unique=False)
    op.create_index("ix_kri_value_history_kri_period_end", "kri_value_history", ["kri_id", "period_end"], unique=False)
    op.create_index("ix_activity_logs_department_id", "activity_logs", ["department_id"], unique=False)
    op.create_index("ix_activity_logs_actor_id", "activity_logs", ["actor_id"], unique=False)
    op.create_index("ix_activity_logs_entity_type", "activity_logs", ["entity_type"], unique=False)
    op.create_index("ix_issue_remediation_owner", "issue_remediation_plans", ["owner_user_id"], unique=False)
    op.create_index("ix_issue_remediation_plans_issue_id", "issue_remediation_plans", ["issue_id"], unique=False)
    op.create_index("ix_issues_due_at", "issues", ["due_at"], unique=False)
    op.create_index("ix_issues_owner_user_id", "issues", ["owner_user_id"], unique=False)
    op.create_index("ix_issues_department_id", "issues", ["department_id"], unique=False)
    op.create_index("ix_role_permissions_role_id", "role_permissions", ["role_id"], unique=False)
    op.create_index("ix_permissions_resource", "permissions", ["resource"], unique=False)
    op.create_index("ix_quarterly_metric_snapshots_quarter", "quarterly_metric_snapshots", ["quarter"], unique=False)
    op.create_index("ix_quarterly_metric_snapshots_id", "quarterly_metric_snapshots", ["id"], unique=False)
