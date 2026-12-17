"""Private integration state, separate from the business-admin configuration store."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.datetime_utils import utc_now
from app.db.base import Base


class PluginPolicy(Base):
    __tablename__ = "plugin_policy"
    __table_args__ = (CheckConstraint("id = 1", name="ck_plugin_policy_singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    revision: Mapped[int] = mapped_column(default=1)
    epoch: Mapped[str] = mapped_column(String(36), default=lambda: str(uuid4()))
    approved_registration: Mapped[str | None] = mapped_column(String(64))
    blocked: Mapped[list[str]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __mapper_args__ = {"version_id_col": revision}


class PluginEvent(Base):
    __tablename__ = "plugin_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    correlation: Mapped[str] = mapped_column(String(36), default=lambda: str(uuid4()), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    user_id: Mapped[int | None] = mapped_column(index=True)
    connection: Mapped[str | None] = mapped_column(String(36), index=True)
    surface: Mapped[str] = mapped_column(String(16))
    operation: Mapped[str] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(32))
    target: Mapped[str | None] = mapped_column(String(128))
