"""Native credential adapters. Ordinary sessions still use the shared issuer."""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.core.tokens import clear_refresh_cookie, get_refresh_cookie, get_refresh_session_hint_cookie_name
from app.db.session import get_db
from app.models import User
from app.models.local_auth import LocalAuthFactor
from app.schemas.auth import TokenResponse
from app.schemas.local_auth import (
    AcceptedResponse,
    ActionProofResponse,
    ChallengeRequest,
    CompletedResponse,
    EmailChangeCompleteRequest,
    EmailChangeRequest,
    EnrollmentResponse,
    EnrollmentStartRequest,
    FactorEnrollmentResponse,
    FactorReplacementRequest,
    FactorSetupResponse,
    FactorVerifyRequest,
    LocalAccountSecurityResponse,
    LocalAuthChallenge,
    PasswordChangeRequest,
    RecentAuthenticationRequest,
    RecoveryStartRequest,
    ResetCompleteRequest,
    ResetRequest,
)
from app.services._local_auth import credentials, enrollment, factors
from app.services._local_auth.common import (
    NativeContext,
    atomic_local_work,
    commit_local,
    invalid_proof,
    local_user_ready,
)
from app.services._local_auth.factor_policy import evaluate_factor_policy

from ._local_transport import SafeAuthRoute, browser_binding, establish_browser, native_context, native_read_context
from ._shared import _build_token_response, _issue_refresh_session

router = APIRouter(prefix="/local", route_class=SafeAuthRoute)


@router.get("/account", response_model=LocalAccountSecurityResponse)
async def account_security(
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_read_context),
    db: AsyncSession = Depends(get_db),
):
    if not local_user_ready(user):
        raise invalid_proof()
    factor = await db.get(LocalAuthFactor, user.id)
    policy = evaluate_factor_policy(ctx.settings.local_mfa_policy, factor)
    return LocalAccountSecurityResponse(
        mfa_enabled=policy.confirmed,
        factor_required=policy.required,
        mfa_policy=ctx.settings.local_mfa_policy,
    )


@router.post("/enrollment/start", response_model=EnrollmentResponse, status_code=202)
async def enrollment_start(
    data: EnrollmentStartRequest,
    request: Request,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    return await enrollment.start_enrollment(
        db,
        ctx,
        raw=data.grant.get_secret_value(),
        password=data.password.get_secret_value(),
        browser=establish_browser(request, response, ctx.settings),
    )


@router.post("/mfa/enroll", response_model=LocalAuthChallenge, status_code=202)
async def mfa_enroll(
    data: FactorReplacementRequest,
    request: Request,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    return await factors.begin_factor_enrollment(
        db, ctx, user, proof=data.recent_auth_proof.get_secret_value(), browser=browser_binding(request)
    )


@router.post("/mfa/setup", response_model=FactorSetupResponse)
async def mfa_setup(
    data: ChallengeRequest,
    request: Request,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    return await factors.setup_factor(db, ctx, raw=data.challenge.get_secret_value(), browser=browser_binding(request))


@router.post("/mfa/confirm", response_model=FactorEnrollmentResponse)
async def mfa_confirm(
    data: FactorVerifyRequest,
    request: Request,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    result = await factors.confirm_factor(
        db,
        ctx,
        raw=data.challenge.get_secret_value(),
        browser=browser_binding(request),
        code=data.code.get_secret_value(),
        method=data.method,
    )
    has_session_cookie = (
        get_refresh_cookie(request, ctx.settings) is not None
        or request.cookies.get(get_refresh_session_hint_cookie_name()) is not None
    )
    clear_refresh_cookie(response, ctx.settings, clear_csrf=has_session_cookie)
    return result


@router.post("/mfa/verify", response_model=TokenResponse)
async def mfa_verify(
    data: FactorVerifyRequest,
    request: Request,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    async with atomic_local_work(db):
        outcome = await factors.verify_factor(
            db,
            ctx,
            raw=data.challenge.get_secret_value(),
            browser=browser_binding(request),
            code=data.code.get_secret_value(),
            method=data.method,
        )
        result = _build_token_response(outcome.user, settings=ctx.settings, local_context=outcome.session)
        await _issue_refresh_session(
            db=db,
            request=request,
            response=response,
            user=outcome.user,
            settings=ctx.settings,
            local_context=outcome.session,
        )
        await commit_local(db, "mfa_session")
        return result


@router.post("/recent-auth", response_model=ActionProofResponse)
async def recent_auth(
    data: RecentAuthenticationRequest,
    request: Request,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    return await factors.recent_authentication(db, ctx, user, data, browser=browser_binding(request))


@router.post("/password/reset/request", response_model=AcceptedResponse, status_code=202)
async def reset_request(
    data: ResetRequest, ctx: NativeContext = Depends(native_context), db: AsyncSession = Depends(get_db)
):
    await credentials.request_password_reset(db, ctx, email=str(data.email))
    return AcceptedResponse()


@router.post("/password/reset/complete", response_model=CompletedResponse)
async def reset_complete(
    data: ResetCompleteRequest,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    result = await credentials.complete_password_reset(
        db, ctx, raw=data.grant.get_secret_value(), password=data.password.get_secret_value()
    )
    clear_refresh_cookie(response, ctx.settings)
    return result


@router.post("/password/change", response_model=CompletedResponse)
async def password_change(
    data: PasswordChangeRequest,
    request: Request,
    response: Response,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    result = await credentials.change_password(
        db,
        ctx,
        user,
        proof=data.recent_auth_proof.get_secret_value(),
        password=data.password.get_secret_value(),
        browser=browser_binding(request),
    )
    if result.reauthentication_required:
        clear_refresh_cookie(response, ctx.settings)
    return result


@router.post("/email/change", response_model=AcceptedResponse, status_code=202)
async def email_change(
    data: EmailChangeRequest,
    request: Request,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    await credentials.request_email_change(
        db,
        ctx,
        user,
        proof=data.recent_auth_proof.get_secret_value(),
        email=str(data.new_email),
        browser=browser_binding(request),
    )
    return AcceptedResponse()


@router.post("/email/confirm", response_model=CompletedResponse)
async def email_confirm(
    data: EmailChangeCompleteRequest,
    request: Request,
    response: Response,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    result = await credentials.complete_email_change(
        db,
        ctx,
        user,
        raw=data.grant.get_secret_value(),
        proof=data.recent_auth_proof.get_secret_value(),
        browser=browser_binding(request),
    )
    clear_refresh_cookie(response, ctx.settings)
    return result


@router.post("/factor/replace", response_model=FactorSetupResponse)
async def factor_replace(
    data: FactorReplacementRequest,
    request: Request,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    from app.services._local_auth.factor_management import begin_replacement

    return await begin_replacement(
        db, ctx, user, proof=data.recent_auth_proof.get_secret_value(), browser=browser_binding(request)
    )


@router.post("/factor/confirm", response_model=FactorEnrollmentResponse)
async def factor_replace_confirm(
    data: FactorVerifyRequest,
    request: Request,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    from app.services._local_auth.factor_management import complete_replacement

    result = await complete_replacement(
        db,
        ctx,
        raw=data.challenge.get_secret_value(),
        browser=browser_binding(request),
        code=data.code.get_secret_value(),
        method=data.method,
    )
    clear_refresh_cookie(response, ctx.settings)
    return result


@router.post("/recovery-codes/regenerate", response_model=FactorEnrollmentResponse)
async def recovery_codes_regenerate(
    data: FactorReplacementRequest,
    request: Request,
    response: Response,
    user: User = Depends(deps.get_current_user),
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    from app.services._local_auth.factor_management import regenerate_codes

    result = await regenerate_codes(
        db, ctx, user, proof=data.recent_auth_proof.get_secret_value(), browser=browser_binding(request)
    )
    clear_refresh_cookie(response, ctx.settings)
    return result


@router.post("/recovery/start", response_model=FactorSetupResponse)
async def recovery_start(
    data: RecoveryStartRequest,
    request: Request,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    from app.services._local_auth.recovery import start_recovery

    return await start_recovery(db, ctx, data, browser=establish_browser(request, response, ctx.settings))


@router.post("/recovery/confirm", response_model=FactorEnrollmentResponse)
async def recovery_confirm(
    data: FactorVerifyRequest,
    request: Request,
    response: Response,
    ctx: NativeContext = Depends(native_context),
    db: AsyncSession = Depends(get_db),
):
    from app.services._local_auth.recovery import complete_recovery

    result = await complete_recovery(
        db,
        ctx,
        raw=data.challenge.get_secret_value(),
        browser=browser_binding(request),
        code=data.code.get_secret_value(),
        method=data.method,
    )
    clear_refresh_cookie(response, ctx.settings)
    return result
