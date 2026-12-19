from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import Settings, get_settings
from app.core.email import email_equals
from app.core.identity_policy import can_authenticate_user
from app.core.user_query_options import user_selectinload_options
from app.db.session import get_db
from app.models import User
from app.schemas.auth import DemoLoginRequest, TokenResponse
from app.services._auth_session_workflow import commit_demo_login

from ._shared import _build_token_response, _issue_refresh_session

router = APIRouter()


def _assert_demo_login_enabled(settings: Settings) -> None:
    if not settings.debug or not settings.mock_auth_enabled or settings.auth_mode != "hybrid_dev":
        raise HTTPException(status_code=404, detail="Not Found")


def _user_with_demo_load():
    return user_selectinload_options(include_permissions=True)


async def _resolve_demo_user_by_id(*, db: AsyncSession, user_id: int) -> User | None:
    result = await db.execute(select(User).options(*_user_with_demo_load()).where(User.id == user_id))
    return result.scalar_one_or_none()


async def _resolve_demo_user_by_email(*, db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).options(*_user_with_demo_load()).where(email_equals(User.email, email)))
    return result.scalar_one_or_none()


async def _build_demo_response(
    *,
    db: AsyncSession,
    request: Request,
    response: Response,
    user: User,
    settings: Settings,
    login_detail: str,
) -> TokenResponse:
    if not can_authenticate_user(user, settings=settings):
        raise HTTPException(status_code=403, detail="User account is inactive")

    token_response = _build_token_response(user, settings=settings)
    await _issue_refresh_session(db=db, request=request, response=response, user=user, settings=settings)

    from app.core.activity_logger import log_activity
    from app.models.activity_log import ActivityAction, ActivityEntityType

    await log_activity(
        db=db,
        actor=user,
        action=ActivityAction.LOGIN,
        entity_type=ActivityEntityType.USER,
        entity_id=user.id,
        entity_name=user.name,
        safe_description="User logged in (demo)",
        safe_description_siem="User logged in (demo)",
        description=login_detail,
    )
    await commit_demo_login(db)
    return token_response


@router.post("/demo-login", response_model=TokenResponse, include_in_schema=False)
async def demo_login_by_email(
    payload: DemoLoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _assert_demo_login_enabled(settings)

    user = await _resolve_demo_user_by_email(db=db, email=payload.email)
    if not user:
        raise HTTPException(status_code=404, detail="Demo user not found")

    return await _build_demo_response(
        db=db,
        request=request,
        response=response,
        user=user,
        settings=settings,
        login_detail=f"User logged in (demo): {user.email}",
    )


@router.post("/demo-login/{user_id}", response_model=TokenResponse, include_in_schema=False)
async def demo_login(
    user_id: int,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """
    Demo login endpoint - allows direct login by user ID.
    ONLY works in development mode with mock auth enabled.

    Args:
        user_id: The ID of the demo user to log in as
        db: Database session

    Returns:
        JWT access token and user information
    """
    _assert_demo_login_enabled(settings)

    user = await _resolve_demo_user_by_id(db=db, user_id=user_id)

    if not user:
        raise HTTPException(status_code=404, detail="Demo user not found")

    return await _build_demo_response(
        db=db,
        request=request,
        response=response,
        user=user,
        settings=settings,
        login_detail=f"User logged in (demo): {user.email}",
    )
