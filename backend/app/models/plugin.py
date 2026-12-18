"""Private integration state, separate from the business-admin configuration store."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, Text, true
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


class PluginLinkRequest(Base):
    """Short-lived browser binding. Only a digest of its cookie is retained."""

    __tablename__ = "plugin_link_requests"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    epoch: Mapped[str] = mapped_column(String(36))
    uri: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PluginConnection(Base):
    __tablename__ = "plugin_connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    epoch: Mapped[str] = mapped_column(String(36), index=True)
    registration: Mapped[str] = mapped_column(String(64))
    identity: Mapped[str] = mapped_column(String(64))
    baseline: Mapped[dict] = mapped_column(JSON)
    generation: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    surface: Mapped[str | None] = mapped_column(String(16))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(32))


class PluginCredential(Base):
    """Single-use authorization code or rotating refresh credential."""

    __tablename__ = "plugin_credentials"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("plugin_connections.id", ondelete="CASCADE"), index=True)
    generation: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(12))
    challenge: Mapped[str | None] = mapped_column(String(43))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PluginInteraction(Base):
    """Short-lived replay barrier for trusted interactive requests."""

    __tablename__ = "plugin_interactions"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PluginPlan(Base):
    """Short-lived protected review material and a durable, content-free disposition."""

    __tablename__ = "plugin_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("plugin_connections.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(index=True)
    surface: Mapped[str] = mapped_column(String(16))
    fingerprint: Mapped[str] = mapped_column(String(64))
    authority: Mapped[str] = mapped_column(String(64))
    material: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    presented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __mapper_args__ = {"version_id_col": revision}


class PluginReceipt(Base):
    """One immutable business outcome recorded inside the same commit as its effect."""

    __tablename__ = "plugin_receipts"

    plan_id: Mapped[str] = mapped_column(ForeignKey("plugin_plans.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    operation: Mapped[str] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(32))
    result: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
