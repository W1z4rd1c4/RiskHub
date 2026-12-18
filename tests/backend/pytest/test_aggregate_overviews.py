from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.dashboard.overview import DASHBOARD_OVERVIEW_CACHE
from app.api.v1.endpoints.orphaned_items import ORPHAN_OVERVIEW_CACHE
from app.api.v1.endpoints.users.summary import SHELL_SUMMARY_CACHE
from app.core.datetime_utils import utc_now
from app.models import (
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
    Department,
    Notification,
    NotificationType,
    OrphanedItem,
    Permission,
    Risk,
    RiskQuestionnaire,
    RolePermission,
    User,
)
from app.models.approval_request import ApprovalActionType
from app.models.risk import RiskStatus
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.schemas.dashboard import (
    ControlFrequencyTrend,
    DashboardOverviewResponse,
    DashboardSummaryResponse,
    IssueAgingBucket,
    IssueAgingResponse,
    IssueDashboardSummaryResponse,
    IssueSeverityBreakdownItem,
    IssueSeverityBreakdownResponse,
    KRIBreachTrendPoint,
    RiskDistributionResponse,
    RiskTrendPoint,
)


@pytest.fixture(autouse=True)
def clear_aggregate_caches() -> None:
    SHELL_SUMMARY_CACHE.clear()
    DASHBOARD_OVERVIEW_CACHE.clear()
    ORPHAN_OVERVIEW_CACHE.clear()


def _headers_for(user: User) -> dict[str, str]:
    return {"X-Mock-User-Id": str(user.id)}


async def _remove_role_permission(
    db_session: AsyncSession,
    *,
    role_id: int,
    resource: str,
    action: str,
) -> None:
    permission_ids = (
        select(Permission.id)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(
            RolePermission.role_id == role_id,
            Permission.resource == resource,
            Permission.action == action,
        )
    )
    await db_session.execute(
        delete(RolePermission).where(
            RolePermission.role_id == role_id,
            RolePermission.permission_id.in_(permission_ids),
        )
    )
    await db_session.commit()


async def _add_role_permission(
    db_session: AsyncSession,
    *,
    role_id: int,
    resource: str,
    action: str,
) -> None:
    permission = (
        await db_session.execute(
            select(Permission).where(
                Permission.resource == resource,
                Permission.action == action,
            )
        )
    ).scalars().first()
    if permission is None:
        permission = Permission(resource=resource, action=action, description=f"{resource}:{action}")
        db_session.add(permission)
        await db_session.flush()
    db_session.add(RolePermission(role_id=role_id, permission_id=permission.id))
    await db_session.commit()


@pytest.mark.asyncio
async def test_shell_summary_returns_expected_counts_and_governance_visibility(
    client: AsyncClient,
    db_session: AsyncSession,
    test_department,
    test_user: User,
    test_user_cro: User,
    test_user_employee: User,
):
    now = utc_now()
    # ux_approval_pending allows one pending edit per risk, so each pending approval
    # targets its own risk; all three share department and owner.
    risk, privileged_risk, primary_risk = [
        Risk(
            risk_id_code=f"R-SHELL-00{index}",
            name=name,
            process="Operations",
            description="",
            category="Operational",
            department_id=test_department.id,
            owner_id=test_user_employee.id,
            risk_type="operational",
            gross_probability=2,
            gross_impact=2,
            net_probability=2,
            net_impact=2,
            status=RiskStatus.active.value,
        )
        for index, name in enumerate(
            ("Shell Summary Risk", "Shell Summary Privileged Risk", "Shell Summary Primary Risk"), start=1
        )
    ]
    db_session.add_all([risk, privileged_risk, primary_risk])
    await db_session.flush()

    db_session.add_all(
        [
            Notification(
                user_id=test_user_employee.id,
                type=NotificationType.QUESTIONNAIRE_SENT,
                title="Questionnaire sent",
                message="Please review your questionnaire",
            ),
            ApprovalRequest(
                resource_type=ApprovalResourceType.RISK,
                resource_id=risk.id,
                resource_name=risk.name,
                action_type=ApprovalActionType.EDIT,
                pending_changes={"name": {"old": risk.name, "new": "Updated"}},
                requested_by_id=test_user_employee.id,
                reason="Need approval",
                status=ApprovalStatus.PENDING,
            ),
            ApprovalRequest(
                resource_type=ApprovalResourceType.RISK,
                resource_id=privileged_risk.id,
                resource_name=privileged_risk.name,
                action_type=ApprovalActionType.EDIT,
                pending_changes={"description": {"old": "", "new": "Updated description"}},
                requested_by_id=test_user_employee.id,
                reason="Need privileged approval",
                status=ApprovalStatus.PENDING_PRIVILEGED,
            ),
            ApprovalRequest(
                resource_type=ApprovalResourceType.RISK,
                resource_id=primary_risk.id,
                resource_name=primary_risk.name,
                action_type=ApprovalActionType.EDIT,
                pending_changes={"category": {"old": "Operational", "new": "Strategic"}},
                requested_by_id=test_user.id,
                primary_approver_id=test_user_employee.id,
                reason="Primary approver queue item",
                status=ApprovalStatus.PENDING,
            ),
            RiskQuestionnaire(
                risk_id=risk.id,
                assigned_to_user_id=test_user_employee.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.sent,
                template_key="default",
                template_version="1",
                sent_at=now,
                due_at=now + timedelta(days=7),
            ),
            OrphanedItem(
                item_type="risk",
                item_id=risk.id,
                previous_owner_id=test_user.id,
                status="pending",
            ),
        ]
    )
    await db_session.commit()

    employee_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_employee))
    assert employee_resp.status_code == 200
    employee_data = employee_resp.json()
    assert employee_data["unread_notifications_count"] == 1
    assert employee_data["pending_approvals_count"] == 3
    assert employee_data["questionnaire_inbox_count"] == 1
    assert employee_data["orphan_total_count"] == 0
    assert employee_data["can_view_governance"] is False

    cro_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_cro))
    assert cro_resp.status_code == 200
    cro_data = cro_resp.json()
    assert cro_data["pending_approvals_count"] == 3
    assert cro_data["orphan_total_count"] == 1
    assert cro_data["can_view_governance"] is True


@pytest.mark.asyncio
async def test_shell_summary_cache_is_scoped_per_user_and_expires(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_user_cro: User,
):
    db_session.add(
        Notification(
            user_id=test_user.id,
            type=NotificationType.APPROVAL_PENDING,
            title="Approval pending",
            message="Review approval",
        )
    )
    await db_session.commit()

    first_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user))
    assert first_resp.status_code == 200
    assert first_resp.json()["unread_notifications_count"] == 1

    other_user_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_cro))
    assert other_user_resp.status_code == 200
    assert other_user_resp.json()["unread_notifications_count"] == 0

    db_session.add(
        Notification(
            user_id=test_user.id,
            type=NotificationType.APPROVAL_RESOLVED,
            title="Approval resolved",
            message="Resolved",
        )
    )
    await db_session.commit()

    cached_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user))
    assert cached_resp.status_code == 200
    assert cached_resp.json()["unread_notifications_count"] == 1

    SHELL_SUMMARY_CACHE.expire_all()
    refreshed_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user))
    assert refreshed_resp.status_code == 200
    assert refreshed_resp.json()["unread_notifications_count"] == 2


@pytest.mark.asyncio
async def test_shell_summary_unread_notifications_count_excludes_inaccessible_linked_resources(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user_cro: User,
    test_user_employee: User,
):
    hidden_department = Department(
        name="Shell Hidden Department",
        code="SHELL-HIDDEN",
        description="Out-of-scope shell notification test department",
    )
    db_session.add(hidden_department)
    await db_session.flush()

    hidden_risk = Risk(
        risk_id_code="R-SHELL-HIDDEN-001",
        name="Shell Hidden Risk",
        process="Operations",
        description="Hidden linked risk",
        category="Operational",
        department_id=hidden_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(hidden_risk)
    await db_session.flush()

    db_session.add_all(
        [
            Notification(
                user_id=test_user_employee.id,
                type=NotificationType.KRI_DUE_SOON,
                title="Visible generic reminder",
                message="Visible reminder",
            ),
            Notification(
                user_id=test_user_employee.id,
                type=NotificationType.APPROVAL_PENDING,
                title="Hidden linked risk",
                message="Hidden linked resource",
                resource_type="risk",
                resource_id=hidden_risk.id,
            ),
        ]
    )
    await db_session.commit()

    response = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_employee))

    assert response.status_code == 200
    assert response.json()["unread_notifications_count"] == 1


@pytest.mark.asyncio
async def test_shell_summary_cache_key_includes_effective_permissions(
    client: AsyncClient,
    db_session: AsyncSession,
    test_department,
    test_user_cro: User,
    test_user_employee: User,
):
    risk = Risk(
        risk_id_code="R-SHELL-PERM-001",
        name="Shell Permission Risk",
        process="Operations",
        description="",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.flush()
    db_session.add(
        RiskQuestionnaire(
            risk_id=risk.id,
            assigned_to_user_id=test_user_employee.id,
            sent_by_user_id=test_user_cro.id,
            status=RiskQuestionnaireStatus.sent,
            template_key="default",
            template_version="1",
            sent_at=utc_now(),
            due_at=utc_now() + timedelta(days=7),
        )
    )
    await db_session.commit()

    first_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_employee))
    assert first_resp.status_code == 200
    assert first_resp.json()["questionnaire_inbox_count"] == 1

    await _remove_role_permission(
        db_session,
        role_id=test_user_employee.role_id,
        resource="risks",
        action="read",
    )
    db_session.expire(test_user_employee.role, ["permissions"])

    refreshed_resp = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_employee))
    assert refreshed_resp.status_code == 200
    assert refreshed_resp.json()["questionnaire_inbox_count"] == 0


@pytest.mark.asyncio
async def test_shell_summary_degrades_when_questionnaire_inbox_has_bad_data_shape(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    test_user_employee: User,
):
    from app.api.v1.endpoints.users import summary as users_summary_module

    async def raise_bad_data_shape(db, current_user):  # noqa: ANN001
        raise ValueError("corrupt questionnaire status")

    monkeypatch.setattr(users_summary_module, "_count_questionnaire_inbox", raise_bad_data_shape)

    response = await client.get("/api/v1/users/me/shell-summary", headers=_headers_for(test_user_employee))

    assert response.status_code == 200
    assert response.json()["questionnaire_inbox_count"] == 0


@pytest.mark.asyncio
async def test_shell_summary_coalesces_concurrent_cache_misses_without_blocking_other_user_api(
    client_factory,
    monkeypatch: pytest.MonkeyPatch,
    test_user_employee: User,
):
    from app.api.v1.endpoints.users import summary as users_summary_module

    count_started = asyncio.Event()
    release_count = asyncio.Event()
    count_calls = 0

    async def delayed_unread_count(_db, _current_user):
        nonlocal count_calls
        count_calls += 1
        count_started.set()
        await release_count.wait()
        return 7

    async def zero_count(_db, _current_user):
        return 0

    monkeypatch.setattr(
        users_summary_module,
        "count_visible_unread_notifications",
        delayed_unread_count,
    )
    monkeypatch.setattr(users_summary_module, "_count_pending_approvals", zero_count)
    monkeypatch.setattr(users_summary_module, "_count_questionnaire_inbox", zero_count)

    async with client_factory(current_user=test_user_employee) as concurrent_client:
        shell_requests = [
            asyncio.create_task(concurrent_client.get("/api/v1/users/me/shell-summary"))
            for _ in range(16)
        ]
        await asyncio.wait_for(count_started.wait(), timeout=1)

        capabilities = await asyncio.wait_for(
            concurrent_client.get("/api/v1/auth/me/capabilities"),
            timeout=1,
        )
        release_count.set()
        responses = await asyncio.gather(*shell_requests)

    assert capabilities.status_code == 200
    assert all(response.status_code == 200 for response in responses)
    assert all(response.json()["unread_notifications_count"] == 7 for response in responses)
    assert count_calls == 1


@pytest.mark.asyncio
async def test_dashboard_overview_returns_expected_shape(
    client: AsyncClient,
    test_user: User,
):
    response = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user))
    assert response.status_code == 200
    data = response.json()
    assert "summary" in data
    assert "department_metrics" in data
    assert "gross_distribution" in data
    assert "net_distribution" in data
    assert "control_trends" in data
    assert "risk_trends" in data
    assert "kri_breach_trends" in data
    assert "generated_at" in data


@pytest.mark.asyncio
async def test_dashboard_overview_omits_issue_widgets_without_issue_permission(
    client: AsyncClient,
    test_user_employee: User,
):
    response = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user_employee))
    assert response.status_code == 200
    data = response.json()
    assert data["issue_summary"] is None
    assert data["issue_aging"] is None
    assert data["issue_severity"] is None


@pytest.mark.asyncio
async def test_dashboard_overview_cache_returns_stale_data_until_expiry(
    client: AsyncClient,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.api.v1.endpoints.dashboard import overview as overview_module

    state = {"summary_total_controls": 1}

    async def fake_summary(**kwargs):
        return DashboardSummaryResponse(
            total_controls=state["summary_total_controls"],
            total_risks=0,
            risk_thresholds={"critical": 15, "high": 10, "medium": 5},
        )

    async def fake_department_metrics(**kwargs):
        return []

    async def fake_distribution(**kwargs):
        return RiskDistributionResponse(distribution=[])

    async def fake_control_trends(**kwargs):
        return [ControlFrequencyTrend(period="2026-W10", execution_count=1)]

    async def fake_risk_trends(**kwargs):
        return [RiskTrendPoint(period="2026-03", total_new=1, critical_new=0)]

    async def fake_kri_trends(**kwargs):
        return [KRIBreachTrendPoint(period="2026-03", total_entries=1, breached_entries=0)]

    async def fake_issue_metrics(**kwargs):
        from app.services._dashboard_metrics.issues import IssueDashboardMetricsBundle

        return IssueDashboardMetricsBundle(
            summary=IssueDashboardSummaryResponse(
                open_issues=1,
                overdue_issues=0,
                high_severity_open=0,
                median_days_open=1,
            ),
            aging=IssueAgingResponse(buckets=[IssueAgingBucket(bucket="0-7", count=1)]),
            severity=IssueSeverityBreakdownResponse(items=[IssueSeverityBreakdownItem(severity="low", count=1)]),
        )

    monkeypatch.setattr(overview_module, "build_dashboard_summary_metrics", fake_summary)
    monkeypatch.setattr(overview_module, "load_department_dashboard_metrics", fake_department_metrics)
    monkeypatch.setattr(overview_module, "load_risk_distribution", fake_distribution)
    monkeypatch.setattr(overview_module, "load_control_trends", fake_control_trends)
    monkeypatch.setattr(overview_module, "load_risk_trends", fake_risk_trends)
    monkeypatch.setattr(overview_module, "load_kri_breach_trends", fake_kri_trends)
    monkeypatch.setattr(overview_module, "build_issue_dashboard_metrics_bundle", fake_issue_metrics)

    first_resp = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user))
    assert first_resp.status_code == 200
    assert DashboardOverviewResponse(**first_resp.json()).summary.total_controls == 1

    state["summary_total_controls"] = 2

    cached_resp = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user))
    assert cached_resp.status_code == 200
    assert DashboardOverviewResponse(**cached_resp.json()).summary.total_controls == 1

    DASHBOARD_OVERVIEW_CACHE.expire_all()
    refreshed_resp = await client.get("/api/v1/dashboard/overview", headers=_headers_for(test_user))
    assert refreshed_resp.status_code == 200
    assert DashboardOverviewResponse(**refreshed_resp.json()).summary.total_controls == 2


@pytest.mark.asyncio
async def test_orphaned_items_overview_cache_returns_stale_data_until_expiry(
    client: AsyncClient,
    db_session: AsyncSession,
    test_department,
    test_user: User,
    test_user_cro: User,
):
    risk_one = Risk(
        risk_id_code="R-ORPH-001",
        name="Orphan Risk One",
        process="Ops",
        description="",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk_one)
    await db_session.flush()
    db_session.add(
        OrphanedItem(
            item_type="risk",
            item_id=risk_one.id,
            previous_owner_id=test_user.id,
            status="pending",
        )
    )
    await db_session.commit()

    first_resp = await client.get("/api/v1/orphaned-items/overview", headers=_headers_for(test_user_cro))
    assert first_resp.status_code == 200
    assert first_resp.json()["stats"]["total_count"] == 1
    assert first_resp.json()["items"][0]["item_name"] == "Orphan Risk One"

    # Mutating an underlying entity without touching orphaned_items keeps the
    # revision key unchanged, so the TTL cache returns stale display metadata
    # until expiry.
    risk_one.name = "Orphan Risk One Renamed"
    await db_session.commit()

    cached_resp = await client.get("/api/v1/orphaned-items/overview", headers=_headers_for(test_user_cro))
    assert cached_resp.status_code == 200
    assert cached_resp.json()["items"][0]["item_name"] == "Orphan Risk One"

    ORPHAN_OVERVIEW_CACHE.expire_all()
    refreshed_resp = await client.get("/api/v1/orphaned-items/overview", headers=_headers_for(test_user_cro))
    assert refreshed_resp.status_code == 200
    assert refreshed_resp.json()["items"][0]["item_name"] == "Orphan Risk One Renamed"

    # Adding a new pending orphan (e.g. /scan or user deactivation in another
    # worker) changes the pending revision key and immediately busts the cache.
    risk_two = Risk(
        risk_id_code="R-ORPH-002",
        name="Orphan Risk Two",
        process="Ops",
        description="",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk_two)
    await db_session.flush()
    db_session.add(
        OrphanedItem(
            item_type="risk",
            item_id=risk_two.id,
            previous_owner_id=test_user.id,
            status="pending",
        )
    )
    await db_session.commit()

    invalidated_resp = await client.get("/api/v1/orphaned-items/overview", headers=_headers_for(test_user_cro))
    assert invalidated_resp.status_code == 200
    assert invalidated_resp.json()["stats"]["total_count"] == 2


@pytest.mark.asyncio
async def test_orphaned_items_overview_cache_key_includes_effective_permissions(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.api.v1.endpoints import orphaned_items as orphaned_items_module
    from app.core.permissions import get_effective_permissions

    async def fake_stats(db: AsyncSession, current_user: User) -> dict:
        permission_count = len(get_effective_permissions(current_user))
        return {
            "risk_count": permission_count,
            "control_count": 0,
            "kri_count": 0,
            "threat_count": 0,
            "process_count": 0,
            "asset_count": 0,
            "total_count": permission_count,
        }

    async def fake_items(**kwargs) -> list[dict]:
        return []

    monkeypatch.setattr(orphaned_items_module, "load_orphan_stats", fake_stats)
    monkeypatch.setattr(orphaned_items_module, "get_pending_orphans_with_details", fake_items)

    first_resp = await client.get("/api/v1/orphaned-items/overview", headers=_headers_for(test_user_cro))
    assert first_resp.status_code == 200
    assert first_resp.json()["stats"]["total_count"] == 1

    await _add_role_permission(
        db_session,
        role_id=test_user_cro.role_id,
        resource="reports",
        action="read",
    )
    db_session.expire(test_user_cro.role, ["permissions"])

    refreshed_resp = await client.get("/api/v1/orphaned-items/overview", headers=_headers_for(test_user_cro))
    assert refreshed_resp.status_code == 200
    assert refreshed_resp.json()["stats"]["total_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("second_resolution_offset", [0, -1])
async def test_orphan_overview_refreshes_after_resolution_with_same_or_earlier_timestamp(
    client: AsyncClient,
    db_session: AsyncSession,
    test_department,
    test_user: User,
    test_user_cro: User,
    second_resolution_offset: int,
):
    """Committed resolutions invalidate every worker even when max(time) is unchanged."""
    orphans = []
    for index in range(2):
        risk = Risk(
            risk_id_code=f"R-RESOLUTION-{index}", name=f"Resolution risk {index}",
            process="Ops", description="", category="Operational",
            department_id=test_department.id, owner_id=test_user.id,
            risk_type="operational", gross_probability=2, gross_impact=2,
            net_probability=2, net_impact=2, status=RiskStatus.active.value,
        )
        db_session.add(risk)
        await db_session.flush()
        orphan = OrphanedItem(
            item_type="risk", item_id=risk.id,
            previous_owner_id=test_user.id, status="pending",
        )
        db_session.add(orphan)
        orphans.append(orphan)
    await db_session.commit()
    headers = _headers_for(test_user_cro)
    first = await client.get("/api/v1/orphaned-items/overview", headers=headers)
    assert first.status_code == 200
    assert first.json()["stats"]["total_count"] == 2

    resolution_time = utc_now()
    for index, orphan in enumerate(orphans):
        orphan.status = "resolved"
        orphan.resolved_at = resolution_time + timedelta(seconds=second_resolution_offset if index else 0)
        await db_session.commit()
        # No process-local clear/expiry: emulate a resolution in another worker.
        refreshed = await client.get("/api/v1/orphaned-items/overview", headers=headers)
        assert refreshed.status_code == 200
        assert refreshed.json()["stats"]["total_count"] == 1 - index
        assert all(item["id"] != orphan.id for item in refreshed.json()["items"])
