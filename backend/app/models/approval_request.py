"""Approval request model for tracking deletion and edit approval workflows."""

from datetime import datetime
from enum import Enum as PyEnum
from typing import TYPE_CHECKING

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.datetime_utils import utc_now
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.governed_mutation import GovernedMutationProposal
    from app.models.user import User


class ApprovalStatus(str, PyEnum):
    """Status of an approval request."""

    PENDING = "PENDING"
    PENDING_PRIVILEGED = "PENDING_PRIVILEGED"  # Primary approved, waiting for privileged
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    # The historical PostgreSQL label remains in ux_approval_pending. Map it
    # to the canonical member so new writes still use PENDING_PRIVILEGED.
    pending_privileged = PENDING_PRIVILEGED


class ApprovalResourceType(str, PyEnum):
    """Type of resource being requested for deletion/edit."""

    RISK = "risk"
    CONTROL = "control"
    KRI = "kri"
    PROCESS = "process"
    ASSET = "asset"
    VENDOR = "vendor"
    THREAT = "threat"


class ApprovalActionType(str, PyEnum):
    """Type of action requiring approval."""

    DELETE = "delete"
    EDIT = "edit"
    CREATE = "create"


_PENDING_QUEUE_STATUS_PREDICATE = "status IN ('PENDING', 'PENDING_PRIVILEGED', 'pending_privileged')"


class ApprovalRequest(Base):
    """
    Tracks approval requests for deletions and edits.

    When a non-privileged user requests deletion or edits sensitive data,
    an ApprovalRequest is created. Risk Manager must approve before
    the action is executed.

    IMPORTANT: The partial unique index `ux_approval_pending` prevents duplicate
    PENDING/PENDING_PRIVILEGED approvals for the same
    (resource_type, resource_id, action_type). This is enforced at DB level.
    Migration n8o9p0q1r2s3_restore_ux_approval_pending.py creates it on Postgres;
    ``__table_args__`` declares the same index so SQLite test schemas enforce it too.
    """

    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # What resource is being modified
    resource_type: Mapped[ApprovalResourceType] = mapped_column(
        SQLEnum(ApprovalResourceType, name="approval_resource_type", create_constraint=True), nullable=False
    )
    # NULL is reserved for an exact governed ``process.create`` proposal. It
    # represents proposal identity, never a fabricated operational row id.
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resource_name: Mapped[str] = mapped_column(String(255), nullable=False)  # Snapshot for display

    # Action type: delete or edit
    action_type: Mapped[ApprovalActionType] = mapped_column(
        SQLEnum(ApprovalActionType, name="approval_action_type", create_constraint=True),
        default=ApprovalActionType.DELETE,
        nullable=False,
    )

    # For edits: JSON storing pending changes {"field": {"old": v1, "new": v2}}
    pending_changes: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # For deletes: versioned governance-context snapshot captured at request time.
    delete_context_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Risk Hub approval scenario snapshot. Existing/legacy approvals may be null
    # and keep the historical approval-resolution fallback.
    scenario_key: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    scenario_approver_roles: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    # Request details
    requested_by_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)  # Mandatory per user requirement

    # Status tracking
    status: Mapped[ApprovalStatus] = mapped_column(
        SQLEnum(ApprovalStatus, name="approval_status", create_constraint=True).with_variant(
            SQLEnum(ApprovalStatus, name="approval_status", omit_aliases=False), "postgresql"
        ),
        default=ApprovalStatus.PENDING,
        nullable=False,
    )

    # Resolution details
    resolved_by_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Tiered approval fields (for owner-based approval workflow)
    primary_approver_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    primary_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requires_privileged_approval: Mapped[bool] = mapped_column(default=False, nullable=False)
    privileged_approver_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    privileged_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationships - use selectin loading for async compatibility
    requested_by: Mapped["User"] = relationship("User", foreign_keys=[requested_by_id], lazy="selectin")
    resolved_by: Mapped["User"] = relationship("User", foreign_keys=[resolved_by_id], lazy="selectin")
    primary_approver: Mapped["User"] = relationship("User", foreign_keys=[primary_approver_id], lazy="selectin")
    privileged_approver: Mapped["User"] = relationship("User", foreign_keys=[privileged_approver_id], lazy="selectin")
    governed_mutation_proposal: Mapped["GovernedMutationProposal | None"] = relationship(
        "GovernedMutationProposal",
        back_populates="approval_request",
        uselist=False,
        lazy="selectin",
    )

    # Indexes for efficient queries
    __table_args__ = (
        CheckConstraint(
            "(resource_id IS NULL AND resource_type IN ('PROCESS', 'ASSET', 'VENDOR') AND action_type = 'CREATE') "
            "OR (resource_id IS NOT NULL AND NOT "
            "(resource_type IN ('PROCESS', 'ASSET', 'VENDOR') AND action_type = 'CREATE'))",
            name="ck_approval_requests_process_create_resource_identity",
        ),
        Index("ix_approval_resource", "resource_type", "resource_id"),
        Index("ix_approval_requests_status_created_at", "status", "created_at"),
        Index("ix_approval_requested_by", "requested_by_id"),
        Index("ix_approval_action_type", "action_type"),
        Index(
            "ix_approval_requests_primary_approver_pending",
            "primary_approver_id",
            postgresql_where=text("status IN ('PENDING', 'PENDING_PRIVILEGED')"),
            sqlite_where=text("status IN ('PENDING', 'PENDING_PRIVILEGED')"),
        ),
        # Same columns and predicate as migration n8o9p0q1r2s3. 'pending_privileged' is a
        # legacy Postgres enum label, so the predicate is raw SQL, not an Enum comparison.
        Index(
            "ux_approval_pending",
            "resource_type",
            "resource_id",
            "action_type",
            unique=True,
            postgresql_where=text(_PENDING_QUEUE_STATUS_PREDICATE),
            sqlite_where=text(_PENDING_QUEUE_STATUS_PREDICATE),
        ),
    )
