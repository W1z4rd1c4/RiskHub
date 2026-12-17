from __future__ import annotations

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.permissions import get_user_department_ids
from app.models.asset import Asset
from app.models.control import Control
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.orphaned_item import OrphanedItem
from app.models.process import Process
from app.models.risk import Risk
from app.models.user import User
from app.models.vendor import Vendor


async def get_orphan_stats(db: AsyncSession, current_user: User) -> dict:
    """
    Get statistics about orphaned items for the 4-bar layout.

    Returns:
        Dict matching OrphanedItemStats schema
    """
    dept_ids = get_user_department_ids(current_user)
    if dept_ids is not None and not dept_ids:
        return {
            "risk_count": 0,
            "control_count": 0,
            "kri_count": 0,
            "threat_count": 0,
            "process_count": 0,
            "asset_count": 0,
            "vendor_count": 0,
            "total_count": 0,
        }

    if dept_ids is None:
        stmt = (
            select(OrphanedItem.item_type, func.count(OrphanedItem.id))
            .select_from(OrphanedItem)
            .outerjoin(Risk, and_(OrphanedItem.item_type == "risk", Risk.id == OrphanedItem.item_id))
            .outerjoin(Control, and_(OrphanedItem.item_type == "control", Control.id == OrphanedItem.item_id))
            .outerjoin(Process, and_(OrphanedItem.item_type == "process", Process.id == OrphanedItem.item_id))
            .outerjoin(Asset, and_(OrphanedItem.item_type == "asset", Asset.id == OrphanedItem.item_id))
            .outerjoin(Vendor, and_(OrphanedItem.item_type == "vendor", Vendor.id == OrphanedItem.item_id))
            .where(
                OrphanedItem.status == "pending",
                or_(
                    and_(OrphanedItem.item_type == "risk", Risk.id.is_not(None)),
                    and_(OrphanedItem.item_type == "control", Control.id.is_not(None)),
                    OrphanedItem.item_type == "kri",
                    OrphanedItem.item_type == "threat",
                    and_(OrphanedItem.item_type == "process", Process.id.is_not(None)),
                    and_(OrphanedItem.item_type == "asset", Asset.id.is_not(None)),
                    and_(OrphanedItem.item_type == "vendor", Vendor.id.is_not(None)),
                ),
            )
            .group_by(OrphanedItem.item_type)
        )
    else:
        kri_risk = aliased(Risk)
        stmt = (
            select(OrphanedItem.item_type, func.count(OrphanedItem.id))
            .select_from(OrphanedItem)
            .outerjoin(Risk, and_(OrphanedItem.item_type == "risk", Risk.id == OrphanedItem.item_id))
            .outerjoin(Control, and_(OrphanedItem.item_type == "control", Control.id == OrphanedItem.item_id))
            .outerjoin(
                KeyRiskIndicator,
                and_(OrphanedItem.item_type == "kri", KeyRiskIndicator.id == OrphanedItem.item_id),
            )
            .outerjoin(kri_risk, kri_risk.id == KeyRiskIndicator.risk_id)
            .outerjoin(Process, and_(OrphanedItem.item_type == "process", Process.id == OrphanedItem.item_id))
            .outerjoin(Asset, and_(OrphanedItem.item_type == "asset", Asset.id == OrphanedItem.item_id))
            .outerjoin(Vendor, and_(OrphanedItem.item_type == "vendor", Vendor.id == OrphanedItem.item_id))
            .where(
                OrphanedItem.status == "pending",
                or_(
                    and_(OrphanedItem.item_type == "risk", Risk.department_id.in_(dept_ids)),
                    and_(OrphanedItem.item_type == "control", Control.department_id.in_(dept_ids)),
                    and_(OrphanedItem.item_type == "kri", kri_risk.department_id.in_(dept_ids)),
                    OrphanedItem.item_type == "threat",
                    and_(OrphanedItem.item_type == "process", Process.owning_department_id.in_(dept_ids)),
                    and_(OrphanedItem.item_type == "asset", Asset.owning_department_id.in_(dept_ids)),
                    and_(OrphanedItem.item_type == "vendor", Vendor.department_id.in_(dept_ids)),
                ),
            )
            .group_by(OrphanedItem.item_type)
        )

    counts_by_type = {item_type: int(count or 0) for item_type, count in (await db.execute(stmt)).all()}
    risk_count = counts_by_type.get("risk", 0)
    control_count = counts_by_type.get("control", 0)
    kri_count = counts_by_type.get("kri", 0)
    threat_count = counts_by_type.get("threat", 0)
    process_count = counts_by_type.get("process", 0)
    asset_count = counts_by_type.get("asset", 0)
    vendor_count = counts_by_type.get("vendor", 0)
    total = risk_count + control_count + kri_count + threat_count + process_count + asset_count + vendor_count

    return {
        "risk_count": risk_count,
        "control_count": control_count,
        "kri_count": kri_count,
        "threat_count": threat_count,
        "process_count": process_count,
        "asset_count": asset_count,
        "vendor_count": vendor_count,
        "total_count": total,
    }
