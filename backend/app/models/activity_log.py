"""Activity log model for tracking all system changes."""

from datetime import datetime
from enum import Enum as PyEnum
from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text, event
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.datetime_utils import utc_now
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.department import Department
    from app.models.user import User


class ActivityAction(str, PyEnum):
    """Type of action performed."""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    ARCHIVE = "archive"
    APPROVE = "approve"
    REJECT = "reject"
    ESCALATE = "escalate"  # Approval escalated to privileged tier
    STATUS_CHANGE = "status_change"
    LINK = "link"
    UNLINK = "unlink"
    LOGIN = "login"
    FAILED_LOGIN = "failed_login"
    REFRESH = "refresh"
    FAILED_REFRESH = "failed_refresh"
    LOGOUT = "logout"
    LOGOUT_ALL = "logout_all"
    CANCEL = "cancel"


class ActivityEntityType(str, PyEnum):
    """Type of entity being tracked."""

    RISK = "risk"
    CONTROL = "control"
    KRI = "kri"
    RISK_QUESTIONNAIRE = "risk_questionnaire"
    VENDOR = "vendor"
    VENDOR_LINK = "vendor_link"
    VENDOR_CONTRACT = "vendor_contract"
    VENDOR_SUB_OUTSOURCING = "vendor_sub_outsourcing"
    PROCESS = "process"
    PROCESS_LINK = "process_link"
    ASSET = "asset"
    ASSET_LINK = "asset_link"
    THREAT = "threat"
    THREAT_LINK = "threat_link"
    RISK_LINK = "risk_link"
    # Reserved: vendor extended domains are parked until the DORA feature set ships.
    VENDOR_ASSESSMENT = "vendor_assessment"
    VENDOR_INCIDENT = "vendor_incident"
    VENDOR_SLA = "vendor_sla"
    VENDOR_REMEDIATION = "vendor_remediation"
    ISSUE = "issue"
    ISSUE_REMEDIATION = "issue_remediation"
    ISSUE_EXCEPTION = "issue_exception"
    USER = "user"
    DEPARTMENT = "department"
    APPROVAL = "approval"
    CONTROL_EXECUTION = "control_execution"
    KRI_VALUE = "kri_value"
    CONTROL_RISK_LINK = "control_risk_link"
    ROLE = "role"
    CONFIG = "config"


class ActivityLog(Base):
    """
    Tracks all changes in the system for compliance and auditing.

    Each entry represents a single action (create/update/delete) on an entity.
    Entries are immutable - once created, they cannot be modified.
    """

    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # What entity was affected
    entity_type: Mapped[str] = mapped_column(
        # length=64 mirrors the w0x1y2z3a4b5 widening migration: non-native
        # Enum persistence stores member NAMES, and an implicit length sizes
        # the VARCHAR to the longest CURRENT member — silently truncating on
        # Postgres once a longer member ships (the #45 sub-outsourcing 500s).
        SAEnum(ActivityEntityType, name="activity_entity_type", native_enum=False, validate_strings=True, length=64),
        nullable=False,
    )
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    entity_name: Mapped[str] = mapped_column(String(255), nullable=False)  # Snapshot for display

    # What action was performed
    action: Mapped[str] = mapped_column(
        SAEnum(ActivityAction, name="activity_action", native_enum=False, validate_strings=True, length=64),
        nullable=False,
        index=True,
    )

    # Who performed the action
    actor_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)  # Snapshot

    # Department scoping (for access control filtering)
    department_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("departments.id"), nullable=True)

    # Change details (for updates: {field: {old: value, new: value}})
    changes: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Human-readable description
    description: Mapped[str] = mapped_column(Text, nullable=False)

    # Timestamp (immutable)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)

    # Relationships
    actor: Mapped[Optional["User"]] = relationship("User", foreign_keys=[actor_id])
    department: Mapped["Department"] = relationship("Department", foreign_keys=[department_id])

    # Composite indexes for common queries
    __table_args__ = (
        Index("ix_activity_entity", "entity_type", "entity_id"),
        Index("ix_activity_actor_date", "actor_id", "created_at"),
        Index("ix_activity_dept_date", "department_id", "created_at"),
        Index("ix_activity_logs_entity_type_created_at", "entity_type", "created_at"),
    )


@event.listens_for(ActivityLog, "before_update", propagate=True)
def _prevent_activity_log_update(mapper, connection, target) -> None:
    raise ValueError("ActivityLog is append-only")


@event.listens_for(ActivityLog, "before_delete", propagate=True)
def _prevent_activity_log_delete(mapper, connection, target) -> None:
    raise ValueError("ActivityLog is append-only")
