from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError, to_http_exception

ROOT = Path(__file__).resolve().parents[3]


def test_legacy_security_get_current_user_is_retired_and_authentication_error_maps_to_401() -> None:
    from app.core import security

    assert not hasattr(security, "get_current_user")

    exc = AuthenticationError(
        "Mock auth disabled. Use JWT authentication via /auth/login",
        headers={"WWW-Authenticate": "Bearer"},
    )
    http_exc = to_http_exception(exc)
    assert http_exc.status_code == 401
    assert http_exc.detail == "Mock auth disabled. Use JWT authentication via /auth/login"
    assert http_exc.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.asyncio
async def test_deps_get_current_user_rejects_mock_auth_when_disabled() -> None:
    from app.api.deps import get_current_user

    db = AsyncMock()
    settings = Settings(debug=False, mock_auth_enabled=False)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            db=db,
            settings=settings,
            credentials=None,
            x_mock_user_id=1,
        )

    assert exc_info.value.status_code == 401
    db.execute.assert_not_awaited()

    # Even with mock_auth_enabled=True, debug=False must still reject X-Mock-User-Id with 401.
    settings_non_debug = Settings(debug=False, mock_auth_enabled=True)
    with pytest.raises(HTTPException) as non_debug_exc_info:
        await get_current_user(
            db=db,
            settings=settings_non_debug,
            credentials=None,
            x_mock_user_id=1,
        )

    assert non_debug_exc_info.value.status_code == 401
    db.execute.assert_not_awaited()


def test_core_security_no_longer_raises_raw_http_exception_for_mock_auth() -> None:
    source = (ROOT / "backend/app/core/security.py").read_text()
    assert "raise HTTPException(" not in source


def test_approval_pending_uniqueness_conflict_uses_domain_exception() -> None:
    source = (ROOT / "backend/app/services/approval_intake.py").read_text()
    assert "ConflictError" in source
    assert "raise HTTPException(" not in source
    assert issubclass(ConflictError, Exception)
    assert not issubclass(ConflictError, HTTPException)
