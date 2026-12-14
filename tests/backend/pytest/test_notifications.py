"""Tests for notification API endpoints."""

import inspect
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models import (
    ApprovalRequest,
    Department,
    Issue,
    Notification,
    Permission,
    Process,
    Risk,
    RiskQuestionnaire,
    Role,
    RolePermission,
    User,
)
from app.models.approval_request import (
    ApprovalActionType,
    ApprovalResourceType,
    ApprovalStatus,
)
from app.models.notification import NotificationType
from app.models.risk import RiskStatus
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.models.user import AccessScope
from app.services._governed_mutations.process_identity import (
    new_governed_process_proposal,
)
from app.services.kri_deadline_service import KRIDeadlineService
from app.services.notification_service import NotificationService


def test_governed_notification_visibility_bounds_strict_validation_to_candidate_ids() -> None:
    from app.services import notification_visibility

    source = inspect.getsource(notification_visibility.visible_notification_clause)
    assert "valid_asset_approval_ids" in source
    assert "valid_vendor_approvals" in source
    assert "valid_threat_approvals" in source
    assert source.count("approval_ids=notification_approval_ids") >= 3
    assert "if approval_id in notification_approval_ids" not in source

    approval_clause = inspect.getsource(notification_visibility._approval_exists_clause)
    assert "_asset_approval_visibility_clause" not in approval_clause
    assert "_vendor_approval_visibility_clause" not in approval_clause


@pytest.mark.asyncio
async def test_asset_notification_resolver_queries_only_candidate_approval_ids(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    candidate = ApprovalRequest(
        id=900_001,
        resource_type=ApprovalResourceType.ASSET,
        resource_id=1,
        resource_name="Candidate Asset",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Candidate notification approval",
        status=ApprovalStatus.PENDING,
    )
    historical = ApprovalRequest(
        id=900_002,
        resource_type=ApprovalResourceType.ASSET,
        resource_id=2,
        resource_name="Historical Asset",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Unrelated historical approval",
        status=ApprovalStatus.PENDING,
    )
    db_session.add_all([candidate, historical])
    await db_session.flush()
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.GOVERNED_APPROVAL_ACTION_REQUIRED,
        title="Candidate Asset approval",
        message="Only this approval should reach strict Asset validation",
        resource_type="approval",
        resource_id=candidate.id,
    )
    await db_session.commit()

    asset_queries: list[tuple[str, object]] = []

    def capture_asset_query(
        _connection, _cursor, statement, parameters, _context, _executemany
    ) -> None:
        if (
            "FROM governed_mutation_proposals JOIN approval_requests" in statement
            and "governed_mutation_proposals.primary_resource_type" in statement
        ):
            asset_queries.append((statement, parameters))

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture_asset_query)
    try:
        response = await client.get(
            "/api/v1/notifications",
            headers=_headers_for(test_user_employee),
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture_asset_query)

    assert response.status_code == 200, response.text
    assert len(asset_queries) >= 2
    for statement, parameters in asset_queries:
        values = tuple(parameters.values()) if isinstance(parameters, dict) else tuple(parameters)
        assert "approval_request_id IN" in statement or "approval_requests.id IN" in statement
        assert candidate.id in values
        assert historical.id not in values


@pytest.mark.asyncio
async def test_threat_notification_validation_receives_exactly_callers_candidate_ids(
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    from app.services import notification_visibility
    from app.services._approval_queue.threat import (
        valid_threat_approvals as real_valid_threat_approvals,
    )

    candidate = ApprovalRequest(
        id=910_001,
        resource_type=ApprovalResourceType.THREAT,
        resource_id=1,
        resource_name="Candidate Threat",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Candidate threat notification approval",
        status=ApprovalStatus.PENDING,
    )
    historical = ApprovalRequest(
        id=910_002,
        resource_type=ApprovalResourceType.THREAT,
        resource_id=2,
        resource_name="Historical Threat",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Threat approval with no linked notification",
        status=ApprovalStatus.PENDING,
    )
    other_callers = ApprovalRequest(
        id=910_003,
        resource_type=ApprovalResourceType.THREAT,
        resource_id=3,
        resource_name="Other Caller Threat",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Threat approval notified to a different user",
        status=ApprovalStatus.PENDING,
    )
    db_session.add_all([candidate, historical, other_callers])
    await db_session.flush()
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.GOVERNED_APPROVAL_ACTION_REQUIRED,
        title="Candidate Threat approval",
        message="Only this approval id may reach Threat validation",
        resource_type="approval",
        resource_id=candidate.id,
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_cro.id,
        notification_type=NotificationType.GOVERNED_APPROVAL_ACTION_REQUIRED,
        title="Other caller Threat approval",
        message="Another caller's approval id must not leak in",
        resource_type="approval",
        resource_id=other_callers.id,
    )
    await db_session.commit()

    captured: list[dict[str, object]] = []

    async def spy(db, **kwargs):
        captured.append(dict(kwargs))
        return await real_valid_threat_approvals(db, **kwargs)

    monkeypatch.setattr(notification_visibility, "valid_threat_approvals", spy)

    response = await client.get(
        "/api/v1/notifications",
        headers=_headers_for(test_user_employee),
    )
    assert response.status_code == 200, response.text

    expected_candidate_ids = set(
        (
            await db_session.execute(
                select(Notification.resource_id).where(
                    Notification.user_id == test_user_employee.id,
                    func.lower(Notification.resource_type) == "approval",
                    Notification.resource_id.is_not(None),
                )
            )
        ).scalars()
    )
    assert expected_candidate_ids == {candidate.id}
    assert captured, "valid_threat_approvals was never called"
    for kwargs in captured:
        assert "approval_ids" in kwargs, "Threat validation was not bounded to candidate ids"
        received = set(kwargs["approval_ids"])
        assert received == expected_candidate_ids
        assert historical.id not in received
        assert other_callers.id not in received


@pytest.mark.asyncio
async def test_threat_validation_with_empty_candidate_set_executes_no_query(
    db_session: AsyncSession,
) -> None:
    from app.services._approval_queue.threat import valid_threat_approvals

    statements: list[str] = []

    def capture_statement(_connection, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement)

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture_statement)
    try:
        result = await valid_threat_approvals(db_session, approval_ids=frozenset())
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture_statement)

    assert result == {}
    assert statements == []


@pytest.mark.asyncio
async def test_notifications_without_approval_candidates_skip_threat_approval_scan(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_employee: User,
) -> None:
    from app.services._governed_mutations.threat_identity import THREAT_EDIT_KIND

    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.GOVERNED_APPROVAL_REQUEST_UPDATES,
        title="Unlinked notification",
        message="No approval notifications exist for this caller",
    )
    await db_session.commit()

    threat_scans: list[str] = []

    def capture_threat_scan(_connection, _cursor, statement, parameters, _context, _executemany) -> None:
        values = tuple(parameters.values()) if isinstance(parameters, dict) else tuple(parameters or ())
        if "governed_mutation_proposals" in statement and THREAT_EDIT_KIND in values:
            threat_scans.append(statement)

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture_threat_scan)
    try:
        response = await client.get(
            "/api/v1/notifications",
            headers=_headers_for(test_user_employee),
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture_threat_scan)

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1
    assert threat_scans == []


def _headers_for(user) -> dict[str, str]:
    return {"X-Mock-User-Id": str(user.id)}


async def _create_hidden_risk_for_employee(
    db_session: AsyncSession,
    *,
    owner_id: int,
) -> Risk:
    hidden_department = Department(
        name="Notification Hidden Department",
        code="NOTIF-HIDDEN",
        description="Out-of-scope notification test department",
    )
    db_session.add(hidden_department)
    await db_session.flush()

    risk = Risk(
        risk_id_code="R-NOTIF-HIDDEN-001",
        name="Hidden Notification Risk",
        process="Operations",
        description="Out-of-scope linked resource",
        category="Operational",
        department_id=hidden_department.id,
        owner_id=owner_id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.flush()
    return risk


async def _create_manager_scoped_user(
    db_session: AsyncSession,
    *,
    manager_id: int,
    role_id: int,
) -> User:
    user = User(
        name="Manager Scoped Notification User",
        email="manager.scoped.notifications@test.com",
        department_id=None,
        manager_id=manager_id,
        role_id=role_id,
        is_active=True,
        access_scope=AccessScope.MANAGER,
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _create_issue_for_notifications(
    db_session: AsyncSession,
    *,
    department_id: int,
    owner_user_id: int | None,
    created_by_id: int | None,
    title: str = "Notification issue",
) -> Issue:
    issue = Issue(
        title=title,
        description="Issue linked to a notification visibility test",
        severity="medium",
        status="open",
        source_type="manual",
        department_id=department_id,
        owner_user_id=owner_user_id,
        created_by_id=created_by_id,
    )
    db_session.add(issue)
    await db_session.flush()
    return issue


async def _grant_issues_read(db_session: AsyncSession, role: Role) -> None:
    permission = Permission(resource="issues", action="read", description="Read issues")
    db_session.add(permission)
    await db_session.flush()
    db_session.add(RolePermission(role_id=role.id, permission_id=permission.id))
    await db_session.commit()
    db_session.expire(role, ["permissions"])


@pytest.mark.asyncio
async def test_list_notifications_empty(auth_client: AsyncClient):
    """Test that empty list is returned for user with no notifications."""
    response = await auth_client.get("/api/v1/notifications")
    assert response.status_code == 200
    data = response.json()
    assert data["items"] == []
    assert data["total"] == 0
    assert data["unread_count"] == 0


@pytest.mark.asyncio
async def test_list_notifications_combines_total_and_unread_aggregate(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_employee,
):
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Unread notification",
        message="Unread pagination evidence",
    )
    read_notification = await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Read notification",
        message="Read pagination evidence",
    )
    read_notification.is_read = True
    await db_session.commit()

    statements: list[str] = []

    def capture_statement(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture_statement)
    try:
        response = await client.get(
            "/api/v1/notifications?skip=0&limit=1",
            headers=_headers_for(test_user_employee),
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture_statement)

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert data["unread_count"] == 1
    assert len(data["items"]) == 1

    aggregate_queries = [
        statement
        for statement in statements
        if statement.lstrip().lower().startswith("select count(")
        and "FROM notifications" in statement
    ]
    assert len(aggregate_queries) == 1
    assert aggregate_queries[0].split("\n", 1)[0].lower().count("count(") == 2


@pytest.mark.asyncio
async def test_list_notifications_filters_linked_resources_without_current_visibility(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro,
    test_user_employee,
):
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Generic reminder",
        message="Visible user-owned reminder",
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Hidden linked risk",
        message="This linked resource is no longer visible",
        resource_type="risk",
        resource_id=hidden_risk.id,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["unread_count"] == 1
    assert [item["title"] for item in data["items"]] == ["Generic reminder"]

    count_response = await client.get(
        "/api/v1/notifications/unread/count", headers=_headers_for(test_user_employee)
    )
    assert count_response.status_code == 200
    assert count_response.json() == {"count": 1}


@pytest.mark.asyncio
async def test_notifications_and_shell_summary_support_manager_derived_scope(
    db_session: AsyncSession,
    client: AsyncClient,
    test_department,
    test_role_employee,
    test_user_cro,
):
    manager_scoped_user = await _create_manager_scoped_user(
        db_session,
        manager_id=test_user_cro.id,
        role_id=test_role_employee.id,
    )
    risk = Risk(
        risk_id_code="R-NOTIF-MANAGER-SCOPE-001",
        name="Manager Scoped Notification Risk",
        process="Operations",
        description="Visible through manager-derived department scope",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.flush()

    await NotificationService.create_notification(
        db=db_session,
        user_id=manager_scoped_user.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Manager scoped linked risk",
        message="Visible through manager-derived department scope",
        resource_type="risk",
        resource_id=risk.id,
    )
    await db_session.commit()
    manager_scoped_user_id = manager_scoped_user.id
    db_session.expunge_all()

    headers = {"X-Mock-User-Id": str(manager_scoped_user_id)}
    response = await client.get("/api/v1/notifications", headers=headers)
    count_response = await client.get(
        "/api/v1/notifications/unread/count", headers=headers
    )
    shell_response = await client.get("/api/v1/users/me/shell-summary", headers=headers)

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["unread_count"] == 1
    assert [item["title"] for item in data["items"]] == ["Manager scoped linked risk"]
    assert count_response.status_code == 200
    assert count_response.json() == {"count": 1}
    assert shell_response.status_code == 200
    assert shell_response.json()["unread_notifications_count"] == 1


@pytest.mark.asyncio
async def test_issue_notifications_require_issues_read_for_list_count_and_shell_summary(
    db_session: AsyncSession,
    client: AsyncClient,
    test_department,
    test_user_employee,
):
    issue = await _create_issue_for_notifications(
        db_session,
        department_id=test_department.id,
        owner_user_id=test_user_employee.id,
        created_by_id=test_user_employee.id,
        title="Hidden issue notification",
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.ISSUE_ASSIGNED,
        title="Issue linked notification",
        message="Should be hidden without issues read",
        resource_type="issue",
        resource_id=issue.id,
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Generic issue-adjacent reminder",
        message="Generic notification remains visible",
    )
    await db_session.commit()

    headers = _headers_for(test_user_employee)
    response = await client.get("/api/v1/notifications", headers=headers)
    count_response = await client.get(
        "/api/v1/notifications/unread/count", headers=headers
    )
    shell_response = await client.get("/api/v1/users/me/shell-summary", headers=headers)

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["unread_count"] == 1
    assert [item["title"] for item in data["items"]] == [
        "Generic issue-adjacent reminder"
    ]
    assert count_response.status_code == 200
    assert count_response.json() == {"count": 1}
    assert shell_response.status_code == 200
    assert shell_response.json()["unread_notifications_count"] == 1


@pytest.mark.asyncio
async def test_privileged_user_can_trigger_manual_kri_deadline_check(
    client_cro: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    calls = 0

    async def fake_check_kri_deadlines(db):
        nonlocal calls
        calls += 1
        assert db is not None
        return {"total_kris_checked": 3, "notifications_created": 1}

    monkeypatch.setattr(
        KRIDeadlineService, "check_kri_deadlines", fake_check_kri_deadlines
    )

    response = await client_cro.post("/api/v1/notifications/trigger-kri-check")

    assert response.status_code == 200
    assert response.json() == {
        "status": "completed",
        "results": {"total_kris_checked": 3, "notifications_created": 1},
    }
    assert calls == 1


@pytest.mark.asyncio
async def test_unprivileged_user_cannot_trigger_manual_kri_deadline_check(
    client_employee: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fail_if_called(db):
        raise AssertionError("deadline check should not run for unprivileged users")

    monkeypatch.setattr(KRIDeadlineService, "check_kri_deadlines", fail_if_called)

    response = await client_employee.post("/api/v1/notifications/trigger-kri-check")

    assert response.status_code == 403
    assert "Only Admin, CRO, or Risk Manager" in response.json()["detail"]


@pytest.mark.asyncio
async def test_issue_notifications_visible_with_issues_read_and_matching_scope(
    db_session: AsyncSession,
    client: AsyncClient,
    test_department,
    test_role_employee,
    test_user_employee,
):
    await _grant_issues_read(db_session, test_role_employee)
    issue = await _create_issue_for_notifications(
        db_session,
        department_id=test_department.id,
        owner_user_id=test_user_employee.id,
        created_by_id=test_user_employee.id,
        title="Visible issue notification",
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.ISSUE_ASSIGNED,
        title="Visible issue linked notification",
        message="Visible with issues read and issue scope",
        resource_type="issue",
        resource_id=issue.id,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["unread_count"] == 1
    assert [item["title"] for item in data["items"]] == [
        "Visible issue linked notification"
    ]


@pytest.mark.asyncio
async def test_global_scope_does_not_bypass_issue_notification_read_permission(
    db_session: AsyncSession,
    client: AsyncClient,
    test_department,
    test_role_employee,
    test_user_cro,
):
    global_user = User(
        name="Global User Without Issues Read",
        email="global.no.issues.read@test.com",
        department_id=None,
        role_id=test_role_employee.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(global_user)
    await db_session.flush()
    issue = await _create_issue_for_notifications(
        db_session,
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
        title="Global hidden issue notification",
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=global_user.id,
        notification_type=NotificationType.ISSUE_ASSIGNED,
        title="Global issue linked notification",
        message="Global scope alone should not show issue notifications",
        resource_type="issue",
        resource_id=issue.id,
    )
    await db_session.commit()
    global_user_id = global_user.id
    db_session.expunge_all()

    response = await client.get(
        "/api/v1/notifications", headers={"X-Mock-User-Id": str(global_user_id)}
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 0
    assert data["items"] == []
    assert data["unread_count"] == 0


@pytest.mark.asyncio
async def test_notification_list_and_count_do_not_use_per_row_visibility_checks(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    test_user_cro,
    test_user_employee,
):
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    for index in range(25):
        await NotificationService.create_notification(
            db=db_session,
            user_id=test_user_employee.id,
            notification_type=NotificationType.APPROVAL_PENDING,
            title=f"Hidden linked risk {index}",
            message="This linked resource is no longer visible",
            resource_type="risk",
            resource_id=hidden_risk.id,
        )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Visible generic reminder",
        message="Visible user-owned reminder",
    )
    await db_session.commit()

    async def fail_per_row_visibility(*_args, **_kwargs) -> bool:
        raise AssertionError(
            "list/count paths must use set-based notification visibility"
        )

    monkeypatch.setattr(
        "app.services.notification_visibility.can_view_notification_resource",
        fail_per_row_visibility,
    )

    response = await client.get(
        "/api/v1/notifications?limit=1", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["unread_count"] == 1
    assert [item["title"] for item in data["items"]] == ["Visible generic reminder"]

    count_response = await client.get(
        "/api/v1/notifications/unread/count", headers=_headers_for(test_user_employee)
    )
    assert count_response.status_code == 200
    assert count_response.json() == {"count": 1}


@pytest.mark.asyncio
async def test_large_linked_approval_notification_set_preserves_list_count_and_read_parity(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    approvals = [
        ApprovalRequest(
            resource_type=ApprovalResourceType.ASSET,
            resource_id=index + 1,
            resource_name=f"Untrusted Asset approval {index}",
            action_type=ApprovalActionType.EDIT,
            requested_by_id=test_user_cro.id,
            reason="No governed proposal exists",
            status=ApprovalStatus.PENDING,
        )
        for index in range(1_025)
    ]
    db_session.add_all(approvals)
    await db_session.flush()
    hidden = [
        Notification(
            user_id=test_user_employee.id,
            type=NotificationType.GOVERNED_APPROVAL_ACTION_REQUIRED,
            title=f"Hidden approval {index}",
            message="Must stay hidden without a correlated valid proposal",
            resource_type="approval",
            resource_id=approval.id,
        )
        for index, approval in enumerate(approvals)
    ]
    db_session.add_all(hidden)
    generic = Notification(
        user_id=test_user_employee.id,
        type=NotificationType.KRI_DUE_SOON,
        title="Visible generic notification",
        message="Large linked sets must not change generic visibility",
    )
    db_session.add(generic)
    await db_session.commit()

    headers = _headers_for(test_user_employee)
    page = await client.get("/api/v1/notifications?limit=1", headers=headers)
    count = await client.get("/api/v1/notifications/unread/count", headers=headers)
    hidden_read = await client.post(
        f"/api/v1/notifications/{hidden[-1].id}/read", headers=headers
    )
    generic_read = await client.post(
        f"/api/v1/notifications/{generic.id}/read", headers=headers
    )

    assert page.status_code == 200, page.text
    assert page.json()["total"] == 1
    assert page.json()["unread_count"] == 1
    assert [item["id"] for item in page.json()["items"]] == [generic.id]
    assert count.json() == {"count": 1}
    assert hidden_read.status_code == 404
    assert generic_read.status_code == 200
    assert generic_read.json() == {"unread_count": 0}


@pytest.mark.asyncio
async def test_notifications_hide_unknown_linked_resources_with_ids(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_employee,
):
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Unsupported linked notification",
        message="Unknown resource should not leak",
        resource_type="external_case",
        resource_id=42,
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_TOMORROW,
        title="Generic typed reminder",
        message="Missing resource id is generic",
        resource_type="external_case",
        resource_id=None,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["unread_count"] == 1
    assert [item["title"] for item in data["items"]] == ["Generic typed reminder"]


@pytest.mark.asyncio
async def test_scenario_approval_notifications_require_resource_visibility(
    db_session: AsyncSession,
    client: AsyncClient,
    test_department,
    test_user_cro,
    test_user_employee,
):
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    visible_risk = Risk(
        risk_id_code="R-NOTIF-SCENARIO-001",
        name="Visible Scenario Approval Risk",
        process="Operations",
        description="In-scope scenario approval target",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
    )
    db_session.add(visible_risk)
    await db_session.flush()

    visible_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=visible_risk.id,
        resource_name=visible_risk.name,
        action_type=ApprovalActionType.EDIT,
        pending_changes={"name": {"old": visible_risk.name, "new": "Updated"}},
        requested_by_id=test_user_cro.id,
        reason="Scenario approver with visible resource",
        status=ApprovalStatus.PENDING,
        scenario_approver_roles=["employee"],
    )
    hidden_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=hidden_risk.id,
        resource_name=hidden_risk.name,
        action_type=ApprovalActionType.EDIT,
        pending_changes={"name": {"old": hidden_risk.name, "new": "Updated"}},
        requested_by_id=test_user_cro.id,
        reason="Scenario approver without visible resource",
        status=ApprovalStatus.PENDING,
        scenario_approver_roles=["employee"],
    )
    db_session.add_all([visible_approval, hidden_approval])
    await db_session.flush()

    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Visible scenario approval",
        message="Scenario approval target is visible",
        resource_type="approval",
        resource_id=visible_approval.id,
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Hidden scenario approval",
        message="Scenario approval target is hidden",
        resource_type="approval",
        resource_id=hidden_approval.id,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert [item["title"] for item in data["items"]] == ["Visible scenario approval"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_kind", ["department", "manager"])
async def test_governed_process_notification_inbox_uses_fixed_resolver_policy(
    db_session: AsyncSession,
    client: AsyncClient,
    test_department: Department,
    test_user_employee: User,
    test_user_risk_manager: User,
    test_user_cro: User,
    scope_kind: str,
):
    hidden_department = Department(
        name=f"Hidden Notification Requester {scope_kind}",
        code=f"NOTIF-REQUESTER-{scope_kind.upper()}",
        description="Requester deliberately lacks Process scope",
    )
    excluded_role = Role(
        name=f"excluded_notification_approver_{scope_kind}",
        display_name="Excluded Notification Approver",
        description="Global approval writer outside fixed Process roles",
    )
    approval_permission = Permission(
        resource="approvals",
        action="write",
        description="Resolve approvals",
    )
    db_session.add_all([hidden_department, excluded_role, approval_permission])
    await db_session.flush()
    db_session.add(
        RolePermission(
            role_id=excluded_role.id,
            permission_id=approval_permission.id,
        )
    )
    excluded_user = User(
        name="Excluded Notification Approver",
        email=f"excluded.notification.{scope_kind}@test.com",
        department_id=test_department.id,
        role_id=excluded_role.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(excluded_user)

    test_user_employee.access_scope = AccessScope.DEPARTMENT
    test_user_employee.department_id = hidden_department.id
    test_user_cro.access_scope = (
        AccessScope.DEPARTMENT if scope_kind == "department" else AccessScope.MANAGER
    )
    test_user_cro.department_id = (
        test_department.id if scope_kind == "department" else None
    )
    test_user_cro.manager_id = (
        test_user_risk_manager.id if scope_kind == "manager" else None
    )

    process = Process(
        f_code=f"F-NOTIF-{scope_kind.upper()}",
        l0_area="Operations",
        l1_process="Notification approval parity",
        process_owner_user_id=test_user_risk_manager.id,
        owning_department_id=test_department.id,
    )
    db_session.add(process)
    await db_session.flush()
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.PROCESS,
        resource_id=process.id,
        resource_name=process.f_code,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Notification SQL must match fixed resolver policy",
        status=ApprovalStatus.PENDING,
        scenario_key="protected_process_edit",
        scenario_approver_roles=["cro"],
    )
    db_session.add(approval)
    await db_session.flush()
    db_session.add(
        new_governed_process_proposal(
            approval_request_id=approval.id,
            requested_by_id=test_user_employee.id,
            process_id=process.id,
            process_name=process.f_code,
            approver_roles=["cro"],
            base_governance_version=1,
            before_snapshot={"notes": None},
            after_snapshot={"notes": "Reviewed"},
            raw_before={"notes": None},
            raw_after={"notes": "Reviewed"},
            derived_impact_snapshot={
                "before": {"cif": "yes", "criticality_class": "critical"},
                "after": {"cif": "yes", "criticality_class": "critical"},
            },
        )
    )
    await db_session.commit()
    await db_session.refresh(approval, ["governed_mutation_proposal"])

    reviewer_notifications = await NotificationService.notify_governed_action_required(
        db_session,
        approval,
        event="submitted",
    )
    requester_notification = await NotificationService.notify_governed_request_update(
        db_session,
        approval,
        outcome="cancelled",
    )
    hidden_governed_notification = await NotificationService.create_notification(
        db=db_session,
        user_id=excluded_user.id,
        notification_type=NotificationType.GOVERNED_APPROVAL_ACTION_REQUIRED,
        title="Hidden governed Process notification",
        message="Excluded role must not recover this linked notification",
        resource_type="approval",
        resource_id=approval.id,
    )
    legacy_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=987_655,
        resource_name="Legacy notification approval",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Legacy privileged notification visibility",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(legacy_approval)
    await db_session.flush()
    legacy_notification = await NotificationService.create_notification(
        db=db_session,
        user_id=excluded_user.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Visible legacy approval notification",
        message="Non-Process privileged behavior remains unchanged",
        resource_type="approval",
        resource_id=legacy_approval.id,
    )
    await db_session.commit()

    assert len(reviewer_notifications) == 1
    reviewer_notification = reviewer_notifications[0]
    assert requester_notification is not None
    assert hidden_governed_notification is not None
    assert legacy_notification is not None

    reviewer_headers = _headers_for(test_user_cro)
    reviewer_page = await client.get("/api/v1/notifications", headers=reviewer_headers)
    reviewer_count = await client.get(
        "/api/v1/notifications/unread/count", headers=reviewer_headers
    )
    assert reviewer_page.json()["total"] == 1
    assert reviewer_page.json()["unread_count"] == 1
    assert reviewer_count.json() == {"count": 1}
    reviewer_read = await client.post(
        f"/api/v1/notifications/{reviewer_notification.id}/read",
        headers=reviewer_headers,
    )
    assert reviewer_read.status_code == 200, reviewer_read.text
    assert reviewer_read.json() == {"unread_count": 0}

    requester_headers = _headers_for(test_user_employee)
    requester_page = await client.get(
        "/api/v1/notifications", headers=requester_headers
    )
    assert requester_page.json()["total"] == 1
    assert requester_page.json()["unread_count"] == 1
    requester_read = await client.post(
        f"/api/v1/notifications/{requester_notification.id}/read",
        headers=requester_headers,
    )
    assert requester_read.status_code == 200, requester_read.text

    excluded_headers = _headers_for(excluded_user)
    excluded_page = await client.get("/api/v1/notifications", headers=excluded_headers)
    excluded_count = await client.get(
        "/api/v1/notifications/unread/count", headers=excluded_headers
    )
    assert excluded_page.json()["total"] == 1
    assert excluded_page.json()["unread_count"] == 1
    assert [item["id"] for item in excluded_page.json()["items"]] == [
        legacy_notification.id
    ]
    assert excluded_count.json() == {"count": 1}
    hidden_read = await client.post(
        f"/api/v1/notifications/{hidden_governed_notification.id}/read",
        headers=excluded_headers,
    )
    assert hidden_read.status_code == 404, hidden_read.text
    legacy_read = await client.post(
        f"/api/v1/notifications/{legacy_notification.id}/read",
        headers=excluded_headers,
    )
    assert legacy_read.status_code == 200, legacy_read.text
    assert legacy_read.json() == {"unread_count": 0}


@pytest.mark.asyncio
async def test_mark_as_read_returns_visible_unread_count(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro,
    test_user_employee,
):
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    visible_notification = await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_DUE_SOON,
        title="Visible unread",
        message="Visible user-owned reminder",
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Hidden unread",
        message="Hidden linked reminder",
        resource_type="risk",
        resource_id=hidden_risk.id,
    )
    await db_session.commit()

    response = await client.post(
        f"/api/v1/notifications/{visible_notification.id}/read",
        headers=_headers_for(test_user_employee),
    )

    assert response.status_code == 200
    assert response.json() == {"unread_count": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("dialect", ["sqlite", pytest.param("postgresql", marks=pytest.mark.postgres)])
async def test_approval_notifications_follow_detail_visibility(
    db_session: AsyncSession,
    async_engine,
    dialect: str,
    client: AsyncClient,
    test_user_cro,
    test_user_employee,
):
    if async_engine.dialect.name != dialect:
        pytest.skip(f"{dialect} case runs only against a {dialect} test database")
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    requester_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=hidden_risk.id,
        resource_name=hidden_risk.name,
        action_type=ApprovalActionType.EDIT,
        pending_changes={"name": {"old": hidden_risk.name, "new": "Updated"}},
        requested_by_id=test_user_employee.id,
        reason="Requester should still see their approval notification",
        status=ApprovalStatus.PENDING,
    )
    # Same hidden risk, but a different action: the ux_approval_pending index allows only one
    # pending approval per (resource_type, resource_id, action_type). SQLite tables are built
    # from model metadata, which does not declare that migration-only index.
    hidden_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=hidden_risk.id,
        resource_name=hidden_risk.name,
        action_type=ApprovalActionType.DELETE,
        requested_by_id=test_user_cro.id,
        reason="Out-of-scope approval should be hidden",
        status=ApprovalStatus.PENDING,
    )
    db_session.add_all([requester_approval, hidden_approval])
    await db_session.flush()

    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Requester approval",
        message="Requester-visible approval",
        resource_type="approval",
        resource_id=requester_approval.id,
    )
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Hidden approval",
        message="Approval target is not visible",
        resource_type="approval",
        resource_id=hidden_approval.id,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert [item["title"] for item in data["items"]] == ["Requester approval"]


@pytest.mark.asyncio
async def test_questionnaire_notifications_require_questionnaire_read_visibility(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro,
    test_user_employee,
):
    now = utc_now()
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    questionnaire = RiskQuestionnaire(
        risk_id=hidden_risk.id,
        assigned_to_user_id=test_user_employee.id,
        sent_by_user_id=test_user_cro.id,
        status=RiskQuestionnaireStatus.sent,
        template_key="default",
        template_version="1",
        sent_at=now,
        due_at=now + timedelta(days=7),
    )
    db_session.add(questionnaire)
    await db_session.flush()

    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.QUESTIONNAIRE_SENT,
        title="Hidden questionnaire",
        message="Questionnaire risk is not visible",
        resource_type="questionnaire",
        resource_id=questionnaire.id,
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications", headers=_headers_for(test_user_employee)
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 0
    assert data["items"] == []
    assert data["unread_count"] == 0


@pytest.mark.asyncio
async def test_list_notifications_returns_user_own(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user,
):
    """Test that user only sees their own notifications."""
    # Create notification for test_user
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Test Notification",
        message="Test message",
    )
    await db_session.commit()

    response = await auth_client.get("/api/v1/notifications")
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 1
    assert data["items"][0]["title"] == "Test Notification"
    assert data["total"] == 1


@pytest.mark.asyncio
async def test_unread_count(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user,
):
    """Test unread count endpoint."""
    # Create 2 unread notifications
    for i in range(2):
        await NotificationService.create_notification(
            db=db_session,
            user_id=test_user.id,
            notification_type=NotificationType.APPROVAL_PENDING,
            title=f"Notification {i}",
            message="Message",
        )
    await db_session.commit()

    response = await auth_client.get("/api/v1/notifications/unread/count")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2


@pytest.mark.asyncio
async def test_mark_as_read(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user,
):
    """Test marking a notification as read returns updated unread count."""
    notification = await NotificationService.create_notification(
        db=db_session,
        user_id=test_user.id,
        notification_type=NotificationType.APPROVAL_RESOLVED,
        title="Read This",
        message="Message",
    )
    await db_session.commit()

    # Mark as read - now returns 200 with unread_count
    response = await auth_client.post(f"/api/v1/notifications/{notification.id}/read")
    assert response.status_code == 200
    data = response.json()
    assert "unread_count" in data
    assert (
        data["unread_count"] == 0
    )  # Should be 0 after marking the only notification as read

    # Verify via separate endpoint too
    count_response = await auth_client.get("/api/v1/notifications/unread/count")
    assert count_response.json()["count"] == 0


@pytest.mark.asyncio
async def test_mark_as_read_not_found(auth_client: AsyncClient):
    """Test 404 for non-existent notification."""
    response = await auth_client.post("/api/v1/notifications/99999/read")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_mark_as_read_not_owner(
    db_session: AsyncSession,
    auth_client: AsyncClient,  # admin user
    test_user_employee,  # different user
):
    """Test 404 when accessing another user's notification."""
    # Create notification for employee (not the auth_client user)
    notification = await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Employee Only",
        message="Message",
    )
    await db_session.commit()

    # Try to mark as read with admin client - should fail with 404
    response = await auth_client.post(f"/api/v1/notifications/{notification.id}/read")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_mark_as_unread_persists_and_is_idempotent(
    db_session: AsyncSession,
    client: AsyncClient,
    test_user_cro,
    test_user_employee,
):
    """Marking one read notification unread returns the authoritative visible count."""
    hidden_risk = await _create_hidden_risk_for_employee(
        db_session,
        owner_id=test_user_cro.id,
    )
    notification = await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_RESOLVED,
        title="Read again",
        message="Message",
    )
    notification.is_read = True
    await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Hidden unread",
        message="Hidden linked reminder",
        resource_type="risk",
        resource_id=hidden_risk.id,
    )
    await db_session.commit()
    headers = _headers_for(test_user_employee)

    first_response = await client.post(
        f"/api/v1/notifications/{notification.id}/unread",
        headers=headers,
    )
    second_response = await client.post(
        f"/api/v1/notifications/{notification.id}/unread",
        headers=headers,
    )
    inbox_response = await client.get(
        "/api/v1/notifications?unread_only=true",
        headers=headers,
    )
    count_response = await client.get(
        "/api/v1/notifications/unread/count",
        headers=headers,
    )

    assert first_response.status_code == 200
    assert first_response.json() == {"unread_count": 1}
    assert second_response.status_code == 200
    assert second_response.json() == {"unread_count": 1}
    assert [item["id"] for item in inbox_response.json()["items"]] == [notification.id]
    assert count_response.json() == {"count": 1}


@pytest.mark.asyncio
async def test_mark_as_unread_hides_missing_and_other_users_notifications(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user_employee,
):
    """Missing and non-owned notification ids expose the same not-found response."""
    other_user_notification = await NotificationService.create_notification(
        db=db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        title="Employee only",
        message="Message",
    )
    other_user_notification.is_read = True
    await db_session.commit()

    missing_response = await auth_client.post("/api/v1/notifications/99999/unread")
    other_user_response = await auth_client.post(
        f"/api/v1/notifications/{other_user_notification.id}/unread"
    )

    assert missing_response.status_code == 404
    assert other_user_response.status_code == 404
    assert missing_response.json() == other_user_response.json()
    assert missing_response.json() == {"detail": "Notification not found"}


@pytest.mark.asyncio
async def test_mark_all_as_read(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user,
):
    """Test marking all notifications as read."""
    # Create 3 unread notifications
    for i in range(3):
        await NotificationService.create_notification(
            db=db_session,
            user_id=test_user.id,
            notification_type=NotificationType.KRI_DUE_SOON,
            title=f"Notification {i}",
            message="Message",
        )
    await db_session.commit()

    # Verify 3 unread
    count_response = await auth_client.get("/api/v1/notifications/unread/count")
    assert count_response.json()["count"] == 3

    # Mark all as read
    response = await auth_client.post("/api/v1/notifications/read-all")
    assert response.status_code == 204

    # Verify 0 unread
    count_response = await auth_client.get("/api/v1/notifications/unread/count")
    assert count_response.json()["count"] == 0
