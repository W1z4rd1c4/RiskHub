"""Regression & SQL query-budget tests for Wave 5A hot-query, ICT graph, quarterly comparison, and N+1 fixes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.models import (
    ActivityLog,
    Asset,
    AssetAssetLink,
    AssetVendorLink,
    Control,
    ControlExecution,
    Department,
    InstallationIdentity,
    Issue,
    IssueLink,
    KeyRiskIndicator,
    KRIFrequency,
    Permission,
    Process,
    ProcessAssetLink,
    ProcessVendorLink,
    Risk,
    RiskAssetLink,
    RiskQuestionnaire,
    Role,
    RolePermission,
    User,
    Vendor,
    VendorContract,
    VendorControlLink,
    VendorKRILink,
    VendorRiskLink,
    VendorSubOutsourcing,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.control import ControlStatus
from app.models.control_execution import ExecutionResult
from app.models.issue import IssueSeverity, IssueSourceType, IssueStatus
from app.models.risk import RiskStatus
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.models.user import AccessScope
from app.services._identity_restore.checkpoint import capture_checkpoint
from app.services._monitoring_status.controls import (
    build_control_monitoring_facts,
    load_control_execution_summaries,
)
from app.services._quarterly_comparison.period_metrics import (
    get_quarter_period_metrics,
    get_quarterly_comparison_period_metrics,
)
from app.services.outbox.handlers.issues import _load_readable_issue_recipients


@contextmanager
def capture_sql(engine: AsyncEngine) -> Iterator[list[str]]:
    statements: list[str] = []

    def _before_cursor_execute(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)


def _selects_from(statements: list[str], table_name: str) -> list[str]:
    needle = f"from {table_name}"
    return [stmt for stmt in statements if needle in stmt.lower()]


def _make_risk(
    *,
    code: str,
    department_id: int,
    owner_id: int | None = None,
    created_at: datetime | None = None,
) -> Risk:
    risk = Risk(
        risk_id_code=code,
        name=f"Risk {code}",
        process="Core Process",
        description="Wave 5A test risk",
        category="Operational",
        department_id=department_id,
        owner_id=owner_id,
        risk_type="operational",
        status=RiskStatus.active.value,
        gross_probability=4,
        gross_impact=4,
        gross_score=16,
        net_probability=4,
        net_impact=4,
        net_score=16,
        is_priority=False,
    )
    if created_at is not None:
        risk.created_at = created_at
    return risk


def _make_control(
    *,
    name: str,
    department_id: int,
    owner_id: int | None = None,
    status: str = ControlStatus.active.value,
    created_at: datetime | None = None,
) -> Control:
    control = Control(
        name=name,
        description="Wave 5A test control",
        control_form="manual",
        control_owner_id=owner_id,
        frequency="monthly",
        risk_level=3,
        department_id=department_id,
        status=status,
    )
    if created_at is not None:
        control.created_at = created_at
    return control


# ---------------------------------------------------------------------------
# 1. Area 6 C7 — Bounded Window Summary for Control.executions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_control_execution_summary_loader_single_window_query_and_endpoints_avoid_full_history(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    client_cro: AsyncClient,
    test_department: Department,
    test_user_cro: User,
) -> None:
    ctrl_with_history = _make_control(
        name="Control With History",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    ctrl_empty = _make_control(
        name="Control Without History",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    db_session.add_all([ctrl_with_history, ctrl_empty])
    await db_session.flush()

    base_ts = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    # Seed 15 historical rows, including two tied on the exact latest timestamp to verify id DESC tie-break.
    for idx in range(13):
        db_session.add(
            ControlExecution(
                control_id=ctrl_with_history.id,
                executed_by_id=test_user_cro.id,
                executed_at=base_ts + timedelta(days=idx),
                result=ExecutionResult.passed.value,
            )
        )
    tied_latest_ts = base_ts + timedelta(days=20)
    db_session.add(
        ControlExecution(
            control_id=ctrl_with_history.id,
            executed_by_id=test_user_cro.id,
            executed_at=tied_latest_ts,
            result=ExecutionResult.passed.value,
        )
    )
    await db_session.flush()
    db_session.add(
        ControlExecution(
            control_id=ctrl_with_history.id,
            executed_by_id=test_user_cro.id,
            executed_at=tied_latest_ts,
            result=ExecutionResult.failed.value,
        )
    )
    await db_session.commit()

    # 1) Summary loader executes exactly 1 SQL query with window functions and resolves exact tie-break.
    with capture_sql(async_engine) as loader_sql:
        summaries = await load_control_execution_summaries(db_session, [ctrl_with_history.id, ctrl_empty.id])

    assert len(loader_sql) == 1
    assert "row_number()" in loader_sql[0].lower()
    assert summaries[ctrl_with_history.id].execution_log_count == 15
    assert summaries[ctrl_with_history.id].latest_execution_result == ExecutionResult.failed.value
    assert summaries[ctrl_with_history.id].latest_executed_at is not None
    assert summaries[ctrl_empty.id].execution_log_count == 0
    assert summaries[ctrl_empty.id].latest_execution_result is None
    assert summaries[ctrl_empty.id].latest_executed_at is None

    # 2) Backward compatibility: direct call without precomputed facts still works cleanly.
    plain_control = _make_control(name="Unloaded Control", department_id=test_department.id)
    plain_facts = build_control_monitoring_facts(plain_control)
    assert plain_facts.execution_log_count == 0
    assert plain_facts.latest_execution_result is None

    # 3) Hot endpoints (/controls, /controls/{id}, /departments/{id}/controls) never issue unbounded history loads.
    for url in (
        "/api/v1/controls",
        f"/api/v1/controls/{ctrl_with_history.id}",
        f"/api/v1/departments/{test_department.id}/controls",
    ):
        with capture_sql(async_engine) as endpoint_sql:
            resp = await client_cro.get(url)
        assert resp.status_code == 200, url
        exec_queries = _selects_from(endpoint_sql, "control_executions")
        assert exec_queries, f"Expected summary query for {url}"
        assert all("row_number()" in q.lower() for q in exec_queries), (
            f"Unbounded Control.executions query detected on {url}: {exec_queries}"
        )

    detail_payload = (await client_cro.get(f"/api/v1/controls/{ctrl_with_history.id}")).json()
    assert detail_payload["execution_log_count"] == 15
    assert detail_payload["latest_execution_result"] == ExecutionResult.failed.value


# ---------------------------------------------------------------------------
# 2. Area 7 C2 — Eliminate 4x Redundant ICT Graph Reloads on /assets & /vendors
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assets_and_vendors_listings_deduplicate_ict_graph_and_roi_contract_queries(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    client_cro: AsyncClient,
    test_department: Department,
    test_user_cro: User,
) -> None:
    process = Process(
        f_code="F-W5A-01",
        l0_area="Operations",
        l1_process="Claims Processing",
        process_owner_user_id=test_user_cro.id,
        owning_department_id=test_department.id,
    )
    asset_primary = Asset(
        name="Core Claims Platform",
        business_owner_user_id=test_user_cro.id,
        ict_owner_user_id=test_user_cro.id,
        owning_department_id=test_department.id,
    )
    asset_supporting = Asset(
        name="Claims Database Cluster",
        business_owner_user_id=test_user_cro.id,
        ict_owner_user_id=test_user_cro.id,
        owning_department_id=test_department.id,
    )
    vendor_live_roi = Vendor(
        name="Live RoI Cloud Vendor",
        process="Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    vendor_archived_roi = Vendor(
        name="Archived RoI Only Vendor",
        process="Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    risk = _make_risk(code="R-W5A-ICT-1", department_id=test_department.id, owner_id=test_user_cro.id)
    db_session.add_all([process, asset_primary, asset_supporting, vendor_live_roi, vendor_archived_roi, risk])
    await db_session.flush()

    db_session.add_all(
        [
            ProcessAssetLink(process_id=process.id, asset_id=asset_primary.id, is_primary=True),
            AssetAssetLink(dependent_asset_id=asset_primary.id, supporting_asset_id=asset_supporting.id),
            AssetVendorLink(asset_id=asset_primary.id, vendor_id=vendor_live_roi.id, ict_service_code="S01"),
            ProcessVendorLink(process_id=process.id, vendor_id=vendor_live_roi.id),
            RiskAssetLink(risk_id=risk.id, asset_id=asset_primary.id),
        ]
    )
    live_contract = VendorContract(
        vendor_id=vendor_live_roi.id,
        contract_reference="CNT-LIVE-001",
        roi_scope="Ano",
        is_archived=False,
    )
    archived_contract = VendorContract(
        vendor_id=vendor_archived_roi.id,
        contract_reference="CNT-ARCH-001",
        roi_scope="Ano",
        is_archived=True,
    )
    db_session.add_all([live_contract, archived_contract])
    await db_session.flush()
    db_session.add(
        VendorSubOutsourcing(
            vendor_id=vendor_live_roi.id,
            contract_id=live_contract.id,
            sub_provider_name="Sub Cloud Host",
        )
    )
    await db_session.commit()

    # GET /api/v1/assets: each ICT graph table queried at most once (eliminating 4x reload) and bounded total SQL.
    with capture_sql(async_engine) as asset_sql:
        asset_resp = await client_cro.get("/api/v1/assets")
    assert asset_resp.status_code == 200
    asset_items = asset_resp.json()["items"]
    assert len(asset_items) == 2
    assert len(_selects_from(asset_sql, "process_asset_links")) <= 1
    assert len(_selects_from(asset_sql, "asset_vendor_links")) <= 1
    assert len(_selects_from(asset_sql, "asset_asset_links")) <= 1
    assert len(_selects_from(asset_sql, "processes")) <= 1
    assert len(_selects_from(asset_sql, "vendors")) <= 1
    assert len(_selects_from(asset_sql, "risk_asset_links")) <= 1
    # Auth (2) + Asset & owner selectinloads (8) + single ICT graph / link / reason / orphan pass (9) = 19.
    assert len(asset_sql) <= 20, f"Too many SQL queries on GET /assets ({len(asset_sql)}): {asset_sql}"

    # GET /api/v1/vendors: vendor_contracts queried at most ONCE (no separate roi_vendor_ids re-query).
    with capture_sql(async_engine) as vendor_sql:
        vendor_resp = await client_cro.get("/api/v1/vendors?has_roi_contract=true")
    assert vendor_resp.status_code == 200
    vendor_items = vendor_resp.json()["items"]
    assert [item["id"] for item in vendor_items] == [vendor_live_roi.id]
    assert len(_selects_from(vendor_sql, "vendor_contracts")) <= 1
    assert len(_selects_from(vendor_sql, "asset_vendor_links")) <= 1
    assert len(_selects_from(vendor_sql, "process_vendor_links")) <= 1

    # Filter lookups must only load the requested kind.
    with capture_sql(async_engine) as asset_lookup_sql:
        lookup_resp = await client_cro.get("/api/v1/assets/lookups/risks")
    assert lookup_resp.status_code == 200
    assert len(_selects_from(asset_lookup_sql, "asset_vendor_links")) == 0
    assert len(_selects_from(asset_lookup_sql, "process_asset_links")) == 0
    assert len(_selects_from(asset_lookup_sql, "asset_asset_links")) == 0

    with capture_sql(async_engine) as vendor_lookup_sql:
        v_lookup_resp = await client_cro.get("/api/v1/vendors/lookups/departments")
    assert v_lookup_resp.status_code == 200
    assert len(_selects_from(vendor_lookup_sql, "asset_vendor_links")) == 0
    assert len(_selects_from(vendor_lookup_sql, "vendor_risk_links")) == 0
    assert len(_selects_from(vendor_lookup_sql, "vendor_control_links")) == 0


# ---------------------------------------------------------------------------
# 3. Area 6 H8 — Eliminate Remaining Verified N+1s (ICT Links & Vendor Entities)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ict_link_listings_and_vendor_linked_entities_are_constant_query_count(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    client_cro: AsyncClient,
    test_department: Department,
    test_user_cro: User,
) -> None:
    n_links = 8
    process = Process(
        f_code="F-W5A-N1",
        l0_area="IT",
        l1_process="Batch Verification Process",
        process_owner_user_id=test_user_cro.id,
        owning_department_id=test_department.id,
    )
    root_asset = Asset(
        name="Root Dependent Asset",
        business_owner_user_id=test_user_cro.id,
        ict_owner_user_id=test_user_cro.id,
        owning_department_id=test_department.id,
    )
    vendor = Vendor(
        name="Many Links Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    root_risk = _make_risk(code="R-W5A-N1-ROOT", department_id=test_department.id, owner_id=test_user_cro.id)
    db_session.add_all([process, root_asset, vendor, root_risk])
    await db_session.flush()

    assets = [
        Asset(
            name=f"Linked Asset {idx}",
            business_owner_user_id=test_user_cro.id,
            ict_owner_user_id=test_user_cro.id,
            owning_department_id=test_department.id,
        )
        for idx in range(n_links)
    ]
    risks = [
        _make_risk(code=f"R-W5A-VL-{idx}", department_id=test_department.id, owner_id=test_user_cro.id)
        for idx in range(n_links)
    ]
    controls = [
        _make_control(name=f"Vendor Control {idx}", department_id=test_department.id, owner_id=test_user_cro.id)
        for idx in range(n_links)
    ]
    db_session.add_all([*assets, *risks, *controls])
    await db_session.flush()

    kris = [
        KeyRiskIndicator(
            risk_id=risks[idx].id,
            metric_name=f"Vendor KRI {idx}",
            description="Wave 5A test KRI",
            current_value=2.0,
            lower_limit=0.0,
            upper_limit=5.0,
            frequency=KRIFrequency.monthly.value,
            reporting_owner_id=test_user_cro.id,
        )
        for idx in range(n_links)
    ]
    db_session.add_all(kris)
    await db_session.flush()

    for idx in range(n_links):
        db_session.add_all(
            [
                ProcessAssetLink(process_id=process.id, asset_id=assets[idx].id, is_primary=False),
                AssetAssetLink(dependent_asset_id=root_asset.id, supporting_asset_id=assets[idx].id),
                AssetVendorLink(asset_id=assets[idx].id, vendor_id=vendor.id, ict_service_code="S01"),
                RiskAssetLink(risk_id=root_risk.id, asset_id=assets[idx].id),
                VendorRiskLink(vendor_id=vendor.id, risk_id=risks[idx].id),
                VendorControlLink(vendor_id=vendor.id, control_id=controls[idx].id),
                VendorKRILink(vendor_id=vendor.id, kri_id=kris[idx].id),
            ]
        )
    await db_session.commit()

    # ICT link listings: previously 1+5N..1+8N (41..74+ queries for 8 links); now O(1) <= 12 queries!
    ict_endpoints = (
        f"/api/v1/processes/{process.id}/asset-links",
        f"/api/v1/assets/{root_asset.id}/asset-links",
        f"/api/v1/vendors/{vendor.id}/asset-links",
        f"/api/v1/risks/{root_risk.id}/asset-links",
    )
    for url in ict_endpoints:
        with capture_sql(async_engine) as sql:
            resp = await client_cro.get(url)
        assert resp.status_code == 200, url
        assert len(resp.json()) == n_links, url
        assert len(sql) <= 12, f"N+1 detected on {url}: {len(sql)} queries"

    # Vendor linked entities: previously 1+2N..4N (17..33 queries for 8 links); now O(1) <= 12 queries!
    for url in (
        f"/api/v1/vendors/{vendor.id}/linked-risks",
        f"/api/v1/vendors/{vendor.id}/linked-controls",
        f"/api/v1/vendors/{vendor.id}/linked-kris",
    ):
        with capture_sql(async_engine) as sql:
            resp = await client_cro.get(url)
        assert resp.status_code == 200, url
        assert len(resp.json()) == n_links, url
        assert len(sql) <= 12, f"N+1 detected on {url}: {len(sql)} queries"
        if url.endswith("/linked-controls"):
            exec_queries = _selects_from(sql, "control_executions")
            assert all("row_number()" in q.lower() for q in exec_queries)


# ---------------------------------------------------------------------------
# 4. Area 6 H8 — Risk Questionnaires List & Inbox Avoid Per-Row can_read_risk_id
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_risk_questionnaires_list_and_inbox_avoid_per_item_readability_n1(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    client_employee: AsyncClient,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    n_items = 8
    risks = [
        _make_risk(code=f"R-W5A-RQ-{idx}", department_id=test_department.id, owner_id=test_user_employee.id)
        for idx in range(n_items)
    ]
    db_session.add_all(risks)
    await db_session.flush()
    primary_risk = risks[0]

    now = utc_now()
    # 1 open questionnaire per risk (8 total open in inbox) + 7 submitted on primary_risk (8 total on primary_risk).
    for idx, risk_row in enumerate(risks):
        db_session.add(
            RiskQuestionnaire(
                risk_id=risk_row.id,
                assigned_to_user_id=test_user_employee.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.sent,
                template_key="default",
                template_version="1.0",
                sent_at=now - timedelta(days=idx + 1),
                due_at=now + timedelta(days=14),
            )
        )
    for idx in range(1, n_items):
        db_session.add(
            RiskQuestionnaire(
                risk_id=primary_risk.id,
                assigned_to_user_id=test_user_employee.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.submitted,
                template_key="default",
                template_version="1.0",
                sent_at=now - timedelta(days=idx + 10),
                due_at=now + timedelta(days=14),
            )
        )
    await db_session.commit()

    with capture_sql(async_engine) as list_sql:
        list_resp = await client_employee.get(f"/api/v1/risks/{primary_risk.id}/questionnaires")
    assert list_resp.status_code == 200
    list_body = list_resp.json()
    items = list_body["items"] if isinstance(list_body, dict) else list_body
    assert len(items) == n_items
    assert all(item["capabilities"]["can_respond_to_clarifications"] is True for item in items)
    # Previously 1+3N (25+ queries for 8 items); now bounded independent of n_items.
    assert len(list_sql) <= 14, f"N+1 detected on risk questionnaires list: {len(list_sql)} queries"

    with capture_sql(async_engine) as inbox_sql:
        inbox_resp = await client_employee.get("/api/v1/questionnaires/inbox")
    assert inbox_resp.status_code == 200
    inbox_body = inbox_resp.json()
    inbox_items = inbox_body["items"] if isinstance(inbox_body, dict) else inbox_body
    assert len(inbox_items) == n_items
    assert all(item["capabilities"]["can_respond_to_clarifications"] is True for item in inbox_items)
    assert len(inbox_sql) <= 14, f"N+1 detected on risk questionnaires inbox: {len(inbox_sql)} queries"


# ---------------------------------------------------------------------------
# 5. Area 6 H8 — Outbox Issue Handler Batches Recipient Visibility
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_outbox_issue_recipients_batched_loading_and_exact_visibility(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    test_department: Department,
    test_role_cro: Role,
    test_role_employee: Role,
    test_user_cro: User,
) -> None:
    other_dept = Department(name="Wave5A Other Dept", code="W5AOD")
    db_session.add(other_dept)
    await db_session.flush()

    global_approvers = [
        User(
            name=f"Global Approver {idx}",
            email=f"w5a.approver{idx}@test.com",
            role_id=test_role_cro.id,
            department_id=test_department.id,
            is_active=True,
            access_scope=AccessScope.GLOBAL,
        )
        for idx in range(6)
    ]
    inactive_approver = User(
        name="Inactive Approver",
        email="w5a.inactive@test.com",
        role_id=test_role_cro.id,
        department_id=test_department.id,
        is_active=False,
        access_scope=AccessScope.GLOBAL,
    )
    linked_risk_owner = User(
        name="Cross-Dept Linked Risk Owner",
        email="w5a.linkedowner@test.com",
        role_id=test_role_employee.id,
        department_id=other_dept.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    unrelated_other_dept_user = User(
        name="Unrelated Other Dept User",
        email="w5a.unrelated@test.com",
        role_id=test_role_employee.id,
        department_id=other_dept.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    db_session.add_all([*global_approvers, inactive_approver, linked_risk_owner, unrelated_other_dept_user])
    await db_session.flush()

    # Ensure employee role has issues:read so visibility is governed by scope/links, not missing permission.
    issues_read = (
        await db_session.execute(
            select(Permission).where(Permission.resource == "issues", Permission.action == "read")
        )
    ).scalar_one_or_none()
    if issues_read is None:
        issues_read = Permission(resource="issues", action="read", description="issues:read")
        db_session.add(issues_read)
        await db_session.flush()
    existing_rp = (
        await db_session.execute(
            select(RolePermission).where(
                RolePermission.role_id == test_role_employee.id,
                RolePermission.permission_id == issues_read.id,
            )
        )
    ).scalar_one_or_none()
    if existing_rp is None:
        db_session.add(RolePermission(role_id=test_role_employee.id, permission_id=issues_read.id))

    linked_risk = _make_risk(
        code="R-W5A-ISSUE-LINK",
        department_id=test_department.id,
        owner_id=linked_risk_owner.id,
    )
    db_session.add(linked_risk)
    await db_session.flush()

    issue = Issue(
        title="Wave 5A Outbox Issue",
        severity=IssueSeverity.high,
        status=IssueStatus.open,
        source_type=IssueSourceType.manual,
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
    )
    db_session.add(issue)
    await db_session.flush()
    db_session.add(IssueLink(issue_id=issue.id, risk_id=linked_risk.id, is_source_link=False))
    await db_session.commit()

    candidate_ids = [
        *[u.id for u in global_approvers],
        inactive_approver.id,
        linked_risk_owner.id,
        unrelated_other_dept_user.id,
    ]
    with capture_sql(async_engine) as sql:
        readable = await _load_readable_issue_recipients(db_session, issue=issue, candidate_user_ids=candidate_ids)

    readable_ids = {u.id for u in readable}
    expected_ids = {u.id for u in global_approvers} | {linked_risk_owner.id}
    assert readable_ids == expected_ids
    # O(1) batched load (User + selectinloads + 1 union query), NOT O(N) per recipient.
    assert len(sql) <= 7, f"N+1 detected in _load_readable_issue_recipients: {len(sql)} queries"


# ---------------------------------------------------------------------------
# 6. Area 7 M3 — Quarterly Comparison Consolidated 4-SQL Metrics & Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_quarterly_comparison_period_metrics_runs_in_4_sql_and_matches_single_period(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    q1_mid = datetime(2026, 2, 15, 12, 0, tzinfo=UTC)
    q2_mid = datetime(2026, 5, 15, 12, 0, tzinfo=UTC)

    risk_q1 = _make_risk(
        code="R-W5A-Q1",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        created_at=q1_mid,
    )
    risk_q2 = _make_risk(
        code="R-W5A-Q2",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        created_at=q2_mid,
    )
    ctrl_audited_q1_only = _make_control(
        name="Audited Q1 Only",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        created_at=q1_mid,
    )
    ctrl_unaudited_both = _make_control(
        name="Unaudited Both Quarters",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        created_at=q1_mid,
    )
    ctrl_q2_failed = _make_control(
        name="Failed in Q2",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        created_at=q2_mid,
    )
    db_session.add_all([risk_q1, risk_q2, ctrl_audited_q1_only, ctrl_unaudited_both, ctrl_q2_failed])
    await db_session.flush()

    db_session.add_all(
        [
            ControlExecution(
                control_id=ctrl_audited_q1_only.id,
                executed_by_id=test_user_cro.id,
                executed_at=q1_mid,
                result=ExecutionResult.passed.value,
            ),
            ControlExecution(
                control_id=ctrl_q2_failed.id,
                executed_by_id=test_user_cro.id,
                executed_at=q2_mid,
                result=ExecutionResult.failed.value,
            ),
            ActivityLog(
                entity_type=ActivityEntityType.RISK,
                entity_id=risk_q1.id,
                entity_name=risk_q1.name,
                action=ActivityAction.CREATE,
                actor_id=test_user_cro.id,
                actor_name=test_user_cro.name,
                department_id=test_department.id,
                description="Created risk in Q1",
                created_at=q1_mid,
            ),
            ActivityLog(
                entity_type=ActivityEntityType.RISK,
                entity_id=risk_q2.id,
                entity_name=risk_q2.name,
                action=ActivityAction.UPDATE,
                actor_id=test_user_cro.id,
                actor_name=test_user_cro.name,
                department_id=test_department.id,
                description="Updated risk in Q2",
                created_at=q2_mid,
            ),
        ]
    )
    await db_session.commit()

    q1_start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    q1_end = datetime(2026, 4, 1, 0, 0, tzinfo=UTC)
    q2_start = datetime(2026, 4, 1, 0, 0, tzinfo=UTC)
    q2_end = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)

    # Paired loader executes exactly 4 SQL queries (down from 12).
    with capture_sql(async_engine) as paired_sql:
        current_metrics, compare_metrics = await get_quarterly_comparison_period_metrics(
            db_session,
            current_start=q2_start,
            current_end=q2_end,
            compare_start=q1_start,
            compare_end=q1_end,
            dept_ids=[test_department.id],
        )
    assert len(paired_sql) == 4, f"Expected 4 SQL queries, got {len(paired_sql)}: {paired_sql}"

    # Verify exact parity with calling single-quarter loader for each period.
    expected_current = await get_quarter_period_metrics(
        db_session,
        q2_start,
        q2_end,
        [test_department.id],
    )
    expected_compare = await get_quarter_period_metrics(
        db_session,
        q1_start,
        q1_end,
        [test_department.id],
    )
    assert current_metrics == expected_current
    assert compare_metrics == expected_compare
    assert current_metrics["unaudited_controls"] == 2
    assert compare_metrics["unaudited_controls"] == 1
    assert current_metrics["failed_audits"] == 1
    assert compare_metrics["audit_activity"] == 1
    assert current_metrics["activity_volume"] == 1
    assert compare_metrics["activity_volume"] == 1

    # Empty department scope short-circuits in 0 SQL queries.
    with capture_sql(async_engine) as empty_sql:
        zero_curr, zero_comp = await get_quarterly_comparison_period_metrics(
            db_session,
            current_start=q2_start,
            current_end=q2_end,
            compare_start=q1_start,
            compare_end=q1_end,
            dept_ids=[],
        )
    assert len(empty_sql) == 0
    assert all(val == 0 for val in zero_curr.values())
    assert all(val == 0 for val in zero_comp.values())


# ---------------------------------------------------------------------------
# 7. Area 6 M4 & M5 — Deterministic Users Ordering & Lightweight Checkpoint Load
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_users_list_orders_by_id_and_checkpoint_loads_scalar_activity_log_columns_only(
    async_engine: AsyncEngine,
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user: User,
) -> None:
    # M4: GET /api/v1/users must include deterministic ORDER BY users.id.
    with capture_sql(async_engine) as users_sql:
        resp = await auth_client.get("/api/v1/users?skip=0&limit=10")
    assert resp.status_code == 200
    user_selects = [
        stmt for stmt in users_sql if "from users" in stmt.lower() and "limit" in stmt.lower()
    ]
    assert user_selects, f"Expected paginated users SELECT, got: {users_sql}"
    assert any("order by users.id" in stmt.lower() for stmt in user_selects), user_selects

    # M5: capture_checkpoint must load only the 6 scalar columns from activity_logs (no description/changes).
    db_session.add(
        InstallationIdentity(
            id=1,
            installation_id="11111111-1111-4111-8111-111111111111",
            auth_mode="microsoft_sso",
            tenant_id="22222222-2222-4222-8222-222222222222",
            establishment_source="wave5a-test",
        )
    )
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.USER,
            entity_id=test_user.id,
            entity_name=test_user.name,
            action=ActivityAction.UPDATE,
            actor_id=test_user.id,
            actor_name=test_user.name,
            description="Very large narrative payload that checkpoint must not select",
            changes={"secret_blob": "x" * 1024},
        )
    )
    await db_session.commit()

    settings = Settings(
        secret_key="wave5a-checkpoint-secret-key-minimum-32-bytes",
        mock_auth_enabled=False,
        auth_mode="microsoft_sso",
        directory_provider="graph",
        entra_tenant_id="22222222-2222-4222-8222-222222222222",
        entra_client_id="33333333-3333-4333-8333-333333333333",
        entra_client_secret="wave5a-test-client-secret",
    )
    with capture_sql(async_engine) as checkpoint_sql:
        checkpoint = await capture_checkpoint(
            db_session,
            settings,
            source="wave5a-test",
            evidence_key=b"k" * 32,
        )

    assert len(checkpoint.audit_references) >= 1
    activity_queries = _selects_from(checkpoint_sql, "activity_logs")
    assert len(activity_queries) == 1
    query_lower = activity_queries[0].lower()
    expected_columns = (
        "activity_logs.id",
        "activity_logs.created_at",
        "activity_logs.entity_type",
        "activity_logs.entity_id",
        "activity_logs.action",
        "activity_logs.actor_id",
    )
    for expected_col in expected_columns:
        assert expected_col in query_lower
    assert "activity_logs.description" not in query_lower
    assert "activity_logs.changes" not in query_lower


# ---------------------------------------------------------------------------
# 8. Wave 5 R1A #5 — Sticky _precomputed_control_monitoring_facts Invalidation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_control_precomputed_monitoring_facts_cleared_on_expire_refresh_and_execution_create(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    """SQLAlchemy expire/refresh listeners and create_execution_record clear transient monitoring facts."""
    from app.schemas.execution import ControlExecutionCreate, ExecutionResultEnum
    from app.services._control_execution.workflow import create_execution_record
    from app.services._monitoring_status.controls import (
        _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR,
        preload_control_execution_summaries,
    )

    control = _make_control(
        name="Sticky Facts Invalidation Control",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    db_session.add(control)
    await db_session.commit()

    # 1. Preload attaches transient facts; db.expire(control) clears them automatically.
    await preload_control_execution_summaries(db_session, [control])
    assert hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)
    db_session.expire(control)
    assert not hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)

    # 2. Reload, preload again; await db.refresh(control) clears them automatically.
    await db_session.refresh(control)
    await preload_control_execution_summaries(db_session, [control])
    assert hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)
    await db_session.refresh(control)
    assert not hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)

    # 3. Preload again (0 executions), then record a new execution in the same session:
    # create_execution_record clears the stale precomputed summary on the identity-mapped Control.
    await preload_control_execution_summaries(db_session, [control])
    assert build_control_monitoring_facts(control).execution_log_count == 0
    assert hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)

    await create_execution_record(
        db_session,
        current_user=test_user_cro,
        control_id=control.id,
        payload=ControlExecutionCreate(result=ExecutionResultEnum.passed, notes="Fresh execution"),
    )
    assert not hasattr(control, _PRECOMPUTED_CONTROL_MONITORING_FACTS_ATTR)

    # Subsequent preload sees the newly recorded execution rather than stale cached facts.
    await preload_control_execution_summaries(db_session, [control])
    fresh_facts = build_control_monitoring_facts(control)
    assert fresh_facts.execution_log_count == 1
    assert fresh_facts.latest_execution_result == ExecutionResult.passed.value

