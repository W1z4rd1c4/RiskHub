"""Transactional authorization, credential rotation and individual disconnection."""

from __future__ import annotations

import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.models import User
from app.models.plugin import PluginConnection, PluginCredential, PluginEvent, PluginLinkRequest, PluginPolicy
from app.services.plugin_access import attenuate, baseline, reauthentication_required
from app.services.transaction_boundary import commit_service_transaction

from . import oauth
from .authority import LinkDenied, active, consent_identity, current_actor, digest, reference
from .policy import active_registration
from .registration import Registration


async def configured(db: AsyncSession, settings: Settings, *, lock: bool = False) -> tuple[PluginPolicy, Registration]:
    installation = await active_registration(db, settings, lock=lock)
    if not installation:
        raise LinkDenied
    return installation


def event(
    db: AsyncSession,
    operation: str,
    outcome: str,
    link: PluginConnection | None = None,
    *,
    user_id: int | None = None,
    surface: str = "web",
    target: str | None = None,
) -> PluginEvent:
    audit = PluginEvent(
        user_id=link.user_id if link else user_id,
        connection=link.id if link else None,
        surface=surface,
        operation=operation,
        outcome=outcome,
        target=target,
    )
    db.add(audit)
    return audit


async def denied_browser_request(db: AsyncSession, user_id: int, operation: str) -> None:
    # Never commit partial grant state when recording a refusal.
    await db.rollback()
    event(db, operation, "denied", user_id=user_id)
    await commit_service_transaction(db)


async def begin(db: AsyncSession, settings: Settings, raw: str) -> tuple[str, str]:
    policy, registration = await configured(db, settings, lock=True)
    uri = oauth.authorization_uri(registration, raw)
    key = secrets.token_urlsafe(32)
    now = utc_now()
    await db.execute(
        delete(PluginLinkRequest)
        .execution_options(synchronize_session="fetch")
        .where(PluginLinkRequest.expires_at <= now)
    )
    db.add(
        PluginLinkRequest(
            digest=digest(key),
            epoch=policy.epoch,
            uri=oauth.protect_request(settings, registration, uri),
            expires_at=now + timedelta(minutes=10),
        )
    )
    await commit_service_transaction(db)
    return key, registration.issuer + "/settings?tab=connections"


async def pending(db: AsyncSession, key: str, policy: PluginPolicy, *, lock: bool = False) -> PluginLinkRequest:
    if not key or len(key) > 128:
        raise LinkDenied
    row = await db.get(PluginLinkRequest, digest(key), with_for_update=lock, populate_existing=True)
    if not row or row.epoch != policy.epoch or (coerce_utc(row.expires_at) or utc_now()) <= utc_now():
        raise LinkDenied
    return row


async def decide(
    db: AsyncSession,
    settings: Settings,
    actor: User,
    authorization: str,
    origin: str,
    key: str,
    request_id: str,
    approve: bool,
) -> str:
    policy, registration = await configured(db, settings, lock=True)
    if origin != registration.issuer or not secrets.compare_digest(digest(key), request_id):
        raise LinkDenied
    row = await pending(db, key, policy, lock=True)
    uri = oauth.restore_request(settings, registration, row.uri)
    if approve:
        user, identity = await consent_identity(db, settings, actor, authorization)
        link = PluginConnection(
            id=str(uuid4()),
            user_id=user.id,
            epoch=policy.epoch,
            registration=registration.fingerprint(),
            baseline=baseline(user, policy.blocked),
            identity=identity,
            generation=0,
            expires_at=utc_now() + timedelta(seconds=90),
        )
        adapter = oauth.Validator(registration, link)
        callback = oauth.issue_code(adapter, uri)
        if not adapter.issued:
            raise LinkDenied
        db.add(link)
        await db.flush()
        db.add(adapter.issued)
        event(db, "connection.consent", "approved", link)
    else:
        state = parse_qs(urlsplit(uri).query)["state"][0]
        callback = registration.callback + "?" + urlencode({"error": "access_denied", "state": state})
        event(db, "connection.consent", "cancelled", user_id=actor.id)
    removed = await db.scalar(
        delete(PluginLinkRequest)
        .execution_options(synchronize_session="fetch")
        .where(PluginLinkRequest.digest == row.digest)
        .returning(PluginLinkRequest.digest)
    )
    if not removed:
        await db.rollback()
        raise LinkDenied
    await commit_service_transaction(db)
    # The validated callback has no query of its own. Both consent outcomes
    # already have a query containing state. Identify the exact issuer (RFC 9207).
    return callback + "&" + urlencode({"iss": registration.issuer})


async def issue_tokens(db: AsyncSession, settings: Settings, raw: str, header: str) -> dict:
    policy, registration = await configured(db, settings, lock=True)
    if not oauth.client_authenticated(registration, header):
        raise LinkDenied
    kind, value = oauth.token_request(registration, raw)
    key = digest(value)
    hint = await db.get(PluginCredential, key)
    if not hint or hint.kind != kind:
        raise LinkDenied
    _, link = await current_actor(db, settings, policy, registration, hint.connection_id)
    record = await db.get(PluginCredential, key, with_for_update=True, populate_existing=True)
    if not record or (coerce_utc(record.expires_at) or utc_now()) <= utc_now():
        raise LinkDenied
    # Compare-and-set also protects stores where FOR UPDATE is ignored. A failed
    # exchange rolls this claim back, so a bad verifier cannot consume a code.
    claimed = await db.scalar(
        update(PluginCredential)
        .where(
            PluginCredential.digest == key,
            PluginCredential.connection_id == link.id,
            PluginCredential.generation == link.generation,
            PluginCredential.consumed_at.is_(None),
        )
        .values(consumed_at=utc_now())
        .returning(PluginCredential.digest)
    )
    if claimed is None:
        link.revoked_at, link.revoked_reason = utc_now(), "replay"
        event(db, "connection.exchange", "replay", link, surface="oauth")
        await commit_service_transaction(db)
        raise LinkDenied
    adapter = oauth.Validator(registration, link, record, settings)
    try:
        payload = oauth.exchange(adapter, raw, header)
        if not adapter.issued:
            raise LinkDenied
    except LinkDenied:
        await db.rollback()
        raise
    db.add(adapter.issued)
    await db.execute(
        delete(PluginCredential)
        .execution_options(synchronize_session="fetch")
        .where(
            PluginCredential.connection_id == link.id,
            PluginCredential.expires_at <= utc_now(),
        )
    )
    event(db, "connection.exchange", "linked" if kind == "code" else "renewed", link, surface="oauth")
    await commit_service_transaction(db)
    return payload


async def list_personal(db: AsyncSession, settings: Settings, user: User, key: str) -> dict:
    setup = await active_registration(db, settings)
    rows = (
        await db.scalars(
            select(PluginConnection)
            .where(PluginConnection.user_id == user.id, PluginConnection.generation > 0)
            .order_by(PluginConnection.created_at.desc())
        )
    ).all()
    consent = None
    if setup and key:
        try:
            request = await pending(db, key, setup[0])
            consent = {"request_id": request.digest, "workspace": setup[1].workspace}
        except LinkDenied:
            pass
    return {
        "available": bool(setup),
        "pending": consent,
        "account": user.name,
        "connections": [
            {
                "connection": row.id,
                "reference": reference(row.id),
                "active": bool(setup and active(row, *setup)),
                "created_at": coerce_utc(row.created_at),
                "last_used": coerce_utc(row.last_used),
                "surface": row.surface,
                "permissions": attenuate(row.baseline, baseline(user, setup[0].blocked))["permissions"]
                if setup and active(row, *setup)
                else [],
                "reauthenticate": bool(
                    setup
                    and active(row, *setup)
                    and reauthentication_required(
                        user, attenuate(row.baseline, baseline(user, setup[0].blocked)), setup[0].blocked
                    )
                ),
            }
            for row in rows
        ],
    }


async def disconnect(db: AsyncSession, actor: User, connection_id: str) -> None:
    link = await db.scalar(
        select(PluginConnection)
        .where(PluginConnection.user_id == actor.id, PluginConnection.id == connection_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not link:
        raise LinkDenied
    if not link.revoked_at:
        link.revoked_at, link.revoked_reason = utc_now(), "disconnect"
        event(db, "connection.disconnect", "revoked", link)
        await commit_service_transaction(db)
