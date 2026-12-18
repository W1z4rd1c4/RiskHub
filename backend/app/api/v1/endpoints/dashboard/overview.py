from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.core.permission_cache import build_permission_sensitive_cache_key
from app.core.permissions import (
    can_view_risk_committee,
    get_user_department_ids,
    has_permission,
)
from app.core.security import require_permission
from app.core.ttl_cache import TTLCache
from app.db.session import get_db
from app.models import User
from app.models.global_config import get_risk_thresholds
from app.schemas.dashboard import DashboardFilterScope, DashboardOverviewCapabilities, DashboardOverviewResponse
from app.services._dashboard_metrics import (
    build_dashboard_summary_metrics,
    build_issue_dashboard_metrics_bundle,
    load_control_trends,
    load_department_dashboard_metrics,
    load_kri_breach_trends,
    load_risk_distribution,
    load_risk_trends,
)

router = APIRouter()

DASHBOARD_OVERVIEW_CACHE = TTLCache[DashboardOverviewResponse](
    ttl_seconds=15,
    max_entries=500,
    copy_on_access=False,
)


def invalidate_dashboard_overview_cache() -> None:
    """Clear all cached dashboard overview entries."""
    DASHBOARD_OVERVIEW_CACHE.clear()


@router.get("/overview", response_model=DashboardOverviewResponse)
async def get_dashboard_overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("risks", "read")),
    department_id: Optional[int] = Query(None, description="Filter by department"),
    control_status: Optional[Literal["draft", "active", "inactive"]] = Query(
        None,
        description="Filter by control status",
    ),
    control_form: Optional[Literal["manual", "automatic"]] = Query(
        None,
        description="Filter by control form",
    ),
    risk_level: Optional[Literal["critical", "high", "medium", "low"]] = Query(
        None, description="Filter by risk level"
    ),
    include_archived: bool = Query(False, description="Include archived items"),
):
    cache_key = build_permission_sensitive_cache_key(
        current_user,
        department_id,
        control_status,
        control_form,
        risk_level,
        include_archived,
        await get_risk_thresholds(db),
    )
    cached = DASHBOARD_OVERVIEW_CACHE.get(cache_key)
    if cached is not None:
        return cached

    summary = await build_dashboard_summary_metrics(
        db=db,
        current_user=current_user,
        department_id=department_id,
        control_status=control_status,
        control_form=control_form,
        risk_level=risk_level,
        include_archived=include_archived,
    )
    department_metrics = await load_department_dashboard_metrics(
        db=db,
        current_user=current_user,
        department_id=department_id,
        control_status=control_status,
        control_form=control_form,
        risk_level=risk_level,
        include_archived=include_archived,
    )
    gross_distribution = await load_risk_distribution(
        db=db,
        current_user=current_user,
        department_id=department_id,
        risk_level=risk_level,
        risk_type="gross",
        include_archived=include_archived,
    )
    net_distribution = await load_risk_distribution(
        db=db,
        current_user=current_user,
        department_id=department_id,
        risk_level=risk_level,
        risk_type="net",
        include_archived=include_archived,
    )
    control_trends = await load_control_trends(
        db=db,
        current_user=current_user,
        department_id=department_id,
        control_status=control_status,
        control_form=control_form,
    )
    risk_trends = await load_risk_trends(
        db=db,
        current_user=current_user,
        department_id=department_id,
        risk_level=risk_level,
        include_archived=include_archived,
    )
    kri_breach_trends = await load_kri_breach_trends(
        db=db,
        current_user=current_user,
        department_id=department_id,
    )

    issue_summary = None
    issue_aging = None
    issue_severity = None
    if has_permission(current_user, "issues", "read"):
        issue_metrics = await build_issue_dashboard_metrics_bundle(
            db=db,
            current_user=current_user,
            department_id=department_id,
        )
        issue_summary = issue_metrics.summary
        issue_aging = issue_metrics.aging
        issue_severity = issue_metrics.severity

    response_model = DashboardOverviewResponse(
        summary=summary,
        department_metrics=department_metrics,
        gross_distribution=gross_distribution,
        net_distribution=net_distribution,
        control_trends=control_trends,
        risk_trends=risk_trends,
        kri_breach_trends=kri_breach_trends,
        issue_summary=issue_summary,
        issue_aging=issue_aging,
        issue_severity=issue_severity,
        generated_at=utc_now().isoformat(),
        capabilities=DashboardOverviewCapabilities(
            can_read=True,
            can_view_issue_metrics=has_permission(current_user, "issues", "read"),
            can_view_committee=can_view_risk_committee(current_user) and has_permission(current_user, "risks", "read"),
            can_view_vendor_metrics=has_permission(current_user, "vendors", "read"),
            can_use_department_filter=get_user_department_ids(current_user) is None,
            can_export_or_report=has_permission(current_user, "reports", "read"),
        ),
        filter_scope=DashboardFilterScope(),
    )
    return DASHBOARD_OVERVIEW_CACHE.set(cache_key, response_model)
