"""Schemas for orphaned items management."""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict

from app.core.datetime_utils import UtcAwareDatetime

OrphanResponsibilityRole = Literal[
    "business_owner",
    "ict_owner",
    "outsourcing_owner",
]


class OrphanedItemDetail(BaseModel):
    """Enhanced schema with item details for display."""

    id: int
    item_type: str
    item_id: int
    responsibility_role: OrphanResponsibilityRole | None = None
    item_name: str  # Risk name, Control name, or KRI name
    item_description: Optional[str] = None  # Brief description of the item
    item_identifier: Optional[str] = None  # risk_id_code, control ID, or KRI ID
    department_name: Optional[str] = None
    previous_owner_name: str
    previous_owner_email: str
    orphaned_at: UtcAwareDatetime
    status: str
    request_reason_required: bool
    capabilities: Optional[dict[str, bool]] = None

    model_config = ConfigDict(from_attributes=True)


class OrphanedItemResolve(BaseModel):
    """Schema for resolving an orphaned item."""

    new_owner_id: Optional[int] = None
    department_id: Optional[int] = None  # Optional explicit department override
    target_risk_id: Optional[int] = None  # For linking controls/kris to a specific risk
    request_reason: Optional[str] = None


class OrphanedItemStats(BaseModel):
    """Statistics about orphaned items for the governance overview."""

    risk_count: int
    control_count: int
    kri_count: int
    threat_count: int
    process_count: int
    asset_count: int = 0
    vendor_count: int = 0
    total_count: int


class OrphanScanResponse(BaseModel):
    """Response for orphan scan endpoint."""

    flagged: int


class OrphanedItemsOverview(BaseModel):
    """Combined governance overview payload for polling surfaces."""

    stats: OrphanedItemStats
    items: list[OrphanedItemDetail]
    last_scan_at: Optional[UtcAwareDatetime] = None
    scan_status: Optional[str] = None
