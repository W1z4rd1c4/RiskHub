"""Regression tests for Wave 4A deadlock, schema/migration, N+1, IDOR, orphan, and out-of-tx I/O fixes."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.datetime_utils import utc_now
from app.models import (
    Asset,
    Control,
    Department,
    Issue,
    IssueException,
    IssueExceptionStatus,
    IssueRemediationPlan,
    IssueRemediationStatus,
    IssueSeverity,
    IssueStatus,
    KeyRiskIndicator,
    LocalAuthDelivery,
    Notification,
    NotificationType,
    OrphanedItem,
    OutboxEvent,
    Permission,
    Process,
    Risk,
    RiskQuestionnaire,
    RiskQuestionnaireStatus,
    Role,
    RolePermission,
    User,
    Vendor,
    VendorContract,
    VendorSubOutsourcing,
)
from app.models.user import AccessScope
from app.services._ict_register_lifecycle.lifecycle import (
    archive_process_detail,
    restore_process_detail,
)
from app.services._issue_workflow.exceptions import approve_exception
from app.services._kri_history.queries import get_due_soon_kris, get_overdue_kris
from app.services._orphaned_items.flagging import flag_orphaned_items
from app.services._orphaned_items.resolution import (
    resolve_orphan,
    submit_orphan_reassignment,
    validate_resolution_context,
)
from app.services.notification_creation_helpers import find_existing_notification
from app.services.outbox.dispatcher import dispatch_pending_outbox_events


@pytest.mark.asyncio
async def test_process_archive_and_restore_block_cross_department_idor(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
) -> None:
    """HIGH-1: Department-scoped user with processes:delete cannot archive/restore another dept's Process."""
    from app.core.exceptions import NotFoundError

    other_dept = Department(name="Other Dept IDOR", code="IDOR-OTHER", is_active=True)
    db_session.add(other_dept)
    await db_session.flush()

    perm_read = (
        await db_session.execute(
            select(Permission).where(Permission.resource == "processes", Permission.action == "read")
        )
    ).scalar_one_or_none()
    if perm_read is None:
        perm_read = Permission(resource="processes", action="read", description="Read processes")
        db_session.add(perm_read)
    perm_delete = (
        await db_session.execute(
            select(Permission).where(Permission.resource == "processes", Permission.action == "delete")
        )
    ).scalar_one_or_none()
    if perm_delete is None:
        perm_delete = Permission(resource="processes", action="delete", description="Delete processes")
        db_session.add(perm_delete)
    await db_session.flush()

    scoped_role = Role(
        name="dept_process_deleter",
        display_name="Dept Process Deleter",
        description="Dept-scoped process deleter",
    )
    db_session.add(scoped_role)
    await db_session.flush()
    db_session.add_all(
        [
            RolePermission(role_id=scoped_role.id, permission_id=perm_read.id),
            RolePermission(role_id=scoped_role.id, permission_id=perm_delete.id),
        ]
    )
    scoped_user = User(
        email="dept_deleter@example.com",
        name="Dept Deleter",
        role_id=scoped_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(scoped_user)
    await db_session.flush()

    # Reload scoped_user with role + permissions eagerly loaded.
    from app.core.user_query_options import user_selectinload_options

    scoped_user = (
        await db_session.execute(
            select(User).where(User.id == scoped_user.id).options(*user_selectinload_options(include_permissions=True))
        )
    ).scalar_one()

    foreign_process = Process(
        f_code="F-IDOR-01",
        l0_area="Core",
        l1_process="Foreign Process",
        process_owner_user_id=test_user_employee.id,
        owning_department_id=other_dept.id,
    )
    db_session.add(foreign_process)
    await db_session.commit()

    with pytest.raises(NotFoundError):
        await archive_process_detail(
            db=db_session,
            process_id=foreign_process.id,
            current_user=scoped_user,
        )

    await db_session.refresh(foreign_process)
    assert foreign_process.is_archived is False

    # Even if already archived, cross-department user cannot restore it by ID.
    foreign_process.is_archived = True
    await db_session.commit()

    with pytest.raises(NotFoundError):
        await restore_process_detail(
            db=db_session,
            process_id=foreign_process.id,
            current_user=scoped_user,
        )

    await db_session.refresh(foreign_process)
    assert foreign_process.is_archived is True


@pytest.mark.asyncio
async def test_department_delete_blocks_active_process_asset_issue_and_batches_counts(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_user_employee: User,
) -> None:
    """HIGH-9: Department soft-delete checks active Process, Asset, open Issue, and GET uses batched counts."""
    dept = Department(name="Wave4A Blocker Dept", code="W4A-BLK", is_active=True)
    extra_dept_a = Department(name="Wave4A Extra A", code="W4A-EXA", is_active=True)
    extra_dept_b = Department(name="Wave4A Extra B", code="W4A-EXB", is_active=True)
    db_session.add_all([dept, extra_dept_a, extra_dept_b])
    await db_session.commit()

    # 1. Active Process blocks deletion.
    proc = Process(
        f_code="F-DEPT-BLK",
        l0_area="Ops",
        l1_process="Blocking Process",
        process_owner_user_id=test_user_employee.id,
        owning_department_id=dept.id,
    )
    db_session.add(proc)
    await db_session.commit()

    resp = await client_cro.delete(f"/api/v1/riskhub/departments/{dept.id}")
    assert resp.status_code == 400
    assert "active processes" in resp.json()["detail"]

    proc.is_archived = True
    await db_session.commit()

    # 2. Active Asset blocks deletion.
    asset = Asset(
        name="Blocking Asset",
        business_owner_user_id=test_user_employee.id,
        ict_owner_user_id=test_user_employee.id,
        owning_department_id=dept.id,
    )
    db_session.add(asset)
    await db_session.commit()

    resp = await client_cro.delete(f"/api/v1/riskhub/departments/{dept.id}")
    assert resp.status_code == 400
    assert "active assets" in resp.json()["detail"]

    asset.is_archived = True
    await db_session.commit()

    # 3. Open Issue blocks deletion.
    issue = Issue(
        title="Blocking Open Issue",
        severity=IssueSeverity.medium,
        status=IssueStatus.open,
        department_id=dept.id,
    )
    db_session.add(issue)
    await db_session.commit()

    resp = await client_cro.delete(f"/api/v1/riskhub/departments/{dept.id}")
    assert resp.status_code == 400
    assert "open issues" in resp.json()["detail"]

    issue.status = IssueStatus.closed
    await db_session.commit()

    # 4. Pending process orphan blocks deletion even when the Process itself is archived.
    orphan = OrphanedItem(
        item_type="process",
        item_id=proc.id,
        previous_owner_id=test_user_employee.id,
        status="pending",
    )
    db_session.add(orphan)
    await db_session.commit()

    resp = await client_cro.delete(f"/api/v1/riskhub/departments/{dept.id}")
    assert resp.status_code == 400
    assert "pending orphans" in resp.json()["detail"]

    orphan.status = "resolved"
    await db_session.commit()

    # 5. Batched GET /riskhub/departments executes constant number of SQL queries regardless of N.
    sync_engine = db_session.get_bind()
    executed_sql: list[str] = []

    def _count_queries(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            executed_sql.append(statement)

    event.listen(sync_engine, "before_cursor_execute", _count_queries)
    try:
        list_resp = await client_cro.get("/api/v1/riskhub/departments")
    finally:
        event.remove(sync_engine, "before_cursor_execute", _count_queries)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) >= 4
    # Constant batch queries (auth + departments + 9 grouped count queries) — well below 1+9*N.
    assert len(executed_sql) <= 20, f"Expected batched queries, got {len(executed_sql)}"

    # 6. Now department with no active blockers deletes cleanly.
    resp = await client_cro.delete(f"/api/v1/riskhub/departments/{dept.id}")
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_kri_overdue_and_due_soon_queries_avoid_missing_greenlet_and_filter_in_sql(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H1: get_overdue_kris and get_due_soon_kris eager-load Risk.owner (no MissingGreenlet) and filter via SQL."""
    from datetime import date

    from app.services._kri_history import clock as kri_clock

    # Pick a date within 7 days of end of month (June 26 -> June 30 is 4 days away, May 31 is overdue).
    monkeypatch.setattr(kri_clock, "today", lambda: date(2026, 6, 26))

    risk = Risk(
        risk_id_code="R-KRI-MG-1",
        name="KRI MissingGreenlet Risk",
        process="Finance",
        description="Risk for KRI overdue/due-soon test",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    db_session.add(risk)
    await db_session.flush()

    overdue_kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Overdue Monthly KRI",
        description="Missing May report, no explicit reporting_owner_id",
        current_value=5.0,
        lower_limit=0.0,
        upper_limit=10.0,
        frequency="monthly",
        reporting_owner_id=None,
        last_period_end=date(2026, 4, 30),
    )
    up_to_date_kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Reported June KRI",
        description="Already reported for June",
        current_value=5.0,
        lower_limit=0.0,
        upper_limit=10.0,
        frequency="monthly",
        reporting_owner_id=None,
        last_period_end=date(2026, 6, 30),
    )
    db_session.add_all([overdue_kri, up_to_date_kri])
    await db_session.commit()

    # Expire identity map so any missing selectinload on Risk.owner would raise MissingGreenlet!
    db_session.expire_all()
    overdue_rows = await get_overdue_kris(db_session)
    assert [row["kri_id"] for row in overdue_rows] == [overdue_kri.id]
    assert overdue_rows[0]["reporting_owner_name"] == test_user_employee.name

    db_session.expire_all()
    due_soon_rows = await get_due_soon_kris(db_session)
    assert [row["kri_id"] for row in due_soon_rows] == [overdue_kri.id]
    assert due_soon_rows[0]["reporting_owner_name"] == test_user_employee.name


@pytest.mark.asyncio
async def test_orphan_validation_rejects_admin_inactive_dept_and_archived_risk(
    db_session: AsyncSession,
    test_department: Department,
    test_user_platform_admin: User,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    """C5 hardening: reject RoleType.ADMIN, inactive Department, and archived target_risk."""
    inactive_dept = Department(name="Inactive Target Dept", code="INACT-ORPH", is_active=False)
    db_session.add(inactive_dept)
    await db_session.flush()

    active_risk = Risk(
        risk_id_code="R-ORPH-VAL-1",
        name="Active Risk",
        process="Ops",
        description="Active",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    archived_risk = Risk(
        risk_id_code="R-ORPH-VAL-ARCH",
        name="Archived Risk",
        process="Ops",
        description="Archived",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        is_archived=True,
        status="archived",
    )
    control = Control(
        name="Orphan Validation Control",
        description="Control",
        department_id=test_department.id,
        control_owner_id=test_user_employee.id,
        frequency="monthly",
        status="active",
    )
    db_session.add_all([active_risk, archived_risk, control])
    await db_session.flush()

    kri = KeyRiskIndicator(
        risk_id=active_risk.id,
        metric_name="Orphan Validation KRI",
        description="KRI",
        current_value=5.0,
        lower_limit=1.0,
        upper_limit=10.0,
        frequency="monthly",
        reporting_owner_id=test_user_employee.id,
    )
    db_session.add(kri)
    await db_session.flush()

    risk_orphan = OrphanedItem(
        item_type="risk", item_id=active_risk.id, previous_owner_id=test_user_employee.id, status="pending"
    )
    control_orphan = OrphanedItem(
        item_type="control", item_id=control.id, previous_owner_id=test_user_employee.id, status="pending"
    )
    kri_orphan = OrphanedItem(
        item_type="kri", item_id=kri.id, previous_owner_id=test_user_employee.id, status="pending"
    )
    db_session.add_all([risk_orphan, control_orphan, kri_orphan])
    await db_session.commit()

    # 1. RoleType.ADMIN rejected for Risk, Control, and KRI
    with pytest.raises(ValueError, match="Platform admins cannot own business risks"):
        await validate_resolution_context(
            db_session,
            orphan_id=risk_orphan.id,
            new_owner_id=test_user_platform_admin.id,
            department_id=test_department.id,
        )
    with pytest.raises(ValueError, match="Platform admins cannot own business controls"):
        await validate_resolution_context(
            db_session,
            orphan_id=control_orphan.id,
            new_owner_id=test_user_platform_admin.id,
            department_id=test_department.id,
        )
    with pytest.raises(ValueError, match="Platform admins cannot own business KRIs"):
        await validate_resolution_context(
            db_session,
            orphan_id=kri_orphan.id,
            new_owner_id=test_user_platform_admin.id,
            target_risk_id=active_risk.id,
        )

    # 2. Inactive target Department rejected
    global_cro = User(
        email="global_cro_orph@example.com",
        name="Global CRO",
        role_id=test_user_cro.role_id,
        department_id=None,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add(global_cro)
    await db_session.commit()

    with pytest.raises(ValueError, match="Target department must be active"):
        await validate_resolution_context(
            db_session,
            orphan_id=risk_orphan.id,
            new_owner_id=global_cro.id,
            department_id=inactive_dept.id,
        )

    # 3. Archived target_risk rejected for Control and KRI
    with pytest.raises(ValueError, match="is archived"):
        await validate_resolution_context(
            db_session,
            orphan_id=control_orphan.id,
            new_owner_id=test_user_cro.id,
            department_id=test_department.id,
            target_risk_id=archived_risk.id,
        )
    with pytest.raises(ValueError, match="is archived"):
        await validate_resolution_context(
            db_session,
            orphan_id=kri_orphan.id,
            new_owner_id=test_user_cro.id,
            target_risk_id=archived_risk.id,
        )

    # 4. Resolving KRI orphan with new_owner_id updates reporting_owner_id cleanly
    resolved_kri_orphan = await resolve_orphan(
        db_session,
        orphan_id=kri_orphan.id,
        resolved_by_id=test_user_cro.id,
        new_owner_id=test_user_cro.id,
        target_risk_id=active_risk.id,
    )
    assert resolved_kri_orphan.status == "resolved"
    await db_session.refresh(kri)
    assert kri.reporting_owner_id == test_user_cro.id


@pytest.mark.asyncio
async def test_flag_orphaned_items_handles_kri_issue_plan_and_questionnaire_owners(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    """Deactivation flags KRI reporting_owner, unassigns open Issues/Plans, and reassigns open Questionnaires."""
    risk_by_cro = Risk(
        risk_id_code="R-FLAG-DEACT-1",
        name="CRO Risk",
        process="Ops",
        description="Owned by CRO",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    db_session.add(risk_by_cro)
    await db_session.flush()

    kri = KeyRiskIndicator(
        risk_id=risk_by_cro.id,
        metric_name="Reported By Employee KRI",
        description="KRI",
        current_value=2.0,
        lower_limit=0.0,
        upper_limit=5.0,
        frequency="monthly",
        reporting_owner_id=test_user_employee.id,
    )
    issue = Issue(
        title="Employee Open Issue",
        severity=IssueSeverity.medium,
        status=IssueStatus.open,
        department_id=test_department.id,
        owner_user_id=test_user_employee.id,
    )
    db_session.add_all([kri, issue])
    await db_session.flush()

    plan = IssueRemediationPlan(
        issue_id=issue.id,
        status=IssueRemediationStatus.active,
        owner_user_id=test_user_employee.id,
    )
    questionnaire = RiskQuestionnaire(
        risk_id=risk_by_cro.id,
        assigned_to_user_id=test_user_employee.id,
        sent_by_user_id=test_user_cro.id,
        status=RiskQuestionnaireStatus.sent,
        template_key="risk_assessment_v1",
        template_version="1.0",
        sent_at=utc_now(),
        due_at=utc_now() + timedelta(days=7),
    )
    db_session.add_all([plan, questionnaire])
    await db_session.commit()

    created = await flag_orphaned_items(db_session, test_user_employee.id)
    await db_session.commit()

    assert any(row.item_type == "kri" and row.item_id == kri.id for row in created)
    await db_session.refresh(issue)
    await db_session.refresh(plan)
    await db_session.refresh(questionnaire)
    assert issue.owner_user_id is None
    assert plan.owner_user_id is None
    assert questionnaire.assigned_to_user_id == test_user_cro.id


@pytest.mark.asyncio
async def test_issue_exception_approval_expires_stale_and_blocks_active_duplicate(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    """HIGH-10: approve_exception expires stale rows and returns 409 on active duplicates."""
    from app.core.exceptions import ConflictError

    issue = Issue(
        title="Exception Concurrency Issue",
        severity=IssueSeverity.high,
        status=IssueStatus.in_progress,
        department_id=test_department.id,
        owner_user_id=test_user_employee.id,
    )
    db_session.add(issue)
    await db_session.flush()

    past_approved = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.approved,
        reason="Old exception",
        requested_by_id=test_user_employee.id,
        approved_by_id=test_user_cro.id,
        requested_at=utc_now() - timedelta(days=10),
        approved_at=utc_now() - timedelta(days=9),
        expires_at=utc_now() - timedelta(days=1),
    )
    req_one = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.requested,
        reason="Renewal exception",
        requested_by_id=test_user_employee.id,
        requested_at=utc_now(),
    )
    req_two = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.requested,
        reason="Competing exception",
        requested_by_id=test_user_employee.id,
        requested_at=utc_now(),
    )
    db_session.add_all([past_approved, req_one, req_two])
    await db_session.commit()

    # Approving req_one automatically transitions past_approved -> expired and succeeds under partial unique index.
    approved = await approve_exception(
        db_session,
        issue=issue,
        exception=req_one,
        expires_at=utc_now() + timedelta(days=14),
        actor=test_user_cro,
    )
    await db_session.commit()

    await db_session.refresh(past_approved)
    assert past_approved.status == IssueExceptionStatus.expired
    assert approved.status == IssueExceptionStatus.approved

    # Approving req_two while req_one is active and unexpired raises 409 ConflictError.
    with pytest.raises(ConflictError, match="active approved exception"):
        await approve_exception(
            db_session,
            issue=issue,
            exception=req_two,
            expires_at=utc_now() + timedelta(days=20),
            actor=test_user_cro,
        )


@pytest.mark.asyncio
async def test_find_existing_notification_handles_duplicate_rows(
    db_session: AsyncSession,
    test_user_employee: User,
) -> None:
    """find_existing_notification returns the latest notification instead of raising MultipleResultsFound."""
    first = Notification(
        user_id=test_user_employee.id,
        type=NotificationType.KRI_OVERDUE,
        title="Overdue 1",
        message="First",
        resource_type="kri",
        resource_id=999,
    )
    second = Notification(
        user_id=test_user_employee.id,
        type=NotificationType.KRI_OVERDUE,
        title="Overdue 2",
        message="Second",
        resource_type="kri",
        resource_id=999,
    )
    db_session.add_all([first, second])
    await db_session.commit()

    found = await find_existing_notification(
        db_session,
        user_id=test_user_employee.id,
        notification_type=NotificationType.KRI_OVERDUE,
        resource_type="kri",
        resource_id=999,
    )
    assert found is not None
    assert found.id == second.id


@pytest.mark.asyncio
async def test_governed_archived_vendor_and_asset_orphan_reassignment_by_governance_user(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
    test_user_risk_manager: User,
) -> None:
    """HIGH-7 & C2: Governance user (without assets:write/vendors:write) can resolve archived orphaned Asset/Vendor."""
    from app.models.approval_scenario import ApprovalScenario
    from app.services._governed_mutations import (
        approve_asset_mutation,
        approve_vendor_mutation,
    )

    # Ensure accountability reassignment scenario requires approval.
    acct_scenario = (
        await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == "accountability_reassignment"))
    ).scalar_one_or_none()
    if acct_scenario is None:
        acct_scenario = ApprovalScenario(
            key="accountability_reassignment",
            display_name="Accountability Reassignment",
            description="Governed accountability reassignment",
            requires_approval=True,
            approver_roles=["cro", "risk_manager"],
        )
        db_session.add(acct_scenario)
    else:
        acct_scenario.requires_approval = True
        acct_scenario.approver_roles = ["cro", "risk_manager"]

    # Create a Governance operator with users:write (can_manage_users) but NO assets:write or vendors:write.
    perm_users_write = (
        await db_session.execute(select(Permission).where(Permission.resource == "users", Permission.action == "write"))
    ).scalar_one_or_none()
    if perm_users_write is None:
        perm_users_write = Permission(resource="users", action="write", description="Manage users")
        db_session.add(perm_users_write)
        await db_session.flush()

    gov_role = Role(
        name="governance_orphan_operator",
        display_name="Governance Operator",
        description="Governance operator",
    )
    db_session.add(gov_role)
    await db_session.flush()
    db_session.add(RolePermission(role_id=gov_role.id, permission_id=perm_users_write.id))
    gov_user = User(
        email="gov_orphan_op@example.com",
        name="Governance Operator",
        role_id=gov_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add(gov_user)
    await db_session.flush()

    archived_asset = Asset(
        name="Archived Orphan Asset",
        business_owner_user_id=test_user_employee.id,
        ict_owner_user_id=test_user_employee.id,
        owning_department_id=test_department.id,
        is_archived=True,
    )
    archived_vendor = Vendor(
        name="Archived Orphan Vendor",
        process="Core Ops",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_employee.id,
        is_archived=True,
    )
    db_session.add_all([archived_asset, archived_vendor])
    await db_session.flush()

    asset_orphan = OrphanedItem(
        item_type="asset",
        item_id=archived_asset.id,
        responsibility_role="business_owner",
        previous_owner_id=test_user_employee.id,
        status="pending",
    )
    vendor_orphan = OrphanedItem(
        item_type="vendor",
        item_id=archived_vendor.id,
        responsibility_role="outsourcing_owner",
        previous_owner_id=test_user_employee.id,
        status="pending",
    )
    db_session.add_all([asset_orphan, vendor_orphan])
    await db_session.commit()

    # Submit & approve archived orphaned Asset reassignment.
    asset_queued = await submit_orphan_reassignment(
        db_session,
        orphan_id=asset_orphan.id,
        resolved_by_id=gov_user.id,
        new_owner_id=test_user_cro.id,
        department_id=test_department.id,
        request_reason="Governance reassignment of archived orphaned Asset",
    )
    asset_approval_id = json.loads(asset_queued.body)["approval_id"]
    resolved_asset_approval = await approve_asset_mutation(
        db_session,
        approval_id=asset_approval_id,
        current_user=test_user_risk_manager,
        resolution_notes="Approved archived asset orphan reassignment",
    )
    assert resolved_asset_approval.status.value == "APPROVED"
    await db_session.refresh(archived_asset)
    await db_session.refresh(asset_orphan)
    assert archived_asset.business_owner_user_id == test_user_cro.id
    assert asset_orphan.status == "resolved"

    # Submit & approve archived orphaned Vendor reassignment.
    vendor_queued = await submit_orphan_reassignment(
        db_session,
        orphan_id=vendor_orphan.id,
        resolved_by_id=gov_user.id,
        new_owner_id=test_user_cro.id,
        request_reason="Governance reassignment of archived orphaned Vendor",
    )
    vendor_approval_id = json.loads(vendor_queued.body)["approval_id"]
    resolved_vendor_approval = await approve_vendor_mutation(
        db_session,
        approval_id=vendor_approval_id,
        current_user=test_user_risk_manager,
        resolution_notes="Approved archived vendor orphan reassignment",
    )
    assert resolved_vendor_approval.status.value == "APPROVED"
    await db_session.refresh(archived_vendor)
    await db_session.refresh(vendor_orphan)
    assert archived_vendor.outsourcing_owner_user_id == test_user_cro.id
    assert vendor_orphan.status == "resolved"


@pytest.mark.asyncio
async def test_sub_outsourcing_contract_move_rejected_when_child_depends_on_parent(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    """C2: _assert_sub_outsourcing_edit_chain rejects moving parent to a different contract when child references it."""
    from app.core.exceptions import ValidationError
    from app.services._governed_mutations.vendor_resolution import (
        _assert_sub_outsourcing_edit_chain,
    )

    vendor = Vendor(
        name="Chain Test Vendor",
        process="Core Ops",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add(vendor)
    await db_session.flush()

    contract_a = VendorContract(vendor_id=vendor.id, contract_reference="CON-A")
    contract_b = VendorContract(vendor_id=vendor.id, contract_reference="CON-B")
    db_session.add_all([contract_a, contract_b])
    await db_session.flush()

    parent = VendorSubOutsourcing(
        vendor_id=vendor.id,
        contract_id=contract_a.id,
        sub_provider_name="Parent Sub",
    )
    db_session.add(parent)
    await db_session.flush()

    child = VendorSubOutsourcing(
        vendor_id=vendor.id,
        contract_id=contract_a.id,
        predecessor_id=parent.id,
        sub_provider_name="Child Sub",
    )
    db_session.add(child)
    await db_session.commit()

    with pytest.raises(ValidationError, match="dependent entries reference it"):
        await _assert_sub_outsourcing_edit_chain(
            db_session,
            vendor.id,
            parent,
            {"contract_id": contract_b.id},
        )


@pytest.mark.asyncio
async def test_outbox_local_auth_smtp_runs_outside_open_db_transaction(
    async_engine,
    native_context,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H7: dispatch_pending_outbox_events executes local_auth.deliver SMTP outside any DB transaction."""
    from sqlalchemy.ext.asyncio.session import AsyncSessionTransaction

    from app.services._local_auth import delivery as local_auth_delivery
    from tests.backend.pytest.test_local_identity import create_invitation, latest_mail

    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    user_id = await create_invitation(client_factory, native_context, db_session, test_user, test_user_employee.role_id)
    row, _ = await latest_mail(db_session, native_context, user_id=user_id, kind="invitation")
    delivery_id = row.id

    open_transactions = 0
    original_aenter = AsyncSessionTransaction.__aenter__
    original_aexit = AsyncSessionTransaction.__aexit__

    async def tracked_aenter(self):
        nonlocal open_transactions
        res = await original_aenter(self)
        open_transactions += 1
        return res

    async def tracked_aexit(self, exc_type, exc, tb):
        nonlocal open_transactions
        try:
            return await original_aexit(self, exc_type, exc, tb)
        finally:
            open_transactions -= 1

    smtp_tx_counts: list[int] = []

    def fake_send_smtp(settings, *, delivery_id: str, payload: dict) -> None:
        smtp_tx_counts.append(open_transactions)

    monkeypatch.setattr(AsyncSessionTransaction, "__aenter__", tracked_aenter)
    monkeypatch.setattr(AsyncSessionTransaction, "__aexit__", tracked_aexit)
    monkeypatch.setattr(local_auth_delivery, "get_settings", lambda: native_context)
    monkeypatch.setattr(local_auth_delivery, "send_smtp", fake_send_smtp)

    processed = await dispatch_pending_outbox_events(sessionmaker, batch_size=10, lock_owner="wave4a-test")
    assert processed >= 1
    assert smtp_tx_counts == [0], f"SMTP ran while {smtp_tx_counts} DB transaction(s) were open!"

    async with sessionmaker() as verify_session:
        delivered = await verify_session.get(LocalAuthDelivery, delivery_id)
        assert delivered is not None
        assert delivered.status == "sent"
        assert delivered.ciphertext is None
        event_row = await verify_session.scalar(
            select(OutboxEvent).where(OutboxEvent.idempotency_key == f"local-auth-mail:{delivery_id}")
        )
        assert event_row is not None
        assert event_row.status == "succeeded"


@pytest.mark.asyncio
async def test_bootstrap_handoff_file_io_runs_outside_db_transaction(
    db_session: AsyncSession,
    native_context,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Area 4 H5: publish_handoff in _local_auth/bootstrap.py runs with db.in_transaction() == False."""
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.main import app
    from app.services._local_auth import bootstrap
    from app.services._local_auth.common import build_context

    trust = tmp_path / "approvers.json"
    trust.write_text(
        json.dumps(
            {
                "version": 1,
                "approvers": [
                    {
                        "id": str(i),
                        "name": f"Operator {i}",
                        "public_key": base64.b64encode(
                            Ed25519PrivateKey.generate().public_key().public_bytes_raw()
                        ).decode(),
                    }
                    for i in (1, 2)
                ],
            }
        )
    )
    trust.chmod(0o600)
    native_context.local_recovery_approvers_file = str(trust)
    ctx = await build_context(db_session, settings=native_context, redis=app.state.redis, source="wave4a-boot")

    handoff_dir = tmp_path / "handoff"
    handoff_dir.mkdir(mode=0o700)
    request = bootstrap.BootstrapRequest(
        "boot_admin@example.com",
        "boot_cro@example.com",
        str(handoff_dir / "admin.json"),
        str(handoff_dir / "cro.json"),
    )

    tx_states_during_publish: list[bool] = []
    original_publish = bootstrap.publish_handoff

    def spy_publish(path: str, payload: dict) -> None:
        tx_states_during_publish.append(db_session.in_transaction())
        original_publish(path, payload)

    monkeypatch.setattr(bootstrap, "publish_handoff", spy_publish)
    result = await bootstrap.bootstrap_native(db_session, ctx, request)

    assert result["status"] == "admin-enrollment-pending"
    assert tx_states_during_publish == [False, False], (
        f"publish_handoff ran inside open DB transaction: {tx_states_during_publish}"
    )


def test_wave4_migration_z5a6b7c8d9e0_cleanup_constraints_and_downgrade_rehearsal(
    tmp_path: Path,
) -> None:
    """H4/H5/HIGH-10: Rehearse z5a6b7c8d9e0 cleanup, indexes, constraints, and downgrade on SQLite."""
    import importlib.util

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from app.db.base import Base

    repo_root = Path(__file__).resolve().parents[3]
    migration_path = repo_root / "backend" / "alembic" / "versions" / "z5a6b7c8d9e0_wave4_indexes_and_constraints.py"
    spec = importlib.util.spec_from_file_location("riskhub_wave4_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert migration.revision == "z5a6b7c8d9e0"
    assert migration.down_revision == "y4z5a6b7c8d9"

    db_file = tmp_path / "wave4_migration_rehearsal.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)

    def run_op(fn) -> None:
        with engine.begin() as conn:
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                fn()

    # Start from the exact pre-migration schema (y4z5a6b7c8d9) by downgrading z5a6b7c8d9e0 first.
    run_op(migration.downgrade)

    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO departments (id, name, code, is_active, is_system) VALUES (1, 'Ops', 'OPS', 1, 0)")
        )
        conn.execute(
            text(
                "INSERT INTO roles (id, name, display_name, description, is_system, is_active) "
                "VALUES (1, 'employee', 'Employee', 'Emp', 0, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, role_id, department_id, is_active, access_scope) "
                "VALUES (1, 'u1@example.com', 'User 1', 1, 1, 1, 'department')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO risks (id, risk_id_code, name, process, description, category, department_id, owner_id, "
                "risk_type, gross_probability, gross_impact, gross_score, net_probability, net_impact, net_score, "
                "status, is_priority, is_archived) "
                "VALUES (1, 'R-MIG-1', 'Mig Risk', 'P', 'D', 'Cat', 1, 1, 'operational', "
                "2, 2, 4, 2, 2, 4, 'active', 0, 0)"
            )
        )
        # Seed duplicate pending NULL-role orphaned_items
        conn.execute(
            text(
                "INSERT INTO orphaned_items (id, item_type, item_id, responsibility_role, previous_owner_id, status) "
                "VALUES (1, 'risk', 1, NULL, 1, 'pending'), (2, 'risk', 1, NULL, 1, 'pending')"
            )
        )
        # Seed open issue + expired approved + two duplicate active approved exceptions
        conn.execute(
            text(
                "INSERT INTO issues (id, title, severity, status, source_type, department_id, opened_at) "
                "VALUES (1, 'Mig Issue', 'medium', 'open', 'manual', 1, '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO issue_exceptions (id, issue_id, status, reason, approved_at, expires_at) VALUES "
                "(1, 1, 'approved', 'Expired one', '2026-01-01 00:00:00', '2020-01-01 00:00:00'), "
                "(2, 1, 'approved', 'Active older', '2026-06-01 00:00:00', '2099-01-01 00:00:00'), "
                "(3, 1, 'approved', 'Active newer', '2026-06-02 00:00:00', '2099-01-01 00:00:00'), "
                "(4, 1, 'approved', 'Legacy NULL approved_at', NULL, '2099-01-01 00:00:00')"
            )
        )
        # Seed inverted, equal, and zero-tolerance KRI limits
        conn.execute(
            text(
                "INSERT INTO key_risk_indicators (id, risk_id, metric_name, description, current_value, "
                "lower_limit, upper_limit, unit, frequency, is_archived) VALUES "
                "(1, 1, 'Inverted KRI', 'desc', 5.0, 20.0, 10.0, '%', 'monthly', 0), "
                "(2, 1, 'Equal KRI', 'desc', 5.0, 10.0, 10.0, '%', 'monthly', 0), "
                "(3, 1, 'Zero Tolerance KRI', 'desc', 0.0, 0.0, 0.0, 'count', 'monthly', 0)"
            )
        )

    run_op(migration.upgrade)

    insp = inspect(engine)
    assert "ix_notifications_resource_type_id_type_created" in {ix["name"] for ix in insp.get_indexes("notifications")}
    assert "ix_activity_logs_entity_type_created_at" in {ix["name"] for ix in insp.get_indexes("activity_logs")}
    assert "uq_orphaned_items_pending_item_null_role" in {ix["name"] for ix in insp.get_indexes("orphaned_items")}
    assert "uq_issue_exceptions_active_approved" in {ix["name"] for ix in insp.get_indexes("issue_exceptions")}
    assert "ck_kris_lower_le_upper" in {ck["name"] for ck in insp.get_check_constraints("key_risk_indicators")}

    with engine.connect() as conn:
        # Duplicate pending null-role orphan cleaned down to 1
        assert conn.execute(text("SELECT COUNT(*) FROM orphaned_items WHERE status = 'pending'")).scalar() == 1
        # Only latest active approved exception remains 'approved'; NULL approved_at ranks LAST
        approved_ids = [
            row[0]
            for row in conn.execute(text("SELECT id FROM issue_exceptions WHERE status = 'approved' ORDER BY id")).all()
        ]
        assert approved_ids == [3]
        # Inverted KRI limits are normalized while valid equal/zero-tolerance limits stay untouched
        limits = conn.execute(text("SELECT id, lower_limit, upper_limit FROM key_risk_indicators ORDER BY id")).all()
        assert limits == [(1, 10.0, 20.0), (2, 10.0, 10.0), (3, 0.0, 0.0)]

    # Verify DB-level constraint enforcement
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO orphaned_items (item_type, item_id, responsibility_role, previous_owner_id, status) "
                "VALUES ('risk', 1, NULL, 1, 'pending')"
            )
        )
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO issue_exceptions (issue_id, status, reason, expires_at) "
                "VALUES (1, 'approved', 'Duplicate approved', '2099-01-01 00:00:00')"
            )
        )
    # Equal zero-tolerance limits (lower_limit == upper_limit == 0.0) are explicitly allowed
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_risk_indicators (risk_id, metric_name, description, current_value, "
                "lower_limit, upper_limit, unit, frequency, is_archived) "
                "VALUES (1, 'New Zero Tolerance KRI', 'desc', 0.0, 0.0, 0.0, 'count', 'monthly', 0)"
            )
        )
    # Inverted limits (lower_limit > upper_limit) are rejected by ck_kris_lower_le_upper
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO key_risk_indicators (risk_id, metric_name, description, current_value, "
                "lower_limit, upper_limit, unit, frequency, is_archived) "
                "VALUES (1, 'Bad KRI', 'desc', 5.0, 15.0, 10.0, '%', 'monthly', 0)"
            )
        )

    # Clean downgrade back to y4z5a6b7c8d9 and re-upgrade to z5a6b7c8d9e0
    run_op(migration.downgrade)
    insp_down = inspect(engine)
    assert "uq_issue_exceptions_active_approved" not in {ix["name"] for ix in insp_down.get_indexes("issue_exceptions")}
    assert "ck_kris_lower_le_upper" not in {ck["name"] for ck in insp_down.get_check_constraints("key_risk_indicators")}
    run_op(migration.upgrade)
    engine.dispose()


@pytest.mark.asyncio
async def test_r1a_1_process_and_asset_updates_reject_drift_without_post_dept_advisory_locks(
    db_session: AsyncSession,
    async_engine,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
    test_user_risk_manager: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1A #1: update_process_detail / update_asset_detail skip new advisory locks after Department FOR UPDATE."""
    from app.core.exceptions import ConflictError
    from app.core.user_query_options import user_selectinload_options
    from app.models.approval_scenario import ApprovalScenario
    from app.models.role import RoleType
    from app.schemas.asset import AssetUpdate
    from app.schemas.process import ProcessUpdate
    from app.services import _asset_owner_lock, _process_owner_lock
    from app.services._ict_register_lifecycle import (
        asset_lifecycle,
        asset_policy,
        lifecycle,
        policy,
    )

    # Seed accountability_reassignment as disabled so owning_department_id edits apply directly.
    acct = (
        await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == "accountability_reassignment"))
    ).scalar_one_or_none()
    if acct is None:
        db_session.add(
            ApprovalScenario(
                key="accountability_reassignment",
                display_name="Accountability Reassignment",
                description="Accountability reassignment",
                requires_approval=False,
                approver_roles=["cro", "risk_manager"],
            )
        )
    else:
        acct.requires_approval = False

    other_dept = Department(name="R1A1 Target Dept", code="R1A1-TGT", is_active=True)
    third_dept = Department(name="R1A1 Drift Dept", code="R1A1-DRF", is_active=True)
    db_session.add_all([other_dept, third_dept])
    await db_session.flush()

    dept_id = test_department.id
    other_dept_id = other_dept.id
    third_dept_id = third_dept.id
    emp_id = test_user_employee.id
    cro_id = test_user_cro.id
    rm_id = test_user_risk_manager.id

    proc = Process(
        f_code="F-R1A1-01",
        l0_area="Core",
        l1_process="Lock Order Process",
        process_owner_user_id=emp_id,
        owning_department_id=dept_id,
    )
    asset = Asset(
        name="R1A1 Lock Order Asset",
        business_owner_user_id=emp_id,
        ict_owner_user_id=emp_id,
        owning_department_id=dept_id,
    )
    db_session.add_all([proc, asset])
    await db_session.commit()
    proc_id = proc.id
    asset_id = asset.id

    async def reload_user(uid: int) -> User:
        return (
            await db_session.execute(
                select(User).where(User.id == uid).options(*user_selectinload_options(include_permissions=True))
            )
        ).scalar_one()

    # 1. Process update: lock_process_for_owner_mutation receives empty user_ids (no new advisory lock after Dept).
    process_lock_calls: list[tuple[tuple[int | None, ...], object]] = []
    orig_lock_process = policy.lock_process_for_owner_mutation

    async def spy_lock_process(
        db, *, process_id, user_ids, expected_owner_user_id=_process_owner_lock._OWNER_NOT_CHECKED
    ):
        process_lock_calls.append((tuple(user_ids), expected_owner_user_id))
        return await orig_lock_process(
            db,
            process_id=process_id,
            user_ids=user_ids,
            expected_owner_user_id=expected_owner_user_id,
        )

    monkeypatch.setattr(policy, "lock_process_for_owner_mutation", spy_lock_process)

    await lifecycle.update_process_detail(
        db=db_session,
        process_id=proc_id,
        payload=ProcessUpdate(owning_department_id=other_dept_id),
        current_user=await reload_user(cro_id),
    )
    assert process_lock_calls == [((), emp_id)]

    # 2. Concurrent Process owner drift raises ConflictError without acquiring a new advisory lock.
    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def drift_process_owner(
        db, *, process_id, user_ids, expected_owner_user_id=_process_owner_lock._OWNER_NOT_CHECKED
    ):
        async with sessionmaker() as other_sess, other_sess.begin():
            row = await other_sess.get(Process, process_id)
            assert row is not None
            row.process_owner_user_id = rm_id
        return await orig_lock_process(
            db,
            process_id=process_id,
            user_ids=user_ids,
            expected_owner_user_id=expected_owner_user_id,
        )

    monkeypatch.setattr(policy, "lock_process_for_owner_mutation", drift_process_owner)
    with pytest.raises(ConflictError, match="Process ownership changed concurrently"):
        await lifecycle.update_process_detail(
            db=db_session,
            process_id=proc_id,
            payload=ProcessUpdate(owning_department_id=dept_id),
            current_user=await reload_user(cro_id),
        )
    await db_session.rollback()

    # 3. Concurrent Process owning_department_id drift raises ConflictError.
    async def drift_process_dept(
        db, *, process_id, user_ids, expected_owner_user_id=_process_owner_lock._OWNER_NOT_CHECKED
    ):
        async with sessionmaker() as other_sess, other_sess.begin():
            row = await other_sess.get(Process, process_id)
            assert row is not None
            row.owning_department_id = third_dept_id
        return await orig_lock_process(
            db,
            process_id=process_id,
            user_ids=user_ids,
            expected_owner_user_id=expected_owner_user_id,
        )

    monkeypatch.setattr(policy, "lock_process_for_owner_mutation", drift_process_dept)
    with pytest.raises(ConflictError, match="Process department changed concurrently"):
        await lifecycle.update_process_detail(
            db=db_session,
            process_id=proc_id,
            payload=ProcessUpdate(owning_department_id=dept_id),
            current_user=await reload_user(cro_id),
        )
    await db_session.rollback()
    monkeypatch.setattr(policy, "lock_process_for_owner_mutation", orig_lock_process)

    # 4. Asset update: lock_asset_for_owner_mutation receives empty user_ids & rejects owner/department drift.
    asset_lock_calls: list[tuple[tuple[int | None, ...], object]] = []
    orig_lock_asset = asset_policy.lock_asset_for_owner_mutation

    async def spy_lock_asset(db, *, asset_id, user_ids, expected_owner_user_ids=_asset_owner_lock._OWNERS_NOT_CHECKED):
        asset_lock_calls.append((tuple(user_ids), expected_owner_user_ids))
        return await orig_lock_asset(
            db,
            asset_id=asset_id,
            user_ids=user_ids,
            expected_owner_user_ids=expected_owner_user_ids,
        )

    monkeypatch.setattr(asset_policy, "lock_asset_for_owner_mutation", spy_lock_asset)
    await asset_lifecycle.update_asset_detail(
        db=db_session,
        asset_id=asset_id,
        payload=AssetUpdate(owning_department_id=other_dept_id),
        current_user=await reload_user(cro_id),
    )
    assert asset_lock_calls == [((), (emp_id, emp_id))]

    async def drift_asset_owner(
        db, *, asset_id, user_ids, expected_owner_user_ids=_asset_owner_lock._OWNERS_NOT_CHECKED
    ):
        async with sessionmaker() as other_sess, other_sess.begin():
            row = await other_sess.get(Asset, asset_id)
            assert row is not None
            row.business_owner_user_id = rm_id
        return await orig_lock_asset(
            db,
            asset_id=asset_id,
            user_ids=user_ids,
            expected_owner_user_ids=expected_owner_user_ids,
        )

    monkeypatch.setattr(asset_policy, "lock_asset_for_owner_mutation", drift_asset_owner)
    with pytest.raises(ConflictError, match="Asset responsibilities changed concurrently"):
        await asset_lifecycle.update_asset_detail(
            db=db_session,
            asset_id=asset_id,
            payload=AssetUpdate(owning_department_id=dept_id),
            current_user=await reload_user(cro_id),
        )
    await db_session.rollback()

    async def drift_asset_dept(
        db, *, asset_id, user_ids, expected_owner_user_ids=_asset_owner_lock._OWNERS_NOT_CHECKED
    ):
        async with sessionmaker() as other_sess, other_sess.begin():
            row = await other_sess.get(Asset, asset_id)
            assert row is not None
            row.owning_department_id = third_dept_id
        return await orig_lock_asset(
            db,
            asset_id=asset_id,
            user_ids=user_ids,
            expected_owner_user_ids=expected_owner_user_ids,
        )

    monkeypatch.setattr(asset_policy, "lock_asset_for_owner_mutation", drift_asset_dept)
    with pytest.raises(ConflictError, match="Asset department changed concurrently"):
        await asset_lifecycle.update_asset_detail(
            db=db_session,
            asset_id=asset_id,
            payload=AssetUpdate(owning_department_id=dept_id),
            current_user=await reload_user(cro_id),
        )
    await db_session.rollback()
    monkeypatch.setattr(asset_policy, "lock_asset_for_owner_mutation", orig_lock_asset)

    # Also ensure DEPARTMENT_HEAD update_asset_detail has no MissingGreenlet after lock_asset_for_owner_mutation.
    dept_head_role = (
        await db_session.execute(select(Role).where(Role.name == RoleType.DEPARTMENT_HEAD))
    ).scalar_one_or_none()
    if dept_head_role is None:
        dept_head_role = Role(
            name=RoleType.DEPARTMENT_HEAD,
            display_name="Department Head",
            description="Department head",
        )
        db_session.add(dept_head_role)
        await db_session.flush()
    dept_head = User(
        email="r1a1_dept_head@example.com",
        name="R1A1 Dept Head",
        role_id=dept_head_role.id,
        department_id=third_dept_id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(dept_head)
    await db_session.commit()
    dept_head_id = dept_head.id
    db_session.expire_all()
    updated = await asset_lifecycle.update_asset_detail(
        db=db_session,
        asset_id=asset_id,
        payload=AssetUpdate(notes="Dept head edit ok"),
        current_user=await reload_user(dept_head_id),
    )
    assert updated.notes == "Dept head edit ok"


@pytest.mark.asyncio
async def test_r1a_2_process_asset_link_targets_do_not_reacquire_process_owner_lock_after_asset_lock(
    db_session: AsyncSession,
    async_engine,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
    test_user_risk_manager: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1A #2: _lock_process_and_asset_link_targets passes expected_owner_ids and rejects Process owner drift."""
    from app.core.exceptions import ConflictError
    from app.core.user_query_options import user_selectinload_options
    from app.services._governed_mutations import process_relationships
    from app.services._ict_register_lifecycle import asset_links

    cro_id = test_user_cro.id
    rm_id = test_user_risk_manager.id
    proc = Process(
        f_code="F-R1A2-01",
        l0_area="Core",
        l1_process="Link Lock Order Process",
        process_owner_user_id=test_user_employee.id,
        owning_department_id=test_department.id,
    )
    asset = Asset(
        name="R1A2 Link Lock Order Asset",
        business_owner_user_id=cro_id,
        ict_owner_user_id=cro_id,
        owning_department_id=test_department.id,
    )
    db_session.add_all([proc, asset])
    await db_session.commit()
    proc_id = proc.id
    asset_id = asset.id

    lock_events: list[str] = []
    orig_proc_lock = asset_links.acquire_process_owner_identity_locks
    orig_asset_lock = asset_links.acquire_asset_owner_identity_locks
    orig_rel_proc_lock = process_relationships.acquire_process_owner_identity_locks

    async def spy_proc(db, *, user_ids):
        lock_events.append("process_owner")
        return await orig_proc_lock(db, user_ids=user_ids)

    async def spy_asset(db, *, user_ids):
        lock_events.append("asset_owner")
        return await orig_asset_lock(db, user_ids=user_ids)

    async def spy_rel_proc(db, *, user_ids):
        lock_events.append("process_owner_after_asset")
        return await orig_rel_proc_lock(db, user_ids=user_ids)

    monkeypatch.setattr(asset_links, "acquire_process_owner_identity_locks", spy_proc)
    monkeypatch.setattr(asset_links, "acquire_asset_owner_identity_locks", spy_asset)
    monkeypatch.setattr(process_relationships, "acquire_process_owner_identity_locks", spy_rel_proc)

    impacted, locked_asset = await asset_links._lock_process_and_asset_link_targets(
        db_session,
        process_ids={proc_id},
        readable_process_id=proc_id,
        asset=asset,
        current_user=test_user_cro,
    )
    assert proc_id in impacted and locked_asset.id == asset_id
    assert lock_events == ["process_owner", "asset_owner"]
    await db_session.rollback()

    # Concurrent Process owner change after ASSET_OWNER_NS must fail with ConflictError instead of re-locking.
    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def drift_owner_after_asset_lock(db, *, user_ids):
        await spy_asset(db, user_ids=user_ids)
        async with sessionmaker() as other_sess, other_sess.begin():
            row = await other_sess.get(Process, proc_id)
            assert row is not None
            row.process_owner_user_id = rm_id

    lock_events.clear()
    monkeypatch.setattr(asset_links, "acquire_asset_owner_identity_locks", drift_owner_after_asset_lock)
    reloaded_asset = await db_session.get(Asset, asset_id)
    assert reloaded_asset is not None
    reloaded_cro = (
        await db_session.execute(
            select(User).where(User.id == cro_id).options(*user_selectinload_options(include_permissions=True))
        )
    ).scalar_one()
    with pytest.raises(ConflictError, match="Process ownership changed concurrently"):
        await asset_links._lock_process_and_asset_link_targets(
            db_session,
            process_ids={proc_id},
            readable_process_id=proc_id,
            asset=reloaded_asset,
            current_user=reloaded_cro,
        )
    assert lock_events == ["process_owner", "asset_owner"]


@pytest.mark.asyncio
async def test_r1a_3_extended_process_relationship_resolution_locks_related_asset_and_vendor_before_scenario(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
    test_user_risk_manager: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1A #3: approve_extended_process_mutation locks related Asset/Vendor before ApprovalScenario."""
    from app.models.approval_scenario import ApprovalScenario
    from app.schemas.asset import ProcessAssetLinkCreate
    from app.schemas.process import ProcessVendorLinkCreate
    from app.services._governed_mutations import resolution_extensions
    from app.services._ict_register_lifecycle.asset_links import add_asset_process_link
    from app.services._ict_register_lifecycle.vendor_links import (
        add_process_vendor_link,
    )

    for key, label in (
        ("protected_process_edit", "Protected Process"),
        ("protected_asset_edit", "Protected Asset"),
        ("protected_vendor_edit", "Protected Vendor"),
    ):
        scenario = (
            await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == key))
        ).scalar_one_or_none()
        if scenario is None:
            db_session.add(
                ApprovalScenario(
                    key=key,
                    display_name=label,
                    description=label,
                    requires_approval=True,
                    approver_roles=["cro", "risk_manager"],
                )
            )
        else:
            scenario.requires_approval = True
            scenario.approver_roles = ["cro", "risk_manager"]

    # High impact scores + cif_override derive cif == 'yes' (protected Process), while Asset/Vendor stay unprotected.
    proc = Process(
        f_code="F-R1A3-01",
        l0_area="Core",
        l1_process="Protected Relationship Process",
        process_owner_user_id=test_user_employee.id,
        owning_department_id=test_department.id,
        impact_financial=5,
        impact_regulatory=5,
        impact_reputational=5,
        rto_hours=4,
        cif_override="yes",
    )
    asset = Asset(
        name="R1A3 Related Unprotected Asset",
        business_owner_user_id=test_user_employee.id,
        ict_owner_user_id=test_user_employee.id,
        owning_department_id=test_department.id,
        preliminary_criticality="low",
    )
    vendor = Vendor(
        name="R1A3 Related Unprotected Vendor",
        process="Core",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_employee.id,
        replaceability="easily_substitutable",
    )
    db_session.add_all([proc, asset, vendor])
    await db_session.commit()

    orig_suffix = resolution_extensions.lock_governed_process_resolution_suffix
    recorded_locks: list[tuple[tuple[int, ...], tuple[int, ...]]] = []

    async def spy_suffix(db, *, process_ids, asset_ids=(), vendor_ids=(), **kwargs):
        recorded_locks.append((tuple(asset_ids), tuple(vendor_ids)))
        return await orig_suffix(
            db,
            process_ids=process_ids,
            asset_ids=asset_ids,
            vendor_ids=vendor_ids,
            **kwargs,
        )

    monkeypatch.setattr(resolution_extensions, "lock_governed_process_resolution_suffix", spy_suffix)

    # 1. Process-Asset link approval pre-locks asset.id before ApprovalScenario.
    queued_asset = await add_asset_process_link(
        db_session,
        asset_id=asset.id,
        payload=ProcessAssetLinkCreate(
            process_id=proc.id,
            significance="Podpůrná vazba",
            spof="Ne",
            is_primary=False,
            request_reason="Link unprotected asset to protected process",
        ),
        current_user=test_user_cro,
    )
    assert hasattr(queued_asset, "body")
    asset_approval_id = json.loads(queued_asset.body)["approval_id"]
    resolved_asset = await resolution_extensions.approve_extended_process_mutation(
        db_session,
        approval_id=asset_approval_id,
        current_user=test_user_risk_manager,
        resolution_notes="Approved asset link",
    )
    assert resolved_asset.status.value == "APPROVED"
    assert asset.id in recorded_locks[-1][0]

    # 2. Process-Vendor link approval pre-locks vendor.id before ApprovalScenario.
    vendor_version_before = vendor.governance_version
    queued_vendor = await add_process_vendor_link(
        db_session,
        process_id=proc.id,
        payload=ProcessVendorLinkCreate(
            vendor_id=vendor.id,
            direct_service_description="Support service",
            note="R1A3 test",
            request_reason="Link unprotected vendor to protected process",
        ),
        current_user=test_user_cro,
    )
    assert hasattr(queued_vendor, "body")
    vendor_approval_id = json.loads(queued_vendor.body)["approval_id"]
    resolved_vendor = await resolution_extensions.approve_extended_process_mutation(
        db_session,
        approval_id=vendor_approval_id,
        current_user=test_user_risk_manager,
        resolution_notes="Approved vendor link",
    )
    assert resolved_vendor.status.value == "APPROVED"
    assert vendor.id in recorded_locks[-1][1]
    await db_session.refresh(vendor)
    assert vendor.governance_version >= vendor_version_before


@pytest.mark.asyncio
async def test_r1a_4_admin_fix_orphans_orders_risk_kri_control_hierarchy(
    client_platform_admin: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    test_department: Department,
    test_user_platform_admin: User,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    """R1A #4: fix_orphan_mappings executes in Risk -> KRI -> Control order (not lexicographic)."""
    from app.api.v1.endpoints.admin import orphans as orphans_endpoint

    uncat = Department(name="R1A4 Uncat", code="R1A4-UNC", description="System")
    db_session.add(uncat)
    await db_session.flush()

    risk = Risk(
        risk_id_code="R-R1A4-1",
        name="R1A4 Risk",
        process="Ops",
        description="desc",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    target_risk = Risk(
        risk_id_code="R-R1A4-2",
        name="R1A4 Target Risk",
        process="Ops",
        description="desc",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    control = Control(
        name="R1A4 Control",
        description="desc",
        department_id=test_department.id,
        control_owner_id=test_user_employee.id,
        frequency="monthly",
        status="active",
    )
    db_session.add_all([risk, target_risk, control])
    await db_session.flush()
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="R1A4 KRI",
        description="desc",
        current_value=5.0,
        lower_limit=0.0,
        upper_limit=10.0,
        frequency="monthly",
        reporting_owner_id=test_user_employee.id,
    )
    db_session.add(kri)
    await db_session.flush()

    control_orphan = OrphanedItem(
        item_type="control", item_id=control.id, previous_owner_id=test_user_employee.id, status="pending"
    )
    kri_orphan = OrphanedItem(
        item_type="kri", item_id=kri.id, previous_owner_id=test_user_employee.id, status="pending"
    )
    risk_orphan = OrphanedItem(
        item_type="risk", item_id=risk.id, previous_owner_id=test_user_employee.id, status="pending"
    )
    db_session.add_all([control_orphan, kri_orphan, risk_orphan])
    await db_session.commit()

    execution_order: list[int] = []
    orig_resolve = orphans_endpoint.resolve_orphan_record

    async def spy_resolve(*, db, orphan_id, **kwargs):
        execution_order.append(orphan_id)
        return await orig_resolve(db=db, orphan_id=orphan_id, **kwargs)

    monkeypatch.setattr(orphans_endpoint, "resolve_orphan_record", spy_resolve)

    resp = await client_platform_admin.post(
        "/api/v1/admin/fix-orphans",
        json={
            "dry_run": False,
            "resolutions": [
                {
                    "orphan_id": control_orphan.id,
                    "new_owner_id": test_user_cro.id,
                    "department_id": test_department.id,
                    "target_risk_id": target_risk.id,
                },
                {
                    "orphan_id": kri_orphan.id,
                    "new_owner_id": test_user_cro.id,
                    "target_risk_id": target_risk.id,
                },
                {
                    "orphan_id": risk_orphan.id,
                    "new_owner_id": test_user_cro.id,
                    "department_id": test_department.id,
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    assert execution_order == [risk_orphan.id, kri_orphan.id, control_orphan.id]


@pytest.mark.asyncio
async def test_r1a_5_and_r1c_5_kri_vendor_bridge_locks_in_order_and_guards_vendors_read(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
    test_user_risk_manager: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1A #5 & R1C #5: upfront sorted vendor locks + vendors:read check on visible_current_links."""
    from app.models import VendorKRILink
    from app.services._vendor_links import kri_bridge

    risk = Risk(
        risk_id_code="R-R1A5-1",
        name="R1A5 Risk",
        process="Ops",
        description="desc",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    v1 = Vendor(
        name="R1A5 Vendor 1",
        process="Ops",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_risk_manager.id,
    )
    v2 = Vendor(
        name="R1A5 Vendor 2",
        process="Ops",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add_all([risk, v1, v2])
    await db_session.flush()
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="R1A5 KRI",
        description="desc",
        current_value=5.0,
        lower_limit=0.0,
        upper_limit=10.0,
        frequency="monthly",
        reporting_owner_id=test_user_cro.id,
    )
    db_session.add(kri)
    await db_session.commit()

    # 1. Passing unsorted vendor IDs [v2.id, v1.id] locks owners upfront and mutates in sorted vendor_id order.
    events: list[tuple[str, object]] = []
    orig_acquire = kri_bridge.acquire_vendor_owner_identity_locks
    orig_link = kri_bridge.link_vendor_target_no_commit

    async def spy_acquire(db, *, user_ids):
        events.append(("acquire_owners", tuple(sorted(set(user_ids)))))
        return await orig_acquire(db, user_ids=user_ids)

    async def spy_link(db, *, vendor_id, **kwargs):
        events.append(("link", vendor_id))
        return await orig_link(db, vendor_id=vendor_id, **kwargs)

    monkeypatch.setattr(kri_bridge, "acquire_vendor_owner_identity_locks", spy_acquire)
    monkeypatch.setattr(kri_bridge, "link_vendor_target_no_commit", spy_link)

    await kri_bridge.assign_vendors_to_kri(
        db_session,
        kri=kri,
        current_user=test_user_cro,
        linked_vendor_ids=[v2.id, v1.id],
    )
    await db_session.commit()

    expected_owners = tuple(sorted({v1.outsourcing_owner_user_id, v2.outsourcing_owner_user_id}))
    assert events[0] == ("acquire_owners", expected_owners)
    assert [vid for kind, vid in events if kind == "link"] == sorted([v1.id, v2.id])

    # 2. User without vendors:read calling assign_vendors_to_kri(..., linked_vendor_ids=[])
    # does NOT hit 403 / existence oracle and preserves invisible links.
    no_vendor_role = Role(
        name="r1c5_no_vendor_read",
        display_name="No Vendor Read",
        description="Has no vendors:read",
    )
    db_session.add(no_vendor_role)
    await db_session.flush()
    no_vendor_user = User(
        email="r1c5_novendor@example.com",
        name="No Vendor User",
        role_id=no_vendor_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(no_vendor_user)
    await db_session.commit()
    from app.core.user_query_options import user_selectinload_options

    no_vendor_user = (
        await db_session.execute(
            select(User)
            .where(User.id == no_vendor_user.id)
            .options(*user_selectinload_options(include_permissions=True))
        )
    ).scalar_one()

    result = await kri_bridge.assign_vendors_to_kri(
        db_session,
        kri=kri,
        current_user=no_vendor_user,
        linked_vendor_ids=[],
    )
    assert result == []
    remaining_ids = sorted(
        (await db_session.execute(select(VendorKRILink.vendor_id).where(VendorKRILink.kri_id == kri.id)))
        .scalars()
        .all()
    )
    assert remaining_ids == sorted([v1.id, v2.id])


@pytest.mark.asyncio
async def test_r1a_6_approve_exception_reloads_and_locks_stale_issue_and_exception(
    db_session: AsyncSession,
    async_engine,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    """R1A #6: approve_exception reloads Issue & IssueException under lock before status checks."""
    from app.core.exceptions import ConflictError

    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    dept_id = test_department.id
    emp_id = test_user_employee.id
    cro_id = test_user_cro.id

    # Case A: Issue was concurrently closed after caller loaded it into session.
    issue_a = Issue(
        title="R1A6 Stale Close Issue",
        severity=IssueSeverity.medium,
        status=IssueStatus.in_progress,
        department_id=dept_id,
        owner_user_id=emp_id,
    )
    db_session.add(issue_a)
    await db_session.flush()
    exc_a = IssueException(
        issue_id=issue_a.id,
        status=IssueExceptionStatus.requested,
        reason="Stale close test",
        requested_by_id=emp_id,
        requested_at=utc_now(),
    )
    db_session.add(exc_a)
    await db_session.commit()

    # Keep stale objects in db_session identity map while another session closes the issue.
    assert issue_a.status == IssueStatus.in_progress
    async with sessionmaker() as other_sess, other_sess.begin():
        row = await other_sess.get(Issue, issue_a.id)
        assert row is not None
        row.status = IssueStatus.closed

    with pytest.raises(ConflictError, match="closed"):
        await approve_exception(
            db_session,
            issue=issue_a,
            exception=exc_a,
            expires_at=utc_now() + timedelta(days=7),
            actor=test_user_cro,
        )
    await db_session.rollback()

    # Case B: Exception was concurrently revoked/approved after caller loaded it into session.
    issue_b = Issue(
        title="R1A6 Stale Exception Issue",
        severity=IssueSeverity.medium,
        status=IssueStatus.in_progress,
        department_id=dept_id,
        owner_user_id=emp_id,
    )
    db_session.add(issue_b)
    await db_session.flush()
    exc_b = IssueException(
        issue_id=issue_b.id,
        status=IssueExceptionStatus.requested,
        reason="Stale exception test",
        requested_by_id=emp_id,
        requested_at=utc_now(),
    )
    db_session.add(exc_b)
    await db_session.commit()

    assert exc_b.status == IssueExceptionStatus.requested
    async with sessionmaker() as other_sess, other_sess.begin():
        row = await other_sess.get(IssueException, exc_b.id)
        assert row is not None
        row.status = IssueExceptionStatus.revoked

    cro_reloaded = await db_session.get(User, cro_id)
    assert cro_reloaded is not None
    with pytest.raises(ConflictError, match="Only requested exceptions can be approved"):
        await approve_exception(
            db_session,
            issue=issue_b,
            exception=exc_b,
            expires_at=utc_now() + timedelta(days=7),
            actor=cro_reloaded,
        )


@pytest.mark.asyncio
async def test_r1a_7_asset_resolution_edit_and_archive_succeed_for_department_head_without_missing_greenlet(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    """R1A #7: ASSET_EDIT_KIND and ASSET_ARCHIVE_KIND eager-load Asset.owning_department for DEPARTMENT_HEAD."""
    from app.core.user_query_options import user_selectinload_options
    from app.models.approval_scenario import ApprovalScenario
    from app.models.role import RoleType
    from app.schemas.asset import AssetUpdate
    from app.services._governed_mutations import approve_asset_mutation
    from app.services._ict_register_lifecycle.asset_lifecycle import (
        archive_asset_detail,
        update_asset_detail,
    )

    dept_id = test_department.id
    emp_id = test_user_employee.id
    cro_id = test_user_cro.id

    for key, label in (
        ("protected_asset_edit", "Protected Asset"),
        ("protected_vendor_edit", "Protected Vendor"),
    ):
        scenario = (
            await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == key))
        ).scalar_one_or_none()
        if scenario is None:
            db_session.add(
                ApprovalScenario(
                    key=key,
                    display_name=label,
                    description=label,
                    requires_approval=True,
                    approver_roles=["cro", "risk_manager"],
                )
            )
        else:
            scenario.requires_approval = True
            scenario.approver_roles = ["cro", "risk_manager"]

    dept_head_role = (
        await db_session.execute(select(Role).where(Role.name == RoleType.DEPARTMENT_HEAD))
    ).scalar_one_or_none()
    if dept_head_role is None:
        dept_head_role = Role(
            name=RoleType.DEPARTMENT_HEAD,
            display_name="Department Head",
            description="Department head",
        )
        db_session.add(dept_head_role)
        await db_session.flush()
    for resource, action in (("assets", "read"), ("assets", "write"), ("assets", "delete")):
        perm = (
            await db_session.execute(
                select(Permission).where(Permission.resource == resource, Permission.action == action)
            )
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(resource=resource, action=action, description=f"{resource}:{action}")
            db_session.add(perm)
            await db_session.flush()
        exists_rp = (
            await db_session.execute(
                select(RolePermission).where(
                    RolePermission.role_id == dept_head_role.id,
                    RolePermission.permission_id == perm.id,
                )
            )
        ).scalar_one_or_none()
        if exists_rp is None:
            db_session.add(RolePermission(role_id=dept_head_role.id, permission_id=perm.id))

    dept_head = User(
        email="r1a7_dept_head@example.com",
        name="R1A7 Dept Head",
        role_id=dept_head_role.id,
        department_id=dept_id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(dept_head)
    await db_session.flush()

    protected_asset = Asset(
        name="R1A7 Protected Dept Head Asset",
        business_owner_user_id=emp_id,
        ict_owner_user_id=emp_id,
        owning_department_id=dept_id,
        preliminary_criticality="critical",
    )
    db_session.add(protected_asset)
    await db_session.commit()
    dept_head_id = dept_head.id
    protected_asset_id = protected_asset.id

    async def load_actor(uid: int) -> User:
        return (
            await db_session.execute(
                select(User).where(User.id == uid).options(*user_selectinload_options(include_permissions=True))
            )
        ).scalar_one()

    # 1. Governed ASSET_EDIT_KIND requested by DEPARTMENT_HEAD -> approve with cold Asset (no MissingGreenlet).
    queued_edit = await update_asset_detail(
        db=db_session,
        asset_id=protected_asset_id,
        payload=AssetUpdate(notes="Dept head governed edit", request_reason="R1A7 edit test"),
        current_user=await load_actor(dept_head_id),
    )
    assert hasattr(queued_edit, "body")
    edit_approval_id = json.loads(queued_edit.body)["approval_id"]
    db_session.expire_all()
    resolved_edit = await approve_asset_mutation(
        db_session,
        approval_id=edit_approval_id,
        current_user=await load_actor(cro_id),
        resolution_notes="Approved dept head edit",
    )
    assert resolved_edit.status.value == "APPROVED"

    # 2. Governed ASSET_ARCHIVE_KIND requested by DEPARTMENT_HEAD -> approve with cold Asset.
    queued_archive = await archive_asset_detail(
        db=db_session,
        asset_id=protected_asset_id,
        current_user=await load_actor(dept_head_id),
        request_reason="R1A7 archive test",
    )
    assert hasattr(queued_archive, "body")
    archive_approval_id = json.loads(queued_archive.body)["approval_id"]
    db_session.expire_all()
    resolved_archive = await approve_asset_mutation(
        db_session,
        approval_id=archive_approval_id,
        current_user=await load_actor(cro_id),
        resolution_notes="Approved dept head archive",
    )
    assert resolved_archive.status.value == "APPROVED"


@pytest.mark.asyncio
async def test_r1a_9_bootstrap_tx2_grant_recheck_cleanup_on_abort_and_eexist_idempotency(
    db_session: AsyncSession,
    async_engine,
    native_context,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1A #9: TX #2 verifies grant_active, cleans up written file on abort/revocation, handles EEXIST idempotently."""
    import base64
    import errno

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.core.exceptions import ConflictError
    from app.main import app
    from app.models import LocalAuthGrant
    from app.services._local_auth import bootstrap
    from app.services._local_auth.common import build_context

    trust = tmp_path / "r1a9_approvers.json"
    trust.write_text(
        json.dumps(
            {
                "version": 1,
                "approvers": [
                    {
                        "id": str(i),
                        "name": f"Operator {i}",
                        "public_key": base64.b64encode(
                            Ed25519PrivateKey.generate().public_key().public_bytes_raw()
                        ).decode(),
                    }
                    for i in (1, 2)
                ],
            }
        )
    )
    trust.chmod(0o600)
    native_context.local_recovery_approvers_file = str(trust)
    ctx = await build_context(db_session, settings=native_context, redis=app.state.redis, source="r1a9-boot")

    handoff_dir = tmp_path / "r1a9_handoff"
    handoff_dir.mkdir(mode=0o700)
    admin_file = handoff_dir / "admin.json"
    cro_file = handoff_dir / "cro.json"
    request = bootstrap.BootstrapRequest(
        "r1a9_admin@example.com",
        "r1a9_cro@example.com",
        str(admin_file),
        str(cro_file),
    )

    # 1. FileExistsError / EEXIST when identical handoff already exists on disk -> idempotent success.
    orig_publish = bootstrap.publish_handoff

    def eexist_identical(path: str, payload: dict) -> None:
        orig_publish(path, payload)
        raise FileExistsError(errno.EEXIST, "Already published by peer worker", path)

    monkeypatch.setattr(bootstrap, "publish_handoff", eexist_identical)
    res_eexist = await bootstrap.bootstrap_native(db_session, ctx, request)
    assert res_eexist["status"] == "admin-enrollment-pending"
    assert admin_file.exists() and cro_file.exists()

    # 2. Reissue CRO and simulate concurrent grant revocation between publish_handoff and TX #2 ->
    # TX #2 rejects inactive grant AND removes the newly written plaintext credential from disk.
    cro_reissue_1 = handoff_dir / "cro_reissue_1.json"
    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    def publish_then_revoke_grant(path: str, payload: dict) -> None:
        orig_publish(path, payload)
        # Synchronously mark grant revoked via sync sqlite/engine connection right after write.
        if path == str(cro_reissue_1):
            # Trigger revocation inside TX #2 hook below via nonlocal flag
            revoked_grant_ids.append(payload["grant_id"])

    revoked_grant_ids: list[str] = []
    orig_finalize = bootstrap._finalize_pending_delivery

    async def revoke_before_finalize(db, inner_ctx, *, slot, user_id, delivery_id):
        if revoked_grant_ids:
            gid = revoked_grant_ids.pop()
            async with sessionmaker() as other_sess, other_sess.begin():
                grant = await other_sess.get(LocalAuthGrant, gid)
                assert grant is not None
                grant.revoked_at = utc_now()
        return await orig_finalize(db, inner_ctx, slot=slot, user_id=user_id, delivery_id=delivery_id)

    monkeypatch.setattr(bootstrap, "publish_handoff", publish_then_revoke_grant)
    monkeypatch.setattr(bootstrap, "_finalize_pending_delivery", revoke_before_finalize)
    res_revoked = await bootstrap.reissue_bootstrap(
        db_session,
        ctx,
        slot="cro",
        output=str(cro_reissue_1),
        reason="Test TX2 grant revocation cleanup",
    )
    assert res_revoked["status"] == "handoff-failed"
    assert res_revoked["failed_handoffs"] == ["cro"]
    assert not cro_reissue_1.exists(), "Plaintext handoff file must be removed when TX #2 sees revoked grant"

    # 3. Reissue CRO and simulate concurrent abort between publish_handoff and TX #2 ->
    # ConflictError raised AND written file removed from disk.
    cro_reissue_2 = handoff_dir / "cro_reissue_2.json"
    aborted_delivery_ids: list[str] = []

    def publish_then_flag_abort(path: str, payload: dict) -> None:
        orig_publish(path, payload)
        if path == str(cro_reissue_2):
            aborted_delivery_ids.append("abort")

    async def abort_before_finalize(db, inner_ctx, *, slot, user_id, delivery_id):
        if aborted_delivery_ids:
            aborted_delivery_ids.pop()
            async with sessionmaker() as other_sess, other_sess.begin():
                delivery = await other_sess.get(LocalAuthDelivery, delivery_id)
                assert delivery is not None
                delivery.status = "aborted"
                delivery.ciphertext = None
        return await orig_finalize(db, inner_ctx, slot=slot, user_id=user_id, delivery_id=delivery_id)

    monkeypatch.setattr(bootstrap, "publish_handoff", publish_then_flag_abort)
    monkeypatch.setattr(bootstrap, "_finalize_pending_delivery", abort_before_finalize)
    with pytest.raises(ConflictError, match="Bootstrap delivery state changed concurrently"):
        await bootstrap.reissue_bootstrap(
            db_session,
            ctx,
            slot="cro",
            output=str(cro_reissue_2),
            reason="Test TX2 abort cleanup",
        )
    assert not cro_reissue_2.exists(), "Plaintext handoff file must be removed when TX #2 sees concurrent abort"

    # 4. FileExistsError when an UNRELATED file occupies the destination must fail and NOT delete the unrelated file.
    cro_reissue_3 = handoff_dir / "cro_reissue_3.json"
    monkeypatch.setattr(bootstrap, "_finalize_pending_delivery", orig_finalize)

    def eexist_unrelated(path: str, payload: dict) -> None:
        p = Path(path)
        p.write_text('{"unrelated": true}\n')
        p.chmod(0o600)
        raise FileExistsError(errno.EEXIST, "Unrelated file exists", path)

    monkeypatch.setattr(bootstrap, "publish_handoff", eexist_unrelated)
    res_unrelated = await bootstrap.reissue_bootstrap(
        db_session,
        ctx,
        slot="cro",
        output=str(cro_reissue_3),
        reason="Test EEXIST with unrelated file",
    )
    assert res_unrelated["status"] == "handoff-failed"
    assert res_unrelated["failed_handoffs"] == ["cro"]
    assert cro_reissue_3.exists() and json.loads(cro_reissue_3.read_text()) == {"unrelated": True}


@pytest.mark.asyncio
async def test_r1a_10_outbox_lease_fencing_and_post_smtp_tx2_transient_error_safety(
    async_engine,
    native_context,
    client_factory,
    db_session: AsyncSession,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1A #10: Lease fencing blocks stale workers and TX #2 DB errors never dead-letter sent mail."""
    from app.services._local_auth import delivery as local_auth_delivery
    from app.services.outbox import dispatcher as outbox_dispatcher
    from app.services.outbox.store import OutboxService
    from tests.backend.pytest.test_local_identity import create_invitation, latest_mail

    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    # 1. Lease fencing: timed-out worker-a cannot overwrite event reclaimed & succeeded by worker-b.
    fenced_event = OutboxEvent(
        event_type="approval.request_created",
        aggregate_type="approval_request",
        aggregate_id=4242,
        idempotency_key="r1a10:lease-fence",
        payload={"approval_id": 4242},
        status="processing",
        locked_at=utc_now(),
        locked_by="worker-b",
        available_at=utc_now(),
    )
    db_session.add(fenced_event)
    await db_session.commit()
    fenced_id = fenced_event.id

    async with sessionmaker() as sess, sess.begin():
        assert (
            await OutboxService.mark_retry(sess, fenced_id, error_message="stale retry", lock_owner="worker-a") is False
        )
        assert (
            await OutboxService.mark_dead_letter(sess, fenced_id, error_message="stale dlq", lock_owner="worker-a")
            is False
        )
        assert await OutboxService.mark_succeeded(sess, fenced_id, lock_owner="worker-b") is True
        # Once succeeded, stale worker-a still cannot revert it.
        assert (
            await OutboxService.mark_retry(
                sess, fenced_id, error_message="post-success stale retry", lock_owner="worker-a"
            )
            is False
        )
        assert (
            await OutboxService.mark_dead_letter(
                sess, fenced_id, error_message="post-success stale dlq", lock_owner="worker-a"
            )
            is False
        )

    async with sessionmaker() as verify_sess:
        persisted = await verify_sess.get(OutboxEvent, fenced_id)
        assert persisted is not None
        assert persisted.status == "succeeded"

    # 2. Post-SMTP TX #2 transient DB error retries and succeeds with only 1 SMTP send.
    user_id_1 = await create_invitation(
        client_factory,
        native_context,
        db_session,
        test_user,
        test_user_employee.role_id,
        email="r1a10-one@example.com",
    )
    row_1, _ = await latest_mail(db_session, native_context, user_id=user_id_1, kind="invitation")
    delivery_id_1 = row_1.id

    smtp_calls: list[str] = []

    def spy_send_smtp(settings, *, delivery_id: str, payload: dict) -> None:
        smtp_calls.append(delivery_id)

    orig_mark_succeeded = OutboxService.mark_succeeded
    transient_state = {"failed_once": False}

    async def fail_mark_once(db: AsyncSession, event_id: str, **kwargs):
        if not transient_state["failed_once"]:
            transient_state["failed_once"] = True
            raise RuntimeError("transient post-smtp db connection drop")
        return await orig_mark_succeeded(db, event_id, **kwargs)

    monkeypatch.setattr(local_auth_delivery, "get_settings", lambda: native_context)
    monkeypatch.setattr(local_auth_delivery, "send_smtp", spy_send_smtp)
    monkeypatch.setattr(OutboxService, "mark_succeeded", fail_mark_once)
    monkeypatch.setattr(outbox_dispatcher, "_POST_SMTP_FINALIZE_RETRY_BASE_SECONDS", 0.0)

    processed_1 = await dispatch_pending_outbox_events(sessionmaker, batch_size=10, lock_owner="r1a10-transient")
    assert processed_1 == 1
    assert smtp_calls == [delivery_id_1]
    async with sessionmaker() as verify_sess:
        delivered_1 = await verify_sess.get(LocalAuthDelivery, delivery_id_1)
        assert delivered_1 is not None and delivered_1.status == "sent" and delivered_1.ciphertext is None
        event_1 = await verify_sess.scalar(
            select(OutboxEvent).where(OutboxEvent.idempotency_key == f"local-auth-mail:{delivery_id_1}")
        )
        assert event_1 is not None and event_1.status == "succeeded"

    # 3. Persistent TX #2 DB error after SMTP succeeds NEVER dead-letters the already-sent mail.
    user_id_2 = await create_invitation(
        client_factory,
        native_context,
        db_session,
        test_user,
        test_user_employee.role_id,
        email="r1a10-two@example.com",
    )
    row_2, _ = await latest_mail(db_session, native_context, user_id=user_id_2, kind="invitation")
    delivery_id_2 = row_2.id

    async def fail_mark_always(db: AsyncSession, event_id: str, **kwargs):
        raise RuntimeError("persistent post-smtp db outage")

    smtp_calls.clear()
    monkeypatch.setattr(OutboxService, "mark_succeeded", fail_mark_always)

    processed_2 = await dispatch_pending_outbox_events(sessionmaker, batch_size=10, lock_owner="r1a10-persistent")
    assert processed_2 == 0
    assert smtp_calls == [delivery_id_2]
    async with sessionmaker() as verify_sess:
        event_2 = await verify_sess.scalar(
            select(OutboxEvent).where(OutboxEvent.idempotency_key == f"local-auth-mail:{delivery_id_2}")
        )
        assert event_2 is not None
        assert event_2.status == "processing"
        assert event_2.status != "dead_letter"

    # 4. Lease lost to worker-b during SMTP before TX #2: worker-a skips TX #2 without overwriting worker-b.
    monkeypatch.setattr(OutboxService, "mark_succeeded", orig_mark_succeeded)
    user_id_3 = await create_invitation(
        client_factory,
        native_context,
        db_session,
        test_user,
        test_user_employee.role_id,
        email="r1a10-three@example.com",
    )
    row_3, _ = await latest_mail(db_session, native_context, user_id=user_id_3, kind="invitation")
    delivery_id_3 = row_3.id

    async def steal_lease_during_to_thread(fn, *args, **kwargs):
        result = fn(*args, **kwargs)
        async with sessionmaker() as thief_sess, thief_sess.begin():
            ev = await thief_sess.scalar(
                select(OutboxEvent).where(OutboxEvent.idempotency_key == f"local-auth-mail:{delivery_id_3}")
            )
            assert ev is not None
            ev.locked_by = "worker-b"
        return result

    monkeypatch.setattr(outbox_dispatcher.asyncio, "to_thread", steal_lease_during_to_thread)
    processed_3 = await dispatch_pending_outbox_events(sessionmaker, batch_size=10, lock_owner="worker-a")
    assert processed_3 == 0
    async with sessionmaker() as verify_sess:
        event_3 = await verify_sess.scalar(
            select(OutboxEvent).where(OutboxEvent.idempotency_key == f"local-auth-mail:{delivery_id_3}")
        )
        assert event_3 is not None
        assert event_3.status == "processing"
        assert event_3.locked_by == "worker-b"


@pytest.mark.asyncio
async def test_r1a_11_batch_send_questionnaires_deduplicates_risk_ids(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
) -> None:
    """Bonus #11: batch_send_questionnaires deduplicates payload.risk_ids."""
    risk = Risk(
        risk_id_code="R-R1A11-DUP",
        name="R1A11 Duplicate ID Risk",
        process="Ops",
        description="desc",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    db_session.add(risk)
    await db_session.commit()

    resp = await client_cro.post(
        "/api/v1/riskhub/questionnaires/batch-send",
        json={"select_all": False, "risk_ids": [risk.id, risk.id, risk.id]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created_count"] == 1
    assert body["skipped_open_exists"] == []
    assert body["errors"] == []


@pytest.mark.asyncio
async def test_r2a_1_process_risk_link_approval_prelocks_risk_and_auth_rows_before_parameters(
    client_factory,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
    test_user_risk_manager: User,
) -> None:
    """R2A #1: Process-Risk approval pre-locks Risk(->KRI->ControlRiskLink->Control) before parameters."""
    from app.models import ApprovalScenario, ControlRiskLink
    from app.services._governed_mutations import resolution_extensions, resolution_lock_plan

    scenario = (
        await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == "protected_process_edit"))
    ).scalar_one_or_none()
    if scenario is None:
        db_session.add(
            ApprovalScenario(
                key="protected_process_edit",
                display_name="Protected Process mutation",
                description="Protected Process edit",
                requires_approval=True,
                approver_roles=["cro", "risk_manager"],
            )
        )
    else:
        scenario.requires_approval = True
        scenario.approver_roles = ["cro", "risk_manager"]

    proc = Process(
        f_code="F-R2A1-01",
        l0_area="Core",
        l1_process="R2A1 Protected Risk Link Process",
        process_owner_user_id=test_user_employee.id,
        owning_department_id=test_department.id,
        impact_financial=5,
        impact_regulatory=5,
        impact_reputational=5,
        rto_hours=4,
        cif_override="yes",
    )
    risk = Risk(
        risk_id_code="R-R2A1-01",
        name="R2A1 Linked Risk",
        process="Core",
        description="desc",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        gross_probability=3,
        gross_impact=3,
        net_probability=2,
        net_impact=2,
    )
    control = Control(
        name="R2A1 Linked Control",
        description="desc",
        department_id=test_department.id,
        control_owner_id=test_user_employee.id,
        frequency="monthly",
        status="active",
    )
    db_session.add_all([proc, risk, control])
    await db_session.flush()
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="R2A1 KRI",
        description="desc",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        frequency="monthly",
        reporting_owner_id=test_user_employee.id,
    )
    db_session.add_all([kri, ControlRiskLink(control_id=control.id, risk_id=risk.id, effectiveness="effective")])
    await db_session.commit()

    async with client_factory(user=test_user_cro) as requester:
        submitted = await requester.post(
            f"/api/v1/risks/{risk.id}/process-links",
            json={"process_id": proc.id, "request_reason": "R2A1 pre-lock verification"},
        )
    assert submitted.status_code == 202, submitted.text
    approval_id = submitted.json()["approval_id"]

    order: list[tuple[str, object]] = []
    orig_risk_lock = resolution_lock_plan.lock_governed_risks_for_resolution
    orig_param_lock = resolution_lock_plan.load_ict_workbook_parameter_set_for_update

    async def spy_risk_lock(db, *, risk_ids):
        order.append(("risk_lock", tuple(risk_ids)))
        return await orig_risk_lock(db, risk_ids=risk_ids)

    async def spy_param_lock(db):
        order.append(("param_lock", None))
        return await orig_param_lock(db)

    monkeypatch.setattr(resolution_lock_plan, "lock_governed_risks_for_resolution", spy_risk_lock)
    monkeypatch.setattr(resolution_lock_plan, "load_ict_workbook_parameter_set_for_update", spy_param_lock)

    resolved = await resolution_extensions.approve_extended_process_mutation(
        db_session,
        approval_id=approval_id,
        current_user=test_user_risk_manager,
        resolution_notes="Approved R2A1 link",
    )
    assert resolved.status.value == "APPROVED"
    assert ("risk_lock", (risk.id,)) in order
    assert order.index(("risk_lock", (risk.id,))) < order.index(("param_lock", None))


@pytest.mark.asyncio
async def test_r2a_3_and_r2b_1_orphan_risk_for_no_key_update_batch_prelock_and_questionnaire_sync(
    client_platform_admin: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    """R2A #3 & R2B #1: PG FOR NO KEY UPDATE on Risk, batch OrphanedItem pre-lock, and full open questionnaire sync."""
    from sqlalchemy.dialects import postgresql

    compiled_pg = str(
        select(Risk).where(Risk.id == 1).with_for_update(key_share=True).compile(dialect=postgresql.dialect())
    )
    assert compiled_pg.endswith("FOR NO KEY UPDATE")

    new_owner = User(
        name="R2B1 New Risk Owner",
        email="r2b1-new-owner@example.com",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    former_owner = User(
        name="R2B1 Former Owner",
        email="r2b1-former-owner@example.com",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        is_active=False,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add_all([new_owner, former_owner])
    await db_session.flush()

    risk = Risk(
        risk_id_code="R-R2B1-ORPHAN",
        name="R2B1 Orphaned Risk",
        process="Ops",
        description="desc",
        category="Operational",
        department_id=test_department.id,
        owner_id=None,  # Previously cleared owner_id; open questionnaire still assigned to another user
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    db_session.add(risk)
    await db_session.flush()

    orphan_risk = OrphanedItem(
        item_type="risk",
        item_id=risk.id,
        previous_owner_id=former_owner.id,
        status="pending",
    )
    # Open questionnaire assigned to test_user_employee (not former_owner) must STILL sync to new_owner!
    open_q = RiskQuestionnaire(
        risk_id=risk.id,
        assigned_to_user_id=test_user_employee.id,
        sent_by_user_id=test_user_cro.id,
        status=RiskQuestionnaireStatus.sent,
        template_key="risk_owner_reassessment",
        template_version="v2",
        sent_at=utc_now() - timedelta(days=1),
        due_at=utc_now() + timedelta(days=5),
    )
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="R2A3 Batch KRI",
        description="desc",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        frequency="monthly",
        reporting_owner_id=former_owner.id,
    )
    db_session.add_all([orphan_risk, open_q, kri])
    await db_session.flush()
    orphan_kri = OrphanedItem(
        item_type="kri",
        item_id=kri.id,
        previous_owner_id=former_owner.id,
        status="pending",
    )
    db_session.add(orphan_kri)
    await db_session.commit()

    executed_sql: list[str] = []
    sync_engine = db_session.bind.sync_engine

    def _capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        executed_sql.append(statement.lower())

    event.listen(sync_engine, "before_cursor_execute", _capture_sql)
    try:
        resp = await client_platform_admin.post(
            "/api/v1/admin/fix-orphans",
            json={
                "dry_run": False,
                "resolutions": [
                    {
                        "orphan_id": orphan_kri.id,
                        "new_owner_id": new_owner.id,
                        "department_id": test_department.id,
                        "target_risk_id": risk.id,
                    },
                    {
                        "orphan_id": orphan_risk.id,
                        "new_owner_id": new_owner.id,
                        "department_id": test_department.id,
                    },
                ],
            },
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", _capture_sql)

    assert resp.status_code == 200, resp.text
    # Batch pre-locked OrphanedItem rows in ascending ID order before applying updates
    assert any("from orphaned_items" in sql and "order by orphaned_items.id" in sql for sql in executed_sql)

    await db_session.refresh(risk)
    await db_session.refresh(open_q)
    assert risk.owner_id == new_owner.id
    assert open_q.assigned_to_user_id == new_owner.id

