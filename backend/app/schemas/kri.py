"""
Pydantic schemas for Key Risk Indicators.
"""

from datetime import date
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, computed_field

from app.core.datetime_utils import UtcAwareDatetime
from app.schemas.collection import CollectionFacetOption, CollectionGroupRead
from app.schemas.vendor_shared import LinkedVendorRead
from app.services._monitoring_status import KRIMonitoringReason, KRIMonitoringStatus


class KRIFrequencyEnum(str, Enum):
    """Frequency of KRI value reporting."""

    daily = "daily"
    weekly = "weekly"
    monthly = "monthly"
    quarterly = "quarterly"
    annually = "annually"


class KRIBase(BaseModel):
    """Base schema for KRI."""

    metric_name: str = Field(..., min_length=1, max_length=500)
    description: str = Field(..., description="KRI description")
    current_value: float
    lower_limit: float
    upper_limit: float
    unit: str = Field(default="%", max_length=50)
    frequency: KRIFrequencyEnum = Field(default=KRIFrequencyEnum.quarterly)
    reporting_owner_id: Optional[int] = None


class KRICreate(KRIBase):
    """Schema for creating a KRI."""

    risk_id: int
    linked_vendor_ids: list[int] = Field(default_factory=list, max_length=200)
    ensure_parent_risk_vendor_ids: list[int] = Field(default_factory=list, max_length=200)


class KRIUpdate(BaseModel):
    """Schema for updating a KRI."""

    metric_name: Optional[str] = Field(None, min_length=1, max_length=500)
    description: Optional[str] = Field(None, description="KRI description")
    current_value: Optional[float] = None
    lower_limit: Optional[float] = None
    upper_limit: Optional[float] = None
    unit: Optional[str] = Field(None, max_length=50)
    frequency: Optional[KRIFrequencyEnum] = None
    reporting_owner_id: Optional[int] = None
    linked_vendor_ids: Optional[list[int]] = Field(default=None, max_length=200)


class KRIMonitoringBundle(BaseModel):
    """Canonical monitoring status data for KRIs."""

    monitoring_status: KRIMonitoringStatus
    monitoring_status_reason: KRIMonitoringReason
    is_submitted_for_required_period: bool
    required_period_end: date
    required_due_date: date
    days_overdue: int
    warning_upper_margin_ratio: float


class KRICapabilities(BaseModel):
    """Backend-authoritative base KRI detail/list action capabilities."""

    can_read: bool
    can_update: bool
    can_update_sensitive_fields: bool
    can_request_update_approval: bool
    can_archive_immediately: bool
    can_request_archive_approval: bool
    can_restore: bool
    can_submit_value: bool
    can_submit_backdated_value: bool
    can_request_value_submission_approval: bool
    can_view_history: bool
    can_request_history_correction: bool
    can_apply_history_correction_immediately: bool
    can_link_vendors: bool
    can_unlink_vendors: bool
    can_view_linked_vendors: bool
    can_create_issue: bool
    has_pending_delete_approval: bool
    has_pending_update_approval: bool
    has_pending_value_submission_approval: bool
    has_pending_history_correction_approval: bool
    requires_privileged_update_approval: bool
    requires_privileged_delete_approval: bool


class KRIResponse(KRIBase, KRIMonitoringBundle):
    """Schema for KRI response with computed breach status."""

    id: int
    risk_id: int
    is_archived: bool = False
    archived_at: Optional[UtcAwareDatetime] = None
    archived_by_id: Optional[int] = None

    # Description is inherited from KRIBase, explicitly included in response

    # Optional metadata for grouping
    risk_category: Optional[str] = None
    risk_process: Optional[str] = None
    risk_description: Optional[str] = None
    risk_name: Optional[str] = None
    risk_type: Optional[str] = None
    risk_id_code: Optional[str] = None
    risk_owner_name: Optional[str] = None
    risk_department_name: Optional[str] = None
    department_name: Optional[str] = None

    # Reporting ownership display
    reporting_owner_name: Optional[str] = None
    linked_vendors: list[LinkedVendorRead] = Field(default_factory=list)
    capabilities: KRICapabilities | None = None

    # Period tracking
    last_period_end: Optional[date] = None
    last_reported_at: Optional[UtcAwareDatetime] = None

    last_updated: UtcAwareDatetime
    created_at: UtcAwareDatetime

    @computed_field
    def breach_status(self) -> Literal["above", "below", "within"]:
        """Compute breach status based on value vs limits."""
        if self.current_value < self.lower_limit:
            return "below"
        elif self.current_value > self.upper_limit:
            return "above"
        return "within"

    model_config = {"from_attributes": True}


class KRIListCapabilities(BaseModel):
    """Collection-level KRI list action capabilities."""

    can_export: bool
    can_create: bool
    can_view_vendor_contexts: bool


class KRIListResponse(BaseModel):
    """Paginated list of KRIs."""

    items: list[KRIResponse]
    total: int
    offset: int
    limit: int
    groups: list[CollectionGroupRead] | None = None
    facets: dict[str, list[CollectionFacetOption]] = Field(default_factory=dict)
    capabilities: KRIListCapabilities | None = None

    @computed_field
    def page(self) -> int:
        if self.limit <= 0:
            return 1
        return (self.offset // self.limit) + 1

    @computed_field
    def size(self) -> int:
        return self.limit


# History-related schemas


class KRIHistoryEntry(BaseModel):
    """Schema for a single KRI value history entry."""

    id: int
    kri_id: int
    period_start: date
    period_end: date
    recorded_at: UtcAwareDatetime
    value: float
    lower_limit: float
    upper_limit: float
    unit: str
    breach_status: str
    recorded_by_id: Optional[int] = None
    recorded_by_name: Optional[str] = None

    model_config = {"from_attributes": True}


class KRIHistoryCapabilitiesRead(BaseModel):
    """Action capabilities for the requesting user on a KRI history response."""

    can_request_correction: bool = False


class KRIHistoryListResponse(BaseModel):
    """Paginated list of KRI history entries."""

    items: list[KRIHistoryEntry]
    total: int
    offset: int
    limit: int
    capabilities: KRIHistoryCapabilitiesRead | None = None

    @computed_field
    def page(self) -> int:
        if self.limit <= 0:
            return 1
        return (self.offset // self.limit) + 1

    @computed_field
    def size(self) -> int:
        return self.limit


class KRIRecordValue(BaseModel):
    """Schema for recording a new KRI value."""

    value: float
    recorded_at: Optional[UtcAwareDatetime] = None  # Server default if not provided
    period_end: Optional[date] = None  # For privileged backdating


class KRIHistoryEdit(BaseModel):
    """Schema for requesting correction to a historical entry."""

    value: float
    reason: str = Field(..., min_length=10, max_length=500, description="Explanation for the correction")
