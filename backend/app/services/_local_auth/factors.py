"""Password challenges, MFA enrollment, one-time factors and recent-auth proofs."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

import pyotp
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import coerce_utc, utc_now
from app.core.email import email_equals, normalize_email
from app.core.exceptions import AuthorizationError, ValidationError
from app.core.local_session import LocalSessionContext
from app.core.password_policy import run_password_work, validate_local_password
from app.core.production_contract import LOCAL_CHALLENGE_TTL_SECONDS
from app.core.security import get_password_hash, password_hash_needs_update, verify_password_or_dummy
from app.core.user_query_options import user_selectinload_options
from app.models import LocalAuthFactor, LocalAuthGrant, LocalAuthRecoveryCode, User
from app.models.activity_log import ActivityAction
from app.schemas.local_auth import (
    ActionProofResponse,
    FactorEnrollmentResponse,
    FactorSetupResponse,
    LocalAuthChallenge,
    RecentAuthenticationRequest,
)
from app.services._auth_session_workflow.authority import invalidate_user_sessions, lock_session_user

from .artifacts import consume_grant, failed_factor, issue_grant, read_grant, revoke_grants
from .bootstrap_progress import complete_bootstrap_target
from .common import NativeContext, atomic_local_work, audit_local, commit_local, invalid_proof, local_user_ready
from .factor_policy import evaluate_factor_policy


async def _release_clean_read_transaction(db: AsyncSession, label: str) -> None:
    sync_session = getattr(db, "sync_session", None)
    if (
        getattr(sync_session, "join_transaction_mode", None) != "create_savepoint"
        and db.in_transaction()
        and not db.in_nested_transaction()
        and not db.new
        and not db.dirty
        and not db.deleted
    ):
        await commit_local(db, label)


async def begin_password_login(
    db: AsyncSession, ctx: NativeContext, *, email: str, password: str, browser: str
) -> LocalAuthChallenge | CompletedLocalAuthentication:
    account = normalize_email(email) or ""
    await ctx.limiter.require("password-source", ctx.source, 30, 900)
    if await ctx.limiter.password_locked(account):
        # The same response is used for absent and present accounts.
        raise invalid_proof()
    async with atomic_local_work(db):
        user = (
            await db.execute(
                select(User)
                .options(*user_selectinload_options(include_permissions=True))
                .where(email_equals(User.email, account))
            )
        ).scalar_one_or_none()
        user_id = user.id if user else None
        verified_hash = user.hashed_password if user else None
        version = user.token_version if user else None
        user_ready = bool(user is not None and (local_user_ready(user) or local_user_ready(user, enrollment=True)))
        await _release_clean_read_transaction(db, "login_read")

        def verify_and_upgrade() -> tuple[bool, str | None]:
            valid = verify_password_or_dummy(password, verified_hash)
            upgraded = None
            if valid and verified_hash and password_hash_needs_update(verified_hash):
                try:
                    validate_local_password(password, additions_file=ctx.settings.local_password_blocklist_file)
                except ValidationError:
                    return False, None
                upgraded = get_password_hash(password)
            return valid, upgraded

        valid, upgraded = await run_password_work(verify_and_upgrade)
        if not valid or user_id is None or not user_ready:
            await ctx.limiter.password_failed(account)
            await audit_local(db, None, "local_login_failed", action=ActivityAction.FAILED_LOGIN)
            await commit_local(db, "login_failed")
            raise invalid_proof()
        await ctx.limiter.password_succeeded(account)
        user = await lock_session_user(db, user_id=user_id)
        if (
            user is None
            or user.token_version != version
            or user.hashed_password != verified_hash
            or not (local_user_ready(user) or local_user_ready(user, enrollment=True))
            or not user.role.is_active
        ):
            raise invalid_proof()
        if upgraded:
            user.hashed_password = upgraded  # same credential, not a version-advancing change
        factor = await db.get(LocalAuthFactor, user.id)
        policy = evaluate_factor_policy(ctx.settings.local_mfa_policy, factor)
        confirmed = policy.confirmed
        enrolling = not confirmed
        if policy.enrollment_completes_without_factor:
            if local_user_ready(user, enrollment=True):
                user.local_enrollment_state, user.is_active = "enrolled", True
                await complete_bootstrap_target(db, user)
            await audit_local(db, user, "local_password_login_completed", actor=user, action=ActivityAction.LOGIN)
            # The caller commits the authority recheck and shared session issuance together.
            return CompletedLocalAuthentication(
                user, LocalSessionContext.completed(factor_generation=None, installation_id=ctx.installation_id)
            )
        purpose = "enrollment" if enrolling else "mfa"
        _, raw = await issue_grant(
            db,
            ctx,
            user,
            purpose,
            LOCAL_CHALLENGE_TTL_SECONDS,
            browser=browser,
            generation=factor.generation if factor and not enrolling else None,
        )
        await commit_local(db, "password_challenge")
        return LocalAuthChallenge(status="enrollment_required" if enrolling else "mfa_required", challenge=raw)


async def factor_limits(ctx: NativeContext, user_id: int) -> None:
    await ctx.limiter.require("factor-source", ctx.source, 30, 900)
    await ctx.limiter.require("factor-account", str(user_id), 10, 900)


async def setup_factor(db: AsyncSession, ctx: NativeContext, *, raw: str, browser: str) -> FactorSetupResponse:
    async with atomic_local_work(db):
        _, user = await read_grant(db, ctx, raw, "enrollment", browser=browser)
        user_id = user.id
        await _release_clean_read_transaction(db, "setup_factor_read")
        await factor_limits(ctx, user_id)
        grant, user = await read_grant(db, ctx, raw, "enrollment", browser=browser, locked=True)
        if not (local_user_ready(user, enrollment=True) or local_user_ready(user)):
            raise invalid_proof()
        factor = await db.get(LocalAuthFactor, user.id)
        if factor and factor.confirmed_at is not None:
            raise invalid_proof()
        generation, seed = uuid4().hex, pyotp.random_base32()
        key_id, encrypted = ctx.keys.encrypt("totp", seed, [ctx.installation_id, str(user.id), generation])
        if factor is None:
            factor = LocalAuthFactor(user_id=user.id)
        factor.generation, factor.key_id, factor.encrypted_seed = generation, key_id, encrypted
        factor.setup_expires_at = utc_now() + timedelta(seconds=LOCAL_CHALLENGE_TTL_SECONDS)
        factor.last_time_step = -1
        db.add(factor)
        await consume_grant(db, grant)
        _, challenge = await issue_grant(
            db, ctx, user, "setup", LOCAL_CHALLENGE_TTL_SECONDS, browser=browser, generation=generation
        )
        await commit_local(db, "factor_setup")
        return FactorSetupResponse(
            challenge=challenge,
            provisioning_uri=pyotp.TOTP(seed).provisioning_uri(name=user.email, issuer_name="RiskHub"),
        )


def recovery_digest(ctx: NativeContext, user_id: int, generation: str, code: str) -> str:
    return hashlib.sha256(
        f"riskhub-recovery-v1:{ctx.installation_id}:{user_id}:{generation}:{code}".encode()
    ).hexdigest()


def match_totp_step(seed: str, code: str, *, last_step: int = -1) -> int | None:
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return None
    current_step = int(utc_now().timestamp()) // 30
    totp = pyotp.TOTP(seed)
    matched = [
        step
        for step in range(current_step - 1, current_step + 2)
        if step > last_step and secrets.compare_digest(totp.at(step * 30), code)
    ]
    return max(matched) if matched else None


async def consume_factor(
    db: AsyncSession, ctx: NativeContext, user: User, factor: LocalAuthFactor, *, code: str, method: str
) -> bool:
    if method == "totp":
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            return False
        seed = ctx.keys.decrypt(
            "totp", factor.key_id, factor.encrypted_seed, [ctx.installation_id, str(user.id), factor.generation]
        )
        matched_step = match_totp_step(seed, code, last_step=factor.last_time_step)
        if matched_step is None:
            return False
        factor.last_time_step = matched_step
        db.add(factor)
        return True
    if method == "recovery_code" and factor.confirmed_at is not None and len(code) <= 128:
        digest = recovery_digest(ctx, user.id, factor.generation, code)
        result = await db.execute(
            update(LocalAuthRecoveryCode)
            .where(
                LocalAuthRecoveryCode.user_id == user.id,
                LocalAuthRecoveryCode.factor_generation == factor.generation,
                LocalAuthRecoveryCode.digest == digest,
                LocalAuthRecoveryCode.consumed_at.is_(None),
            )
            .values(consumed_at=utc_now())
        )
        return int(getattr(result, "rowcount", 0) or 0) == 1
    return False


async def confirm_factor(
    db: AsyncSession, ctx: NativeContext, *, raw: str, browser: str, code: str, method: str
) -> FactorEnrollmentResponse:
    async with atomic_local_work(db):
        _, user = await read_grant(db, ctx, raw, "setup", browser=browser)
        user_id = user.id
        await _release_clean_read_transaction(db, "confirm_factor_read")
        await factor_limits(ctx, user_id)
        grant, user = await read_grant(db, ctx, raw, "setup", browser=browser, locked=True)
        factor = await db.get(LocalAuthFactor, user.id, populate_existing=True)
        expiry = coerce_utc(factor.setup_expires_at) if factor else None
        if (
            not (local_user_ready(user, enrollment=True) or local_user_ready(user))
            or not user.role.is_active
            or factor is None
            or factor.confirmed_at is not None
            or grant.factor_generation != factor.generation
            or expiry is None
            or expiry <= utc_now()
        ):
            raise invalid_proof()
        if method != "totp" or not await consume_factor(db, ctx, user, factor, code=code, method=method):
            await failed_factor(db, grant, user)
        await consume_grant(db, grant)
        factor.confirmed_at, factor.setup_expires_at = utc_now(), None
        codes = [secrets.token_urlsafe(16) for _ in range(10)]
        for backup in codes:
            db.add(
                LocalAuthRecoveryCode(
                    user_id=user.id,
                    factor_generation=factor.generation,
                    digest=recovery_digest(ctx, user.id, factor.generation, backup),
                )
            )
        user.local_enrollment_state, user.is_active = "enrolled", True
        await complete_bootstrap_target(db, user)
        revoked_count = await invalidate_user_sessions(db=db, user=user, reason="local_factor_enrolled")
        await revoke_grants(db, user.id)
        await audit_local(db, user, "local_factor_enrolled", revoke_count=revoked_count)
        await commit_local(db, "factor_confirmed")
        return FactorEnrollmentResponse(recovery_codes=codes)


@dataclass(frozen=True)
class CompletedLocalAuthentication:
    user: User
    session: LocalSessionContext


async def verify_factor(
    db: AsyncSession, ctx: NativeContext, *, raw: str, browser: str, code: str, method: str
) -> CompletedLocalAuthentication:
    """Leave the transaction open so the canonical issuer commits factor + session together."""
    _, user = await read_grant(db, ctx, raw, "mfa", browser=browser)
    user_id = user.id
    await _release_clean_read_transaction(db, "verify_factor_read")
    await factor_limits(ctx, user_id)
    grant, user = await read_grant(db, ctx, raw, "mfa", browser=browser, locked=True)
    factor = await db.get(LocalAuthFactor, user.id, populate_existing=True)
    if (
        not local_user_ready(user)
        or not user.role.is_active
        or factor is None
        or factor.confirmed_at is None
        or grant.factor_generation != factor.generation
    ):
        raise invalid_proof()
    if not await consume_factor(db, ctx, user, factor, code=code, method=method):
        await failed_factor(db, grant, user)
    await consume_grant(db, grant)
    await audit_local(db, user, "local_login_completed", actor=user, action=ActivityAction.LOGIN)
    return CompletedLocalAuthentication(
        user, LocalSessionContext.completed(factor_generation=factor.generation, installation_id=ctx.installation_id)
    )


def intent_value(data: RecentAuthenticationRequest) -> str:
    if data.operation == "password_change":
        if data.intended_password is None:
            raise invalid_proof()
        return data.intended_password.get_secret_value()
    if data.operation == "email_change":
        if data.intended_email is None:
            raise invalid_proof()
        return normalize_email(str(data.intended_email)) or ""
    if data.operation == "assisted_recovery":
        from .recovery_policy import recovery_intent

        if data.expected_token_version is None or data.intended_recovery_operation is None:
            raise invalid_proof()
        return recovery_intent(
            data.intended_recovery_operation,
            data.expected_token_version,
            str(data.intended_recovery_email) if data.intended_recovery_email else None,
        )
    return data.operation


def intent_context(ctx: NativeContext, user: User, operation: str, target: int) -> list[str]:
    return ["recent-auth", ctx.installation_id, str(user.id), str(user.token_version), operation, str(target)]


async def recent_authentication(
    db: AsyncSession, ctx: NativeContext, actor: User, data: RecentAuthenticationRequest, *, browser: str
) -> ActionProofResponse:
    assisted = data.operation == "assisted_recovery"
    if not assisted and data.target_user_id != actor.id:
        raise AuthorizationError("A self-service proof must target the authenticated account")
    if assisted:
        from .recovery_policy import require_recovery_actor

        require_recovery_actor(actor)
    await _release_clean_read_transaction(db, "recent_auth_precheck")
    await ctx.limiter.require("password-source", ctx.source, 30, 900)
    await factor_limits(ctx, actor.id)
    account = normalize_email(actor.email) or ""
    if await ctx.limiter.password_locked(account):
        raise invalid_proof()
    async with atomic_local_work(db):
        snapshot_user = (
            await db.execute(
                select(User).options(*user_selectinload_options(include_permissions=True)).where(User.id == actor.id)
            )
        ).scalar_one()
        version, encoded = snapshot_user.token_version, snapshot_user.hashed_password
        await _release_clean_read_transaction(db, "recent_auth_read")
        if not await run_password_work(lambda: verify_password_or_dummy(data.password.get_secret_value(), encoded)):
            await ctx.limiter.password_failed(account)
            await audit_local(db, None, "local_recent_auth_failed", action=ActivityAction.FAILED_LOGIN)
            await commit_local(db, "recent_auth_failed")
            raise invalid_proof()
        if assisted:
            from app.services._identity_authority_lock import lock_identity_transition

            from .recovery_policy import require_recovery_actor, require_web_recoverable

            target = await lock_identity_transition(db, user_id=data.target_user_id, actor=actor, settings=ctx.settings)
            require_recovery_actor(actor)
            if data.expected_token_version is None:
                raise invalid_proof()
            await require_web_recoverable(db, target, actor=actor, version=data.expected_token_version)
        user = await lock_session_user(db, user_id=actor.id)
        if (
            user is None
            or user.token_version != version
            or user.hashed_password != encoded
            or not local_user_ready(user)
            or not user.role.is_active
        ):
            raise invalid_proof()
        factor = await db.get(LocalAuthFactor, user.id, populate_existing=True)
        policy = evaluate_factor_policy(ctx.settings.local_mfa_policy, factor)
        confirmed = policy.confirmed
        if policy.required:
            if factor is None or not confirmed or data.factor is None:
                raise invalid_proof()
            if not await consume_factor(db, ctx, user, factor, code=data.factor.get_secret_value(), method=data.method):
                await audit_local(db, user, "local_recent_factor_failed", action=ActivityAction.FAILED_LOGIN)
                await commit_local(db, "recent_factor_failed")
                raise invalid_proof()
        key_id, commitment = ctx.keys.commitment(
            intent_value(data), context=intent_context(ctx, user, data.operation, data.target_user_id)
        )
        _, raw = await issue_grant(
            db,
            ctx,
            user,
            "recent",
            LOCAL_CHALLENGE_TTL_SECONDS,
            browser=browser,
            generation=factor.generation if factor and confirmed else None,
            context={
                "operation": data.operation,
                "target": data.target_user_id,
                "intent_key": key_id,
                "intent": commitment,
            },
        )
        await commit_local(db, "recent_auth")
        return ActionProofResponse(proof=raw)


async def check_recent_proof(
    db: AsyncSession,
    ctx: NativeContext,
    actor: User,
    *,
    raw: str,
    operation: str,
    value: str,
    browser: str,
    locked: bool = True,
    target_user_id: int | None = None,
) -> tuple[LocalAuthGrant, User]:
    target_id = actor.id if target_user_id is None else target_user_id
    grant, user = await read_grant(db, ctx, raw, "recent", locked=locked, browser=browser, expected_user_id=actor.id)
    if (
        not local_user_ready(user)
        or grant.context.get("operation") != operation
        or grant.context.get("target") != target_id
    ):
        raise invalid_proof()
    if grant.context.get("intent_key") != ctx.keys.purposes["action"].active:
        raise invalid_proof()
    _, expected = ctx.keys.commitment(
        value, key_id=grant.context.get("intent_key"), context=intent_context(ctx, user, operation, target_id)
    )
    if not secrets.compare_digest(expected, grant.context.get("intent", "")):
        raise invalid_proof()
    factor = await db.get(LocalAuthFactor, user.id, populate_existing=True)
    policy = evaluate_factor_policy(ctx.settings.local_mfa_policy, factor)
    confirmed = policy.confirmed
    if policy.required:
        if factor is None or not confirmed or factor.generation != grant.factor_generation:
            raise invalid_proof()
    elif grant.factor_generation is not None:
        raise invalid_proof()
    return grant, user


async def begin_factor_enrollment(
    db: AsyncSession, ctx: NativeContext, actor: User, *, proof: str, browser: str
) -> LocalAuthChallenge:
    """Let an authenticated password-only user choose MFA without weakening an existing factor."""
    async with atomic_local_work(db):
        grant, user = await check_recent_proof(
            db, ctx, actor, raw=proof, operation="factor_enroll", value="factor_enroll", browser=browser
        )
        factor = await db.get(LocalAuthFactor, user.id, populate_existing=True)
        if factor is not None and factor.confirmed_at is not None:
            raise invalid_proof()
        await consume_grant(db, grant)
        _, raw = await issue_grant(db, ctx, user, "enrollment", LOCAL_CHALLENGE_TTL_SECONDS, browser=browser)
        await commit_local(db, "optional_factor_enrollment")
        return LocalAuthChallenge(status="enrollment_required", challenge=raw)
