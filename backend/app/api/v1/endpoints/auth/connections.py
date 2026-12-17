"""Authenticated browser-only controls for the current person's linked applications."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.integrations.mcp import exports, native, plans
from app.integrations.mcp.authority import LinkDenied
from app.integrations.mcp.binding import Unavailable
from app.integrations.mcp.links import decide, denied_browser_request, disconnect, list_personal
from app.integrations.mcp.web import LINK_COOKIE
from app.models import User

from ._request_protection import validate_csrf, validate_request_origin

router = APIRouter()


def valid_browser_request(request: Request, settings: Settings) -> bool:
    return (
        len(request.headers.getlist("origin")) == 1
        and len(request.headers.getlist("authorization")) == 1
        and validate_request_origin(request, settings) is None
        and validate_csrf(request) is None
    )


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    approve: bool


class Candidate(BaseModel):
    request_id: str
    workspace: str


class PersonalLink(BaseModel):
    connection: UUID
    reference: str
    active: bool
    created_at: datetime
    last_used: datetime | None
    surface: str | None
    permissions: list[str]
    reauthenticate: bool


class Applications(BaseModel):
    available: bool
    account: str
    pending: Candidate | None
    connections: list[PersonalLink]


@router.get("/connections", response_model=Applications)
async def connected_applications(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await list_personal(db, settings, user, request.cookies.get(LINK_COOKIE, ""))


@router.post("/connections/consent")
async def decide_connection(
    consent: Consent,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    actor_id = user.id
    if not valid_browser_request(request, settings):
        await denied_browser_request(db, actor_id, "connection.consent")
        raise HTTPException(403, "Invalid browser request")
    try:
        location = await decide(
            db,
            settings,
            user,
            request.headers.get("authorization", ""),
            request.headers.get("origin", ""),
            request.cookies.get(LINK_COOKIE, ""),
            consent.request_id,
            consent.approve,
        )
    except LinkDenied as exc:
        await denied_browser_request(db, actor_id, "connection.consent")
        raise HTTPException(403, "Restart the connection and sign in again.") from exc
    response.delete_cookie(LINK_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return {"redirect_to": location}


@router.post("/connections/{connection_id}/disconnect", status_code=204)
async def disconnect_application(
    connection_id: UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> None:
    actor_id = user.id
    if not valid_browser_request(request, settings):
        await denied_browser_request(db, actor_id, "connection.disconnect")
        raise HTTPException(403, "Invalid browser request")
    try:
        await disconnect(db, user, str(connection_id))
    except LinkDenied as exc:
        await denied_browser_request(db, actor_id, "connection.disconnect")
        raise HTTPException(404, "Connection unavailable") from exc


@router.get("/connections/plans/{plan_id}")
async def review_linked_plan(
    plan_id: UUID,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    actor_id = user.id
    try:
        if len(request.headers.getlist("authorization")) != 1:
            raise Unavailable
        native.attach(db, request)
        return await plans.browser_preview(db, settings, user, plan_id, request.headers["authorization"])
    except (LinkDenied, Unavailable) as exc:
        await denied_browser_request(db, actor_id, "plan.open")
        raise HTTPException(404, "Review unavailable") from exc


@router.post("/connections/plans/{plan_id}")
async def decide_linked_plan(
    plan_id: UUID,
    review: plans.Review,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    actor_id = user.id
    if not valid_browser_request(request, settings):
        await denied_browser_request(db, actor_id, "plan.review")
        raise HTTPException(403, "Invalid browser request")
    try:
        native.attach(db, request)
        return await plans.browser_decide(db, settings, user, plan_id, request.headers["authorization"], review)
    except (LinkDenied, Unavailable) as exc:
        await denied_browser_request(db, actor_id, "plan.review")
        raise HTTPException(404, "Review unavailable") from exc


@router.get("/connections/downloads/{download_id}")
async def inspect_linked_export(
    download_id: UUID,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    actor_id = user.id
    try:
        if len(request.headers.getlist("authorization")) != 1:
            raise Unavailable
        return await exports.inspect(db, settings, user, download_id, request.headers["authorization"])
    except (LinkDenied, Unavailable) as exc:
        await denied_browser_request(db, actor_id, "export.inspect")
        raise HTTPException(404, "Download unavailable") from exc


@router.post(
    "/connections/downloads/{download_id}", response_class=Response, responses={200: {"content": {"text/csv": {}}}}
)
async def collect_linked_export(
    download_id: UUID,
    body: exports.Collection,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    actor_id = user.id
    if not valid_browser_request(request, settings):
        await denied_browser_request(db, actor_id, "export.collect")
        raise HTTPException(403, "Invalid browser request")
    try:
        return await exports.collect(db, settings, user, download_id, request.headers["authorization"], body)
    except (LinkDenied, Unavailable) as exc:
        await denied_browser_request(db, actor_id, "export.collect")
        raise HTTPException(404, "Download unavailable") from exc
