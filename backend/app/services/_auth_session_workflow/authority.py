"""Common session-authority mutations. Callers own the transaction and audit.

Lock the User before changing authority; never commit here. Lifecycle writers
acquire their ownership/org guards before this row lock. Authentication writers
only take User -> refresh rows, so they cannot invert the lifecycle lock order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.core.user_query_options import user_selectinload_options
from app.models import RefreshToken, User
from app.services.plugin_lifecycle import invalidate_personal_links


async def lock_session_user(db: AsyncSession, *, user_id: int) -> User | None:
    return (
        await db.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == user_id)
            .with_for_update(of=User)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def revoke_user_refresh_tokens(
    *,
    db: AsyncSession,
    user_id: int,
    reason: str,
    now: datetime | None = None,
) -> int:
    result = await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now or utc_now(), revoked_reason=reason)
    )
    return int(getattr(result, "rowcount", 0) or 0)


@dataclass(frozen=True)
class AuthorityInvalidation:
    """Rows revoked by one authority transition; consumed artifacts are excluded."""

    revoke_count: int
    artifact_revoke_count: int


async def invalidate_user_authority(
    *,
    db: AsyncSession,
    user: User,
    reason: str,
    now: datetime | None = None,
    version_floor: int | None = None,
) -> AuthorityInvalidation:
    from app.models.local_auth import LocalAuthGrant

    grants = await db.execute(
        update(LocalAuthGrant)
        .where(
            LocalAuthGrant.user_id == user.id, LocalAuthGrant.consumed_at.is_(None), LocalAuthGrant.revoked_at.is_(None)
        )
        .values(revoked_at=now or utc_now())
    )
    # Restore may have independently verified a newer authority counter. Advance
    # beyond that floor while retaining the shared revocation boundary.
    user.token_version = max(user.token_version, version_floor if version_floor is not None else 0) + 1
    db.add(user)
    await invalidate_personal_links(db, user, reason, now)
    refresh_count = await revoke_user_refresh_tokens(db=db, user_id=user.id, reason=reason, now=now)
    return AuthorityInvalidation(refresh_count, int(getattr(grants, "rowcount", 0) or 0))


async def invalidate_user_sessions(
    *,
    db: AsyncSession,
    user: User,
    reason: str,
    now: datetime | None = None,
    version_floor: int | None = None,
) -> int:
    """Preserve the refresh-row count contract for existing session callers."""
    counts = await invalidate_user_authority(db=db, user=user, reason=reason, now=now, version_floor=version_floor)
    return counts.revoke_count
