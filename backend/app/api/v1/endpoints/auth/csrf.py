from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.core.tokens import CSRF_HEADER_NAME, set_csrf_cookie

router = APIRouter()


@router.get("/csrf", status_code=status.HTTP_204_NO_CONTENT)
async def issue_csrf_cookie(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> Response:
    # Deliver the double-submit value only on this no-store response. The
    # browser supplies the HttpOnly cookie separately on the protected write.
    response.headers[CSRF_HEADER_NAME] = set_csrf_cookie(response, settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
