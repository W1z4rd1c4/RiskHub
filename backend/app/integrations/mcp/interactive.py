"""Authenticated interactive calls. Client- or model-supplied metadata conveys no authority."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.models import User
from app.models.plugin import PluginConnection, PluginInteraction, PluginPolicy

from .authority import LinkDenied, current_actor, digest
from .oauth import decode_access
from .registration import Registration


@dataclass(frozen=True)
class Invocation:
    actor: User
    link: PluginConnection
    surface: str
    registration: Registration
    policy: PluginPolicy
    request_hash: str
    settings: Settings
    access_expires: int = 0
    host_allowed: bool = False
    presented: str | None = None
    confirmed: str | None = None


def verify_interaction(config: Registration, raw: str, access: str, request_hash: str) -> dict:
    try:
        if not raw or len(raw) > 4096:
            raise LinkDenied
        claims = jwt.decode(
            raw,
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(config.interaction_key)),
            algorithms=["EdDSA"],
            issuer=config.workspace,
            audience=config.resource,
            options={"strict_aud": True, "require": ["iss", "aud", "iat", "exp", "jti"]},
        )
        if (
            claims.get("purpose") != "riskhub_interactive"
            or claims.get("interactive") is not True
            or claims.get("announced") is not True
            or claims.get("surface") not in {"chatgpt", "codex"}
            or claims.get("client_id") != config.client_id
            or claims.get("access_sha256") != digest(access)
            or claims.get("body_sha256") != request_hash
            or not re.fullmatch(r"[a-zA-Z0-9_-]{20,128}", claims["jti"])
            or type(claims["iat"]) is not int
            or type(claims["exp"]) is not int
            or not 0 < claims["exp"] - claims["iat"] <= 60
        ):
            raise LinkDenied
        return claims
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise LinkDenied from exc


async def authenticate(
    db: AsyncSession,
    settings: Settings,
    policy: PluginPolicy,
    registration: Registration,
    authorization: str,
    proof: str,
    body: bytes,
) -> Invocation:
    scheme, _, access = authorization.partition(" ")
    if scheme.lower() != "bearer" or not access or len(access) > 4096:
        raise LinkDenied
    claims = decode_access(settings, registration, access)
    request_hash = hashlib.sha256(body).hexdigest()
    evidence = verify_interaction(registration, proof, access, request_hash)
    user, link = await current_actor(db, settings, policy, registration, claims["sub"])
    if claims["generation"] != link.generation or not link.generation:
        raise LinkDenied
    now = utc_now()
    await db.execute(
        delete(PluginInteraction)
        .execution_options(synchronize_session="fetch")
        .where(PluginInteraction.expires_at <= now)
    )
    db.add(
        PluginInteraction(
            digest=digest(evidence["jti"]),
            expires_at=datetime.fromtimestamp(evidence["exp"], tz=UTC),
        )
    )
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise LinkDenied from exc
    link.last_used = now
    link.surface = evidence["surface"]
    return Invocation(
        user,
        link,
        evidence["surface"],
        registration,
        policy,
        request_hash,
        settings,
        min(claims["exp"], evidence["exp"]),
        evidence.get("host_allowed") is True,
        evidence.get("presented_sha256"),
        evidence.get("confirmed_sha256"),
    )
