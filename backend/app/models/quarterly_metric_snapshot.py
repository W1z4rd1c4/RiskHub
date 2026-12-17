"""
Quarterly Metric Snapshot model for storing historical quarter-end snapshots.

This enables accurate quarter-over-quarter comparisons for metrics that
represent point-in-time state rather than period-based events.
"""

import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy import Enum as SQLAEnum
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class SnapshotType(str, enum.Enum):
    """Type of metric snapshot."""

    QUARTER_END = "quarter_end"
    MANUAL = "manual"


class QuarterlyMetricSnapshot(Base):
    """
    Stores quarterly metric snapshots for accurate historical comparisons.

    These snapshots capture the state of various metrics at quarter boundaries,
    enabling truthful quarter-over-quarter comparisons for the Risk Committee.
    """

    __tablename__ = "quarterly_metric_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # Quarter identifier (e.g., "2026-Q1")
    quarter: Mapped[str] = mapped_column(String(10), nullable=False)

    # Year and quarter number for easier queries
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    quarter_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-4

    # Snapshot type (quarter_end or manual)
    snapshot_type: Mapped[SnapshotType] = mapped_column(
        SQLAEnum(
            SnapshotType,
            name="snapshottype",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            validate_strings=True,
        ),
        default=SnapshotType.QUARTER_END,
        nullable=False,
    )

    # Timestamp when snapshot was captured
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Department scope (null = global, otherwise specific department)
    department_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # All metric values as JSON for flexibility
    # Structure: { "metric_name": value, ... }
    metrics: Mapped[dict] = mapped_column(JSON, nullable=False)

    # Additional metadata
    captured_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )  # User who triggered manual capture
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)  # Optional notes for manual snapshots

    __table_args__ = (
        # Unique constraint: one snapshot per quarter per department
        Index("ix_quarterly_snapshot_unique", "quarter", "department_id", unique=True),
        # Partial unique index: at most one global (department_id IS NULL) snapshot per quarter
        Index(
            "ux_quarterly_snapshot_global_quarter",
            "quarter",
            unique=True,
            postgresql_where=text("department_id IS NULL"),
            sqlite_where=text("department_id IS NULL"),
        ),
        # Composite index for efficient quarter lookups
        Index("ix_quarterly_snapshot_year_quarter", "year", "quarter_number"),
    )

    def __repr__(self):
        dept = f" (dept={self.department_id})" if self.department_id else " (global)"
        return f"<QuarterlyMetricSnapshot {self.quarter}{dept}>"
