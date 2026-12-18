from fastapi import APIRouter, Depends, Request, Response, status

from app.core.config import Settings, get_settings
from app.core.tokens import CSRF_HEADER_NAME, get_csrf_cookie, is_valid_csrf_token, set_csrf_cookie

router = APIRouter()


@router.get("/csrf", status_code=status.HTTP_204_NO_CONTENT)
async def issue_csrf_cookie(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> Response:
    # Deliver the double-submit value only on this no-store response. The
    # browser supplies the HttpOnly cookie separately on the protected write.
    # Reuse a valid existing cookie so concurrent tabs/requests do not
    # invalidate each other's CSRF token.
    existing = get_csrf_cookie(request)
    token = existing if is_valid_csrf_token(existing) else None
    response.headers[CSRF_HEADER_NAME] = set_csrf_cookie(response, settings, token=token)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
