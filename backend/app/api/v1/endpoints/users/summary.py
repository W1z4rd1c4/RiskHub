from __future__ import annotations

import asyncio
import logging
from weakref import WeakValueDictionary

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.core.datetime_utils import utc_now
from app.core.permission_cache import build_permission_sensitive_cache_key
from app.core.permissions import has_permission
from app.core.ttl_cache import TTLCache
from app.db.session import get_db
from app.models import OrphanedItem, User
from app.schemas.user import UserShellSummary
from app.services.approval_queue_visibility import count_visible_pending_approvals_for_user
from app.services.authorization_capabilities import build_me_capabilities
from app.services.notification_visibility import count_visible_unread_notifications

router = APIRouter()
logger = logging.getLogger(__name__)

SHELL_SUMMARY_CACHE = TTLCache[UserShellSummary](ttl_seconds=15, max_entries=500, copy_on_access=False)
_SHELL_SUMMARY_CACHE_FILL_LOCKS: WeakValueDictionary[object, asyncio.Lock] = WeakValueDictionary()
QUESTIONNAIRE_INBOX_DEGRADABLE_ERRORS = (SQLAlchemyError, ValueError, KeyError, TypeError)


def _is_isolated_config(db: AsyncSession | None) -> bool:
    info = getattr(db, "info", None)
    return isinstance(info, dict) and info.get("isolated_config") is True


def invalidate_shell_summary_for_user(user_id: int, *, db: AsyncSession | None = None) -> None:
    """Evict cached shell summary entries for one user immediately after state changes."""
    if _is_isolated_config(db) and db is not None:
        db.info.setdefault("deferred_invalidations", []).append(("shell_summary_user", user_id))
        return
    SHELL_SUMMARY_CACHE.invalidate_user(user_id)


def invalidate_all_shell_summaries(*, db: AsyncSession | None = None) -> None:
    """Evict all cached shell summary entries when cross-user governance counts change."""
    if _is_isolated_config(db) and db is not None:
        db.info.setdefault("deferred_invalidations", []).append(("shell_summary_all", None))
        return
    SHELL_SUMMARY_CACHE.clear()


async def _count_pending_approvals(db: AsyncSession, current_user: User) -> int:
    return await count_visible_pending_approvals_for_user(db, current_user=current_user)


async def _count_questionnaire_inbox(db: AsyncSession, current_user: User) -> int:
    from app.services.risk_questionnaire_service import count_questionnaire_inbox

    if not has_permission(current_user, "risks", "read"):
        return 0
    return await count_questionnaire_inbox(db, current_user)


async def _build_shell_summary(db: AsyncSession, current_user: User) -> UserShellSummary:
    can_view_governance = build_me_capabilities(current_user).can_view_governance

    unread_notifications_count = await count_visible_unread_notifications(db, current_user)

    pending_approvals_count = await _count_pending_approvals(db, current_user)
    questionnaire_inbox_count = 0
    try:
        questionnaire_inbox_count = await _count_questionnaire_inbox(db, current_user)
    except QUESTIONNAIRE_INBOX_DEGRADABLE_ERRORS:
        logger.warning(
            "Shell summary questionnaire inbox count degraded for user %s",
            current_user.id,
            exc_info=True,
        )
        questionnaire_inbox_count = 0

    orphan_total_count = 0
    if can_view_governance:
        orphan_total_count = (
            await db.execute(select(func.count()).select_from(OrphanedItem).where(OrphanedItem.status == "pending"))
        ).scalar() or 0

    return UserShellSummary(
        unread_notifications_count=unread_notifications_count,
        pending_approvals_count=pending_approvals_count,
        questionnaire_inbox_count=questionnaire_inbox_count,
        orphan_total_count=orphan_total_count,
        can_view_governance=can_view_governance,
        generated_at=utc_now().isoformat(),
    )


@router.get("/me/shell-summary", response_model=UserShellSummary)
async def get_shell_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> UserShellSummary:
    if _is_isolated_config(db):
        return await _build_shell_summary(db, current_user)
    cache_key = build_permission_sensitive_cache_key(current_user)
    cached = SHELL_SUMMARY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    fill_lock = _SHELL_SUMMARY_CACHE_FILL_LOCKS.get(cache_key)
    if fill_lock is None:
        fill_lock = asyncio.Lock()
        _SHELL_SUMMARY_CACHE_FILL_LOCKS[cache_key] = fill_lock

    async with fill_lock:
        cached = SHELL_SUMMARY_CACHE.get(cache_key)
        if cached is not None:
            return cached

        payload = await _build_shell_summary(db, current_user)
        return SHELL_SUMMARY_CACHE.set(cache_key, payload)
