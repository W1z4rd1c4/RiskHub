from __future__ import annotations

import secrets
from datetime import timedelta
from http import HTTPStatus

from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.external_identity_policy import sso_enabled
from app.core.identity_policy import can_authenticate_user
from app.core.logging import get_logger
from app.core.tokens import get_sso_challenge_cookie
from app.schemas.auth import SsoExchangeRequest, SsoStartRequest, SsoStartResponse
from app.services._auth_session_workflow.authority import lock_session_user
from app.services.sso_challenge_store import SsoChallenge
from app.services.sso_token_service import VerifiedIdentity

from .contracts import (
    SESSION_RENEWAL_MINIMUM_SECONDS,
    SessionCookiePlan,
    SsoExchangeResolution,
    SsoFailure,
    SsoSessionOutcome,
    SsoStartResolution,
    sso_session_outcome,
)
from .jit import resolve_jit_user, sync_sso_user_profile
from .sso_identity import log_failed_sso, verify_sso_identity

logger = get_logger("auth.sso.challenges")
_CHALLENGE_STORE_ERRORS = (RedisError, TimeoutError, OSError)


def _sanitize_return_to(value: str | None) -> str:
    if not value:
        return "/"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return "/"
    normalized = value.replace("\\", "/").strip()
    if not normalized:
        return "/"
    if normalized.startswith("/") and not normalized.startswith("//"):
        return normalized
    return "/"


def _challenge_failure(
    *,
    status_code: int,
    code: str,
    detail: str,
) -> SsoFailure:
    return SsoFailure(status_code=status_code, detail=detail, code=code, clear_challenge_cookie=True)


def _challenge_store_unavailable_failure() -> SsoFailure:
    return SsoFailure(
        status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        detail="SSO challenge store unavailable.",
        code="SSO_CHALLENGE_UNAVAILABLE",
    )


async def _rollback_if_in_transaction(db: AsyncSession) -> None:
    if db.in_transaction():
        await db.rollback()


async def _verify_sso_identity(
    *,
    payload: SsoExchangeRequest,
    settings: Settings,
    db: AsyncSession,
    token_verifier=None,
):
    if token_verifier is not None:
        return await verify_sso_identity(
            payload=payload,
            settings=settings,
            db=db,
            identity_verifier=token_verifier,
        )
    return await verify_sso_identity(payload=payload, settings=settings, db=db)


async def _consume_sso_challenge_cookie(
    *,
    request: Request,
    payload: SsoExchangeRequest,
    db: AsyncSession,
) -> tuple[SsoChallenge | None, SsoFailure | None]:
    challenge_id = get_sso_challenge_cookie(request)
    if not challenge_id:
        await log_failed_sso(db, entity_name="sso", description="Failed SSO login: challenge missing")
        return None, _challenge_failure(
            status_code=HTTPStatus.UNAUTHORIZED,
            code="SSO_CHALLENGE_MISSING",
            detail="SSO login challenge missing or expired.",
        )

    challenge_store = getattr(request.app.state, "sso_challenge_store", None)
    if challenge_store is None:
        return None, _challenge_store_unavailable_failure()

    try:
        challenge = await challenge_store.consume(challenge_id)
    except _CHALLENGE_STORE_ERRORS as exc:
        logger.warning("sso_challenge_store_consume_failed", error_type=type(exc).__name__)
        return None, _challenge_store_unavailable_failure()

    if challenge is None:
        await log_failed_sso(db, entity_name="sso", description="Failed SSO login: challenge expired")
        return None, _challenge_failure(
            status_code=HTTPStatus.UNAUTHORIZED,
            code="SSO_CHALLENGE_EXPIRED",
            detail="SSO login challenge expired or was already used.",
        )

    if not secrets.compare_digest(payload.state, challenge.state):
        await log_failed_sso(db, entity_name="sso", description="Failed SSO login: state mismatch")
        return None, _challenge_failure(
            status_code=HTTPStatus.UNAUTHORIZED,
            code="SSO_STATE_MISMATCH",
            detail="SSO state mismatch.",
        )

    return challenge, None


async def _verify_sso_challenge_nonce(
    *,
    challenge: SsoChallenge,
    identity: VerifiedIdentity,
    db: AsyncSession,
) -> SsoFailure | None:
    if not identity.nonce:
        await log_failed_sso(db, entity_name=identity.email or "unknown", description="Failed SSO login: nonce missing")
        return _challenge_failure(
            status_code=HTTPStatus.UNAUTHORIZED,
            code="SSO_NONCE_MISSING",
            detail="SSO token missing nonce claim.",
        )

    if not secrets.compare_digest(identity.nonce, challenge.nonce):
        await log_failed_sso(
            db, entity_name=identity.email or "unknown", description="Failed SSO login: nonce mismatch"
        )
        return _challenge_failure(
            status_code=HTTPStatus.UNAUTHORIZED,
            code="SSO_NONCE_MISMATCH",
            detail="SSO nonce mismatch.",
        )
    return None


async def resolve_sso_start(
    *,
    payload: SsoStartRequest,
    request: Request,
    settings: Settings,
) -> SsoStartResolution:
    if not sso_enabled(settings):
        return SsoStartResolution(
            failure=SsoFailure(status_code=HTTPStatus.FORBIDDEN, detail="SSO is not enabled.", code="SSO_DISABLED")
        )

    challenge_store = getattr(request.app.state, "sso_challenge_store", None)
    if challenge_store is None:
        return SsoStartResolution(failure=_challenge_store_unavailable_failure())

    ttl_seconds = max(int(settings.auth_sso_challenge_ttl_seconds), SESSION_RENEWAL_MINIMUM_SECONDS)
    existing_challenge_id = get_sso_challenge_cookie(request)
    if existing_challenge_id:
        try:
            await challenge_store.delete(existing_challenge_id)
        except _CHALLENGE_STORE_ERRORS as exc:
            logger.warning("sso_challenge_store_delete_failed", error_type=type(exc).__name__)
            return SsoStartResolution(failure=_challenge_store_unavailable_failure())

    issued_at = utc_now()
    challenge = SsoChallenge(
        challenge_id=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        state=secrets.token_urlsafe(32),
        return_to=_sanitize_return_to(payload.return_to),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(seconds=ttl_seconds),
    )
    try:
        await challenge_store.store(challenge)
    except _CHALLENGE_STORE_ERRORS as exc:
        logger.warning("sso_challenge_store_store_failed", error_type=type(exc).__name__)
        return SsoStartResolution(failure=_challenge_store_unavailable_failure())
    return SsoStartResolution(
        response=SsoStartResponse(nonce=challenge.nonce, state=challenge.state, expires_in=ttl_seconds),
        challenge_id=challenge.challenge_id,
        max_age=ttl_seconds,
    )


async def resolve_sso_exchange(
    *,
    payload: SsoExchangeRequest,
    request: Request,
    db: AsyncSession,
    settings: Settings,
    token_verifier=None,
) -> SsoExchangeResolution:
    if not sso_enabled(settings):
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            failure=SsoFailure(status_code=HTTPStatus.FORBIDDEN, detail="SSO is not enabled.", code="SSO_DISABLED"),
        )

    # Validate & consume the browser-bound challenge cookie and state BEFORE
    # verifying the ID token so unauthenticated requests cannot trigger JWKS refreshes.
    challenge, challenge_error = await _consume_sso_challenge_cookie(
        request=request,
        payload=payload,
        db=db,
    )
    if challenge_error is not None or challenge is None:
        is_unavailable = (
            challenge_error is not None and challenge_error.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        )
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(
                status="blocked" if is_unavailable else "challenge_expired",
                cookie_plan=SessionCookiePlan(action="none" if is_unavailable else "clear_refresh"),
            ),
            failure=challenge_error or _challenge_store_unavailable_failure(),
            clear_challenge_cookie=bool(challenge_error and challenge_error.clear_challenge_cookie),
        )

    identity, error_response = await _verify_sso_identity(
        payload=payload,
        settings=settings,
        db=db,
        token_verifier=token_verifier,
    )
    if error_response is not None:
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            failure=error_response,
            clear_challenge_cookie=True,
        )
    if identity is None:
        raise AssertionError("SSO exchange requires a resolved identity")

    nonce_error = await _verify_sso_challenge_nonce(
        challenge=challenge,
        identity=identity,
        db=db,
    )
    if nonce_error is not None:
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(
                status="challenge_expired",
                cookie_plan=SessionCookiePlan(action="clear_refresh"),
            ),
            identity=identity,
            failure=nonce_error,
            clear_challenge_cookie=nonce_error.clear_challenge_cookie,
        )
    post_login_redirect_to = challenge.return_to

    user, resolution_error = await resolve_jit_user(db=db, identity=identity, settings=settings)
    if resolution_error is not None:
        await _rollback_if_in_transaction(db)
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            identity=identity,
            failure=resolution_error,
            clear_challenge_cookie=True,
        )
    if user is None:
        await _rollback_if_in_transaction(db)
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            identity=identity,
            failure=SsoFailure(
                status_code=HTTPStatus.FORBIDDEN,
                detail="User not provisioned",
                code="SSO_USER_NOT_PROVISIONED",
            ),
            clear_challenge_cookie=True,
        )

    expected_version = user.token_version
    user = await lock_session_user(db, user_id=user.id)
    if user is None or user.token_version != expected_version:
        await _rollback_if_in_transaction(db)
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            identity=identity,
            failure=SsoFailure(
                status_code=HTTPStatus.UNAUTHORIZED,
                detail="Session authority changed; sign in again",
                code="SSO_AUTHORITY_CHANGED",
            ),
            clear_challenge_cookie=True,
        )

    if not can_authenticate_user(user, settings=settings):
        await _rollback_if_in_transaction(db)
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            user=user,
            identity=identity,
            failure=SsoFailure(
                status_code=HTTPStatus.FORBIDDEN,
                detail="User account is inactive",
                code="USER_INACTIVE",
            ),
            clear_challenge_cookie=True,
        )

    profile_sync_error = await sync_sso_user_profile(db, user=user, identity=identity)
    if profile_sync_error is not None:
        await _rollback_if_in_transaction(db)
        return SsoExchangeResolution(
            outcome=SsoSessionOutcome(status="blocked", cookie_plan=SessionCookiePlan(action="none")),
            user=user,
            identity=identity,
            failure=profile_sync_error,
            clear_challenge_cookie=True,
        )

    now = utc_now()
    outcome = sso_session_outcome(
        now=now,
        identity_expires_at=identity.expires_at,
        settings=settings,
        renewal_minimum_seconds=SESSION_RENEWAL_MINIMUM_SECONDS,
    )
    if outcome.status == "token_expired" and outcome.audit_plan is not None:
        await log_failed_sso(
            db,
            entity_name=identity.email or "unknown",
            description="Failed SSO login: token lifetime too short for local session",
        )
    if outcome.status == "token_expired":
        await _rollback_if_in_transaction(db)
        return SsoExchangeResolution(
            outcome=outcome,
            user=user,
            identity=identity,
            failure=SsoFailure(
                status_code=outcome.status_code or HTTPStatus.UNAUTHORIZED,
                detail=outcome.detail or "SSO token expired",
                code=outcome.code or "SSO_TOKEN_EXPIRED",
                clear_challenge_cookie=True,
            ),
            clear_challenge_cookie=True,
            now=now,
        )

    return SsoExchangeResolution(
        outcome=outcome,
        user=user,
        identity=identity,
        post_login_redirect_to=post_login_redirect_to,
        clear_challenge_cookie=True,
        now=now,
    )
