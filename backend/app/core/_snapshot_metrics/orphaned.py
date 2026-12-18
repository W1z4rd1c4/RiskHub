from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.asset import Asset
from app.models.control import Control
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.orphaned_item import OrphanedItem
from app.models.process import Process
from app.models.risk import Risk
from app.models.vendor import Vendor


async def count_orphaned_items(db: AsyncSession, department_ids: list[int] | None) -> int:
    if department_ids is None:
        return await db.scalar(select(func.count(OrphanedItem.id)).where(OrphanedItem.resolved_at.is_(None))) or 0
    if not department_ids:
        return 0

    kri_risk = aliased(Risk)
    stmt = (
        select(func.count(OrphanedItem.id))
        .select_from(OrphanedItem)
        .outerjoin(Risk, and_(OrphanedItem.item_type == "risk", OrphanedItem.item_id == Risk.id))
        .outerjoin(Control, and_(OrphanedItem.item_type == "control", OrphanedItem.item_id == Control.id))
        .outerjoin(
            KeyRiskIndicator,
            and_(OrphanedItem.item_type == "kri", OrphanedItem.item_id == KeyRiskIndicator.id),
        )
        .outerjoin(kri_risk, kri_risk.id == KeyRiskIndicator.risk_id)
        .outerjoin(Process, and_(OrphanedItem.item_type == "process", OrphanedItem.item_id == Process.id))
        .outerjoin(Asset, and_(OrphanedItem.item_type == "asset", OrphanedItem.item_id == Asset.id))
        .outerjoin(Vendor, and_(OrphanedItem.item_type == "vendor", OrphanedItem.item_id == Vendor.id))
        .where(
            OrphanedItem.resolved_at.is_(None),
            or_(
                and_(OrphanedItem.item_type == "risk", Risk.department_id.in_(department_ids)),
                and_(OrphanedItem.item_type == "control", Control.department_id.in_(department_ids)),
                and_(OrphanedItem.item_type == "kri", kri_risk.department_id.in_(department_ids)),
                and_(OrphanedItem.item_type == "process", Process.owning_department_id.in_(department_ids)),
                and_(OrphanedItem.item_type == "asset", Asset.owning_department_id.in_(department_ids)),
                and_(OrphanedItem.item_type == "vendor", Vendor.department_id.in_(department_ids)),
                OrphanedItem.item_type == "threat",
            ),
        )
    )
    return await db.scalar(stmt) or 0
