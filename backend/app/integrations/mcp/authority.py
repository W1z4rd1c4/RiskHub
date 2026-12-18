"""Current account binding and delegated scope. A browser session and a grant have different lifetimes."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.identity_policy import can_authenticate_user
from app.core.local_session import native_identity_selected
from app.core.security import TokenDecodeError, decode_access_token
from app.core.user_query_options import user_selectinload_options
from app.models import LocalAuthFactor, User
from app.models.plugin import PluginConnection, PluginPolicy
from app.services._auth_session_workflow.authority import lock_session_user
from app.services._local_auth.common import local_user_ready
from app.services._local_auth.factor_policy import evaluate_factor_policy
from app.services._local_auth.sessions import validate_native_session
from app.services.identity_installation import IdentityBindingError, validate_installation_binding
from app.services.plugin_access import attenuate, baseline

from .registration import Registration


class LinkDenied(Exception):
    """No connection identity or secret is carried to the client."""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def reference(identifier: str) -> str:
    """A stable display label shared by the personal and admin screens."""
    return "RH-" + digest(identifier)[:10].upper()


async def load_session_user(db: AsyncSession, *, user_id: int) -> User | None:
    """Load the user with full authorization relationships without taking FOR UPDATE."""
    return (
        await db.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def identity_binding(db: AsyncSession, settings: Settings, user: User) -> str:
    try:
        installation = await validate_installation_binding(db, settings=settings)
    except IdentityBindingError as exc:
        raise LinkDenied from exc
    if not can_authenticate_user(user, settings=settings) or not user.role or not user.role.is_active:
        raise LinkDenied
    if native_identity_selected(settings):
        if not local_user_ready(user):
            raise LinkDenied
        factor = await db.get(LocalAuthFactor, user.id, populate_existing=True)
        policy = evaluate_factor_policy(settings.local_mfa_policy, factor)
        if not policy.satisfied:
            raise LinkDenied
        identity = factor.generation if policy.confirmed and factor else "password"
    elif settings.auth_mode == "microsoft_sso" and user.external_id and not user.local_enrollment_state:
        identity = f"{installation.tenant_id}:{user.external_id}"
    else:
        raise LinkDenied
    return digest(f"{installation.installation_id}:{settings.auth_mode}:{user.id}:{identity}")


async def consent_identity(db: AsyncSession, settings: Settings, actor: User, authorization: str) -> tuple[User, str]:
    """The normal bearer dependency has already enforced native session and MFA policy."""
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value:
        raise LinkDenied
    user = await lock_session_user(db, user_id=actor.id)
    if not user:
        raise LinkDenied
    identity = await identity_binding(db, settings, user)
    try:
        claims = decode_access_token(value, settings=settings)
        if claims.get("user_id") != user.id or claims.get("token_version") != user.token_version:
            raise LinkDenied
        if native_identity_selected(settings):
            context = await validate_native_session(db, settings=settings, user=user, payload=claims)
            when = context.authenticated_at
        else:
            if claims.get("entra_subject") != digest(f"{settings.entra_tenant_id}:{user.external_id}"):
                raise LinkDenied
            stamp = claims.get("entra_sign_in")
            if type(stamp) is not int:
                raise LinkDenied
            when = datetime.fromtimestamp(stamp, tz=UTC)
        if not timedelta() <= utc_now() - when <= timedelta(minutes=10):
            raise LinkDenied
        previous = await db.scalars(
            select(PluginConnection.baseline).where(
                PluginConnection.user_id == user.id,
                PluginConnection.expires_at > utc_now(),
            )
        )
        if any(grant.get("changed", 0) >= int(when.timestamp()) for grant in previous):
            raise LinkDenied
    except (TokenDecodeError, ValueError, OverflowError, OSError) as exc:
        raise LinkDenied from exc
    return user, identity


def active(link: PluginConnection, policy: PluginPolicy, registration: Registration) -> bool:
    expires = coerce_utc(link.expires_at)
    return bool(
        policy.enabled
        and policy.epoch == link.epoch
        and link.revoked_at is None
        and expires
        and expires > utc_now()
        and link.registration == registration.fingerprint()
    )


async def current_actor(
    db: AsyncSession,
    settings: Settings,
    policy: PluginPolicy,
    registration: Registration,
    connection_id: str,
    *,
    lock: bool = True,
) -> tuple[User, PluginConnection]:
    # OAuth exchanges (lock=True) lock User -> PluginConnection without entering
    # Wave 4A advisory locks. Interactive tool calls and previews use lock=False
    # so User/PluginConnection row locks never invert Wave 4A advisory locks.
    hint = await db.get(PluginConnection, connection_id)
    if not hint:
        raise LinkDenied
    if lock:
        user = await lock_session_user(db, user_id=hint.user_id)
        link = await db.get(PluginConnection, connection_id, with_for_update=True, populate_existing=True)
    else:
        user = await load_session_user(db, user_id=hint.user_id)
        link = await db.get(PluginConnection, connection_id, populate_existing=True)
    if not user or not link or link.user_id != user.id or not active(link, policy, registration):
        raise LinkDenied
    if link.identity != await identity_binding(db, settings, user):
        raise LinkDenied
    attenuated = attenuate(link.baseline, baseline(user, policy.blocked))
    if lock:
        link.baseline = attenuated
    else:
        if attenuated != link.baseline:
            db.info.setdefault("_attenuated_connections", set()).add(link.id)
        set_committed_value(link, "baseline", attenuated)
    return user, link


def _is_lock_not_available(exc: DBAPIError) -> bool:
    orig = exc.orig
    if orig is None:
        return False
    return getattr(orig, "sqlstate", None) == "55P03" or getattr(orig, "pgcode", None) == "55P03"


async def verify_actor_for_commit(
    db: AsyncSession,
    *,
    settings: Settings,
    policy: PluginPolicy,
    registration: Registration,
    user_id: int,
    connection_id: str,
    generation: int,
    expected_baseline: dict,
    terminal: bool = False,
) -> User:
    """Re-verify actor and connection authority at step release using FOR SHARE NOWAIT.

    FOR SHARE allows concurrent calls by the same actor/connection while conflicting
    with FOR UPDATE identity/session/connection writers. NOWAIT fails closed immediately
    instead of waiting behind a concurrent account writer and forming a deadlock cycle.
    """
    try:
        async with db.begin_nested():
            with db.no_autoflush:
                user = (
                    await db.execute(
                        select(User)
                        .options(*user_selectinload_options(include_permissions=True))
                        .where(User.id == user_id)
                        .with_for_update(of=User, read=True, nowait=True)
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                link = await db.get(
                    PluginConnection,
                    connection_id,
                    with_for_update={"read": True, "nowait": True},
                    populate_existing=True,
                )
    except DBAPIError as exc:
        if _is_lock_not_available(exc):
            raise LinkDenied from exc
        raise
    with db.no_autoflush:
        if not user or not link or link.user_id != user.id or link.generation != generation or not link.generation:
            raise LinkDenied
        if link.identity != await identity_binding(db, settings, user):
            raise LinkDenied
        if terminal:
            expires = coerce_utc(link.expires_at)
            if link.revoked_at is not None or not expires or expires <= utc_now():
                raise LinkDenied
            return user
        if not active(link, policy, registration):
            raise LinkDenied
        if attenuate(link.baseline, baseline(user, policy.blocked)) != expected_baseline:
            raise LinkDenied
    return user


async def touch_connection(
    db: AsyncSession,
    *,
    connection_id: str,
    surface: str,
    attenuated_baseline: dict,
) -> None:
    """Persist connection last_used/surface (and any attenuated baseline) after tool work finishes."""
    now = utc_now()
    attenuated_ids = db.info.get("_attenuated_connections")
    try:
        async with db.begin_nested():
            with db.no_autoflush:
                link = (
                    await db.execute(
                        select(PluginConnection)
                        .where(
                            PluginConnection.id == connection_id,
                            PluginConnection.revoked_at.is_(None),
                        )
                        .with_for_update(nowait=True)
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
            if not link:
                if isinstance(attenuated_ids, set):
                    attenuated_ids.discard(connection_id)
                return
            link.last_used = now
            link.surface = surface
            if isinstance(attenuated_ids, set) and connection_id in attenuated_ids:
                link.baseline = attenuate(link.baseline, attenuated_baseline)
                attenuated_ids.discard(connection_id)
            await db.flush()
    except DBAPIError as exc:
        if _is_lock_not_available(exc):
            if isinstance(attenuated_ids, set):
                attenuated_ids.discard(connection_id)
            return
        raise
