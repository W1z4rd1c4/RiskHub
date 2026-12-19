from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models.orphaned_item import OrphanedItem

from .governance import load_orphan_display_projection
from .logging import logger


def _responsibility_role_predicate(responsibility_role: str | None):
    return (
        OrphanedItem.responsibility_role.is_(None)
        if responsibility_role is None
        else OrphanedItem.responsibility_role == responsibility_role
    )


async def _already_flagged(
    db: AsyncSession,
    item_type: str,
    item_id: int,
    status: str = "pending",
    responsibility_role: str | None = None,
) -> bool:
    """Check if an orphan record already exists for this item."""
    result = await db.execute(
        select(OrphanedItem.id)
        .where(
            OrphanedItem.item_type == item_type,
            OrphanedItem.item_id == item_id,
            OrphanedItem.status == status,
            _responsibility_role_predicate(responsibility_role),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _create_orphan_idempotent(
    db: AsyncSession,
    item_type: str,
    item_id: int,
    previous_owner_id: int,
    *,
    orphaned_at: datetime | None = None,
    responsibility_role: str | None = None,
) -> tuple[OrphanedItem, bool]:
    """Create a pending OrphanedItem inside a savepoint, returning (row, created)."""
    orphan = OrphanedItem(
        item_type=item_type,
        item_id=item_id,
        previous_owner_id=previous_owner_id,
        responsibility_role=responsibility_role,
        status="pending",
        orphaned_at=orphaned_at or utc_now(),
    )
    try:
        async with db.begin_nested():
            db.add(orphan)
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(OrphanedItem)
                .where(
                    OrphanedItem.item_type == item_type,
                    OrphanedItem.item_id == item_id,
                    OrphanedItem.status == "pending",
                    _responsibility_role_predicate(responsibility_role),
                )
                .order_by(OrphanedItem.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is None:
            raise
        logger.info(
            "Reused existing pending orphaned %s: id=%s (role=%s) after concurrent insert",
            item_type,
            item_id,
            responsibility_role,
        )
        return existing, False

    logger.info(f"Flagged orphaned {item_type}: id={item_id}")
    return orphan, True


async def _create_orphan(
    db: AsyncSession,
    item_type: str,
    item_id: int,
    previous_owner_id: int,
    *,
    orphaned_at: datetime | None = None,
    responsibility_role: str | None = None,
) -> OrphanedItem:
    """Create and add a new OrphanedItem record, reusing an existing pending row on concurrent insert."""
    orphan, _created = await _create_orphan_idempotent(
        db,
        item_type,
        item_id,
        previous_owner_id,
        orphaned_at=orphaned_at,
        responsibility_role=responsibility_role,
    )
    return orphan


async def _get_item_details(
    db: AsyncSession,
    item_type: str,
    item_id: int,
) -> tuple[str, str | None, str | None, str | None]:
    """
    Fetch display details for an orphaned item.

    Returns (item_name, item_description, item_identifier, department_name).
    """
    projection = await load_orphan_display_projection(db, item_type, item_id)
    return (
        projection.item_name,
        projection.item_description,
        projection.item_identifier,
        projection.department_name,
    )
