"""OAuth discovery, authorization request intake and back-channel token exchange."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse, RedirectResponse, Response

from app.core.config import Settings, get_settings
from app.db.session import get_db

from .authority import LinkDenied
from .links import begin, issue_tokens
from .policy import active_registration
from .registration import SCOPES

router = APIRouter(include_in_schema=False)
LINK_COOKIE = "__Host-riskhub-link"
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer"}


async def bounded(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise LinkDenied
        data.extend(chunk)
    return bytes(data)


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def metadata(
    request: Request, db: AsyncSession = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    setup = await active_registration(db, settings)
    if not setup:
        return Response(status_code=404, headers=NO_STORE)
    _, registration = setup
    issuer = registration.issuer
    if "protected-resource" in request.url.path:
        return JSONResponse(
            {
                "resource": registration.resource,
                "authorization_servers": [issuer],
                "scopes_supported": list(SCOPES),
                "bearer_methods_supported": ["header"],
            },
            headers=NO_STORE,
        )
    return JSONResponse(
        {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/api/oauth/authorize",
            "authorization_response_iss_parameter_supported": True,
            "token_endpoint": issuer + "/api/oauth/token",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "scopes_supported": list(SCOPES),
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
        },
        headers=NO_STORE,
    )


@router.get("/api/oauth/authorize")
async def authorize(
    request: Request, db: AsyncSession = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    try:
        if len(request.url.query) > 4096:
            raise LinkDenied
        key, location = await begin(db, settings, request.url.query)
    except LinkDenied:
        return JSONResponse({"error": "invalid_request"}, status_code=400, headers=NO_STORE)
    response = RedirectResponse(location, status_code=303, headers=NO_STORE)
    response.set_cookie(LINK_COOKIE, key, max_age=600, secure=True, httponly=True, samesite="lax", path="/")
    return response


@router.post("/api/oauth/token")
async def token(
    request: Request, db: AsyncSession = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    try:
        if (
            request.url.query
            or len(request.headers.getlist("content-type")) != 1
            or len(request.headers.getlist("authorization")) != 1
            or request.headers.get("content-type", "").split(";")[0].lower() != "application/x-www-form-urlencoded"
        ):
            raise LinkDenied
        raw = (await bounded(request, 8192)).decode("ascii")
        payload = await issue_tokens(db, settings, raw, request.headers["authorization"])
    except (LinkDenied, UnicodeError):
        return JSONResponse({"error": "invalid_grant"}, status_code=400, headers=NO_STORE)
    return JSONResponse(payload, headers=NO_STORE)
