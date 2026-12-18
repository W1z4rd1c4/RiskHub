"""Only the audience-bound plan and receipts may carry temporary business data."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import timedelta
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.models.plugin import PluginPlan, PluginReceipt

from .binding import Unavailable
from .interactive import Invocation

LIFETIME = timedelta(minutes=10)


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _key(settings: Settings, purpose: bytes) -> bytes:
    return hmac.digest(settings.secret_key.encode(), b"RiskHub change plan v1 " + purpose, "sha256")


def protect(settings: Settings, purpose: str, data: dict) -> str:
    cipher = Fernet(base64.urlsafe_b64encode(_key(settings, b"cipher")))
    return cipher.encrypt(canonical({"purpose": purpose, "data": data})).decode("ascii")


def restore(settings: Settings, purpose: str, encrypted: str | None) -> dict:
    if not encrypted:
        raise Unavailable
    cipher = Fernet(base64.urlsafe_b64encode(_key(settings, b"cipher")))
    try:
        envelope = json.loads(cipher.decrypt(encrypted.encode(), ttl=int(LIFETIME.total_seconds())))
    except (InvalidToken, ValueError) as exc:
        raise Unavailable from exc
    if envelope["purpose"] != purpose:
        raise Unavailable
    return envelope["data"]


def private_reference(settings: Settings, purpose: str, identifier: int) -> str:
    """Short labels for recipients whose directory entries need separate permission."""
    mac = hmac.digest(_key(settings, b"recipient"), canonical([purpose, identifier]), "sha256")
    return "RH-" + mac.hex()[:12].upper()


def browser_proof(settings: Settings, plan: PluginPlan, bearer: str) -> str:
    return hmac.digest(
        _key(settings, b"browser"), canonical([plan.id, plan.fingerprint, bearer, plan.revision]), "sha256"
    ).hex()


def binding(context: Invocation) -> str:
    return digest(
        [
            context.link.id,
            context.surface,
            context.actor.id,
            context.link.identity,
            context.registration.fingerprint(),
            context.policy.epoch,
            context.policy.revision,
            context.link.baseline,
        ]
    )


async def expire_material(db: AsyncSession) -> None:
    expired = select(PluginPlan.id).where(PluginPlan.expires_at <= utc_now(), PluginPlan.material.is_not(None))
    await db.execute(
        update(PluginReceipt)
        .where(PluginReceipt.plan_id.in_(expired))
        .values(result=None)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(PluginPlan)
        .where(PluginPlan.id.in_(expired))
        .values(material=None)
        .execution_options(synchronize_session="fetch")
    )
