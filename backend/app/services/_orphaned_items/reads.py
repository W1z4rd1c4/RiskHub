from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import get_user_department_ids
from app.models.orphaned_item import OrphanedItem
from app.models.user import User

from .core import _get_item_details
from .governance import (
    _unknown_projection,
    load_orphan_display_projections_batch,
    orphan_item_definition,
    project_orphan_request_reason_requirements,
)
from .workflow import can_view_orphan, orphan_capabilities


async def get_pending_orphans_with_details(
    db: AsyncSession,
    item_type: Optional[str] = None,
    status: str = "pending",
    current_user: User | None = None,
) -> list[dict]:
    """
    Get orphaned items with full details including item names and owner info.

    Returns list of dicts matching OrphanedItemDetail schema.
    """
    from sqlalchemy.orm import selectinload

    dept_ids = get_user_department_ids(current_user) if current_user is not None else None
    if current_user is not None and dept_ids is not None and not dept_ids:
        return []

    query = select(OrphanedItem).options(selectinload(OrphanedItem.previous_owner))

    if status:
        query = query.where(OrphanedItem.status == status)
    if item_type:
        query = query.where(OrphanedItem.item_type == item_type)

    query = query.order_by(OrphanedItem.orphaned_at.desc())

    result = await db.execute(query)
    orphans = list(result.scalars().all())
    if not orphans:
        return []

    projections, dept_id_by_key = await load_orphan_display_projections_batch(db, orphans)
    if current_user is not None and dept_ids is not None:
        allowed_depts = set(dept_ids)
        visible_orphans = [
            orphan
            for orphan in orphans
            if dept_id_by_key.get((orphan.item_type, orphan.item_id)) in allowed_depts
        ]
    else:
        visible_orphans = orphans

    if not visible_orphans:
        return []

    reason_requirements = await project_orphan_request_reason_requirements(
        db,
        visible_orphans,
    )

    details = []
    for orphan in visible_orphans:
        key = (orphan.item_type, orphan.item_id)
        projection = projections.get(key) or _unknown_projection(orphan_item_definition(orphan.item_type))
        details.append(
            {
                "id": orphan.id,
                "item_type": orphan.item_type,
                "item_id": orphan.item_id,
                "responsibility_role": orphan.responsibility_role,
                "item_name": projection.item_name,
                "item_description": projection.item_description,
                "item_identifier": projection.item_identifier,
                "department_name": projection.department_name,
                "previous_owner_name": orphan.previous_owner.name if orphan.previous_owner else "Unknown",
                "previous_owner_email": orphan.previous_owner.email if orphan.previous_owner else "unknown@example.com",
                "orphaned_at": orphan.orphaned_at,
                "status": orphan.status,
                "request_reason_required": reason_requirements[orphan.id],
                "capabilities": orphan_capabilities(orphan),
            }
        )

    return details


async def get_orphan_detail(db: AsyncSession, orphan_id: int, current_user: User | None = None) -> dict | None:
    """
    Get detailed information about a single orphaned item.
    """
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(OrphanedItem).options(selectinload(OrphanedItem.previous_owner)).where(OrphanedItem.id == orphan_id)
    )
    orphan = result.scalar_one_or_none()

    if not orphan:
        return None
    if current_user is not None and not await can_view_orphan(db, current_user, orphan):
        return None
    reason_requirements = await project_orphan_request_reason_requirements(
        db,
        [orphan],
    )

    item_name, item_description, item_identifier, department_name = await _get_item_details(
        db,
        orphan.item_type,
        orphan.item_id,
    )

    return {
        "id": orphan.id,
        "item_type": orphan.item_type,
        "item_id": orphan.item_id,
        "responsibility_role": orphan.responsibility_role,
        "item_name": item_name,
        "item_description": item_description,
        "item_identifier": item_identifier,
        "department_name": department_name,
        "previous_owner_name": orphan.previous_owner.name if orphan.previous_owner else "Unknown",
        "previous_owner_email": orphan.previous_owner.email if orphan.previous_owner else "unknown@example.com",
        "orphaned_at": orphan.orphaned_at,
        "status": orphan.status,
        "request_reason_required": reason_requirements[orphan.id],
        "capabilities": orphan_capabilities(orphan),
    }
