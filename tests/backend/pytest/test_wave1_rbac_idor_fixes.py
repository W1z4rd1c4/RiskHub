"""Regression tests for Wave 1 Track 2 RBAC, IDOR, SoD, and audit fixes."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.endpoints.vendors import crud as vendor_crud
from app.models import (
    ActivityLog,
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
    Asset,
    AssetVendorLink,
    Control,
    ControlExecution,
    ControlRiskLink,
    Department,
    Issue,
    KeyRiskIndicator,
    Permission,
    Process,
    ProcessAssetLink,
    Risk,
    RiskAssetLink,
    RiskProcessLink,
    Role,
    RolePermission,
    Threat,
    ThreatRiskLink,
    User,
    Vendor,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.approval_scenario import ApprovalScenario
from app.models.control import ControlStatus
from app.models.issue import IssueSeverity, IssueSourceType, IssueStatus
from app.models.key_risk_indicator import KRIFrequency
from app.models.kri_history import KRIValueHistory
from app.models.risk import RiskStatus
from app.models.role import RoleType
from app.models.user import AccessScope


async def _reload_user(db: AsyncSession, user_id: int) -> User:
    return (
        await db.execute(
            select(User)
            .options(
                selectinload(User.role).selectinload(Role.permissions).selectinload(RolePermission.permission),
                selectinload(User.department),
                selectinload(User.manager),
            )
            .where(User.id == user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _create_role(
    db: AsyncSession,
    *,
    name: str,
    permissions: list[tuple[str, str]],
    is_system: bool = False,
) -> Role:
    role = Role(name=name, display_name=name.replace("_", " ").title(), is_system=is_system, is_active=True)
    db.add(role)
    await db.flush()
    for resource, action in permissions:
        perm = (
            await db.execute(
                select(Permission).where(Permission.resource == resource, Permission.action == action)
            )
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(resource=resource, action=action, description=f"{resource}:{action}")
            db.add(perm)
            await db.flush()
        db.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db.flush()
    return role


def _make_risk(
    *,
    code: str,
    name: str,
    department_id: int,
    owner_id: int | None,
    is_archived: bool = False,
) -> Risk:
    return Risk(
        risk_id_code=code,
        name=name,
        process="Operations",
        category="Operational",
        description=f"Description for {name}",
        department_id=department_id,
        owner_id=owner_id,
        risk_type="operational",
        gross_probability=3,
        gross_impact=3,
        gross_score=9,
        net_probability=2,
        net_impact=2,
        net_score=4,
        status=RiskStatus.active.value,
        is_archived=is_archived,
    )


def _make_control(
    *,
    name: str,
    department_id: int,
    owner_id: int | None,
    is_archived: bool = False,
) -> Control:
    return Control(
        name=name,
        description=f"Description for {name}",
        department_id=department_id,
        control_owner_id=owner_id,
        control_form="manual",
        frequency="monthly",
        risk_level=3,
        status=ControlStatus.active.value,
        is_archived=is_archived,
    )


def _make_process(
    *,
    f_code: str,
    name: str,
    department_id: int | None,
    owner_id: int | None,
    is_archived: bool = False,
) -> Process:
    return Process(
        f_code=f_code,
        l0_area="Operations",
        l1_process=name,
        owning_department_id=department_id,
        process_owner_user_id=owner_id,
        is_archived=is_archived,
    )


def _make_asset(
    *,
    name: str,
    department_id: int,
    owner_id: int,
    ict_owner_id: int | None = None,
    is_archived: bool = False,
    confidentiality_rating: int | None = None,
    integrity_rating: int | None = None,
    availability_rating: int | None = None,
    preliminary_criticality: str | None = None,
) -> Asset:
    return Asset(
        name=name,
        owning_department_id=department_id,
        business_owner_user_id=owner_id,
        ict_owner_user_id=ict_owner_id or owner_id,
        is_archived=is_archived,
        confidentiality_rating=confidentiality_rating,
        integrity_rating=integrity_rating,
        availability_rating=availability_rating,
        preliminary_criticality=preliminary_criticality,
    )


@pytest.mark.asyncio
async def test_c_a2_01_dq_filters_out_of_department_processes_and_assets(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    other_dept = Department(name="DQ Hidden Dept", code="DQHID", is_active=True)
    db_session.add(other_dept)
    await db_session.flush()

    visible_proc = _make_process(
        f_code="F-DQ-VIS",
        name="Visible Dept Process",
        department_id=test_department.id,
        owner_id=None,
    )
    hidden_proc = _make_process(
        f_code="F-DQ-HID",
        name="Secret Other Dept Process",
        department_id=other_dept.id,
        owner_id=None,
    )
    visible_asset = _make_asset(
        name="Visible Dept Asset",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    hidden_asset = _make_asset(
        name="Secret Other Dept Asset",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    db_session.add_all([visible_proc, hidden_proc, visible_asset, hidden_asset])
    await db_session.commit()

    async with client_factory(user=test_user_employee) as client:
        dq_resp = await client.get("/api/v1/ict-register/dq")
        dq01_resp = await client.get("/api/v1/ict-register/dq/DQ-01/violations")
        dq07_resp = await client.get("/api/v1/ict-register/dq/DQ-07/violations")

    assert dq_resp.status_code == 200, dq_resp.text
    assert "Secret Other Dept Process" not in dq_resp.text
    assert "Secret Other Dept Asset" not in dq_resp.text
    checks = {item["check_id"]: item for item in dq_resp.json()["checks"]}
    assert checks["DQ-01"]["count"] == 2
    assert [row["entity_id"] for row in checks["DQ-01"]["violating_rows"]] == [visible_proc.id]
    assert checks["DQ-07"]["count"] == 2
    assert [row["entity_id"] for row in checks["DQ-07"]["violating_rows"]] == [visible_asset.id]

    assert dq01_resp.status_code == 200, dq01_resp.text
    assert [row["entity_id"] for row in dq01_resp.json()["items"]] == [visible_proc.id]
    assert dq07_resp.status_code == 200, dq07_resp.text
    assert [row["entity_id"] for row in dq07_resp.json()["items"]] == [visible_asset.id]


@pytest.mark.asyncio
async def test_c_a2_02_risk_process_links_enforce_process_readability_and_no_archive_oracle(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = Department(name="Hidden Process Dept", code="HPROC", is_active=True)
    role = await _create_role(
        db_session,
        name="w1_risk_proc_scoped",
        permissions=[("risks", "read"), ("risks", "write"), ("processes", "read")],
    )
    db_session.add(other_dept)
    await db_session.flush()
    scoped_user = User(
        name="Scoped Risk Proc User",
        email="scoped-risk-proc@example.test",
        role_id=role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(scoped_user)
    await db_session.flush()

    risk = _make_risk(code="R-W1-PROC", name="Scoped Risk", department_id=test_department.id, owner_id=scoped_user.id)
    visible_proc = _make_process(
        f_code="F-W1-VIS",
        name="In-Dept Process",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    hidden_proc = _make_process(
        f_code="F-W1-HID",
        name="Out-of-Dept Process",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    hidden_archived_proc = _make_process(
        f_code="F-W1-ARCH",
        name="Out-of-Dept Archived Process",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    db_session.add_all([risk, visible_proc, hidden_proc, hidden_archived_proc])
    await db_session.flush()
    db_session.add_all(
        [
            RiskProcessLink(risk_id=risk.id, process_id=visible_proc.id),
            RiskProcessLink(risk_id=risk.id, process_id=hidden_proc.id),
        ]
    )
    await db_session.commit()
    scoped_user = await _reload_user(db_session, scoped_user.id)

    async with client_factory(user=scoped_user) as client:
        risk_links = await client.get(f"/api/v1/risks/{risk.id}/process-links")
        hidden_proc_links = await client.get(f"/api/v1/processes/{hidden_proc.id}/risk-links")
        oracle_probe = await client.post(
            f"/api/v1/risks/{risk.id}/process-links",
            json={"process_id": hidden_archived_proc.id},
        )

    assert risk_links.status_code == 200, risk_links.text
    assert [row["process_id"] for row in risk_links.json()] == [visible_proc.id]
    assert "Out-of-Dept Process" not in risk_links.text
    assert hidden_proc_links.status_code == 404
    assert oracle_probe.status_code == 404


@pytest.mark.asyncio
async def test_c_a2_03_process_derived_filters_unreadable_linked_assets(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    other_dept = Department(name="Hidden Asset Dept", code="HASST", is_active=True)
    db_session.add(other_dept)
    await db_session.flush()

    process = _make_process(
        f_code="F-W1-PROJ",
        name="Visible Process With Mixed Assets",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    visible_asset = _make_asset(
        name="Visible Linked Asset",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    hidden_asset = _make_asset(
        name="Confidential Other Dept Asset",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    visible_vendor = Vendor(
        name="Visible Dept Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add_all([process, visible_asset, hidden_asset, visible_vendor])
    await db_session.flush()
    db_session.add_all(
        [
            ProcessAssetLink(process_id=process.id, asset_id=visible_asset.id),
            ProcessAssetLink(process_id=process.id, asset_id=hidden_asset.id),
            AssetVendorLink(asset_id=hidden_asset.id, vendor_id=visible_vendor.id, ict_service_code="S01"),
        ]
    )
    await db_session.commit()

    async with client_factory(user=test_user_employee) as client:
        resp = await client.get(f"/api/v1/processes/{process.id}")

    assert resp.status_code == 200, resp.text
    derived = resp.json()["derived"]
    assert derived["linked_asset_count"] == 1
    assert derived["transitive_vendor_links"] == []
    assert derived["inputs"]["transitive_vendor_pair_count"] == 0
    assert "Confidential Other Dept Asset" not in resp.text


@pytest.mark.asyncio
async def test_c_a2_04_governed_asset_edit_and_archive_resolve_for_department_head_requester(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_department_head: User,
):
    cro_dept = Department(name="CRO Executive Dept", code="CROD", is_active=True)
    db_session.add(cro_dept)
    await db_session.flush()

    test_user_cro.department_id = cro_dept.id
    # Ensure Department Head has assets:delete so both governed edit and governed archive can be submitted.
    delete_perm = (
        await db_session.execute(
            select(Permission).where(Permission.resource == "assets", Permission.action == "delete")
        )
    ).scalar_one_or_none()
    if delete_perm is None:
        delete_perm = Permission(resource="assets", action="delete", description="Archive assets")
        db_session.add(delete_perm)
        await db_session.flush()
    db_session.add(RolePermission(role_id=test_user_department_head.role_id, permission_id=delete_perm.id))

    scenario = (
        await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == "protected_asset_edit"))
    ).scalar_one_or_none()
    if scenario is None:
        db_session.add(
            ApprovalScenario(
                key="protected_asset_edit",
                display_name="Protected Asset Edit",
                description="Protected asset mutation requires CRO/RM approval",
                requires_approval=True,
                approver_roles=["cro", "risk_manager"],
            )
        )
    else:
        scenario.requires_approval = True
        scenario.approver_roles = ["cro", "risk_manager"]

    protected_asset = _make_asset(
        name="Critical Department Asset",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        confidentiality_rating=5,
        integrity_rating=5,
        availability_rating=5,
        preliminary_criticality="critical",
    )
    db_session.add(protected_asset)
    await db_session.commit()

    dept_head = await _reload_user(db_session, test_user_department_head.id)
    cro = await _reload_user(db_session, test_user_cro.id)

    async with client_factory(user=dept_head) as client:
        edit_req = await client.patch(
            f"/api/v1/assets/{protected_asset.id}",
            json={"name": "Critical Department Asset Renamed", "request_reason": "Dept head rename"},
        )
    assert edit_req.status_code == 202, edit_req.text
    edit_approval_id = edit_req.json()["approval_id"]

    async with client_factory(user=cro) as client:
        edit_approve = await client.post(
            f"/api/v1/approvals/{edit_approval_id}/approve",
            json={"resolution_notes": "Approved edit"},
        )
    assert edit_approve.status_code == 200, edit_approve.text
    assert edit_approve.json()["status"] == "approved"

    async with client_factory(user=dept_head) as client:
        archive_req = await client.request(
            "DELETE",
            f"/api/v1/assets/{protected_asset.id}",
            json={"request_reason": "Dept head archive"},
        )
    assert archive_req.status_code == 202, archive_req.text
    archive_approval_id = archive_req.json()["approval_id"]

    async with client_factory(user=cro) as client:
        archive_approve = await client.post(
            f"/api/v1/approvals/{archive_approval_id}/approve",
            json={"resolution_notes": "Approved archive"},
        )
    assert archive_approve.status_code == 200, archive_approve.text
    assert archive_approve.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_c_a2_05_contextual_issue_enforces_dept_scope_and_rejects_archived_sources(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = Department(name="Foreign Issue Dept", code="FISS", is_active=True)
    role = await _create_role(
        db_session,
        name="w1_issue_contextual_user",
        permissions=[("issues", "read"), ("issues", "write"), ("risks", "read"), ("controls", "read")],
    )
    db_session.add(other_dept)
    await db_session.flush()
    dept_user = User(
        name="Dept A Issue User",
        email="depta-issue@example.test",
        role_id=role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(dept_user)
    await db_session.flush()

    foreign_risk = _make_risk(
        code="R-W1-FOREIGN",
        name="Foreign Risk",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    archived_risk = _make_risk(
        code="R-W1-ARCH",
        name="Archived Risk",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    active_risk = _make_risk(
        code="R-W1-ACT",
        name="Active Risk",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    archived_control = _make_control(
        name="Archived Control",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    db_session.add_all([foreign_risk, archived_risk, active_risk, archived_control])
    await db_session.flush()

    foreign_kri = KeyRiskIndicator(
        risk_id=foreign_risk.id,
        metric_name="Foreign KRI",
        description="Reporting owner in Dept A",
        current_value=90.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        reporting_owner_id=dept_user.id,
    )
    archived_kri = KeyRiskIndicator(
        risk_id=active_risk.id,
        metric_name="Archived KRI",
        description="Archived",
        current_value=90.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=True,
    )
    archived_exec = ControlExecution(
        control_id=archived_control.id,
        executed_by_id=test_user_cro.id,
        result="failed",
    )
    db_session.add_all([foreign_kri, archived_kri, archived_exec])
    await db_session.commit()
    dept_user = await _reload_user(db_session, dept_user.id)

    async with client_factory(user=dept_user) as client:
        cross_dept_resp = await client.post(
            "/api/v1/issues/contextual",
            json={
                "entity_type": "kri",
                "entity_id": foreign_kri.id,
                "title": "Cross-dept contextual issue",
                "severity": "high",
            },
        )
    assert cross_dept_resp.status_code == 403, cross_dept_resp.text

    async with client_factory(user=test_user_cro) as client:
        for entity_type, entity_id in (
            ("risk", archived_risk.id),
            ("control", archived_control.id),
            ("execution", archived_exec.id),
            ("kri", archived_kri.id),
        ):
            resp = await client.post(
                "/api/v1/issues/contextual",
                json={
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "title": f"Archived {entity_type} issue",
                    "severity": "medium",
                },
            )
            assert resp.status_code == 409, f"{entity_type}: {resp.status_code} {resp.text}"


@pytest.mark.asyncio
async def test_c_a2_06_platform_admin_excluded_from_business_ownership_and_bypass(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_platform_admin: User,
    seed_risk_types,
):
    # Legacy DB records directly owned by Platform Admin.
    admin_asset = _make_asset(
        name="Legacy Admin Asset",
        department_id=test_department.id,
        owner_id=test_user_platform_admin.id,
    )
    admin_vendor = Vendor(
        name="Legacy Admin Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_platform_admin.id,
    )
    admin_risk = _make_risk(
        code="R-ADMIN-OWNED",
        name="Legacy Admin Risk",
        department_id=test_department.id,
        owner_id=test_user_platform_admin.id,
    )
    admin_control = _make_control(
        name="Legacy Admin Control",
        department_id=test_department.id,
        owner_id=test_user_platform_admin.id,
    )
    db_session.add_all([admin_asset, admin_vendor, admin_risk, admin_control])
    await db_session.flush()
    admin_kri = KeyRiskIndicator(
        risk_id=admin_risk.id,
        metric_name="Legacy Admin KRI",
        description="Owned by platform admin",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        reporting_owner_id=test_user_platform_admin.id,
    )
    db_session.add(admin_kri)
    await db_session.commit()

    # 1. Lookups exclude Platform Admin; owner assignment rejects Platform Admin across all registers.
    async with client_factory(user=test_user_cro) as client:
        vendor_lookup = await client.get(
            "/api/v1/users/lookup/vendor-owners",
            params={"q": test_user_platform_admin.email},
        )
        asset_lookup = await client.get(
            "/api/v1/users/lookup/asset-owners",
            params={"q": test_user_platform_admin.email},
        )
        asset_create = await client.post(
            "/api/v1/assets",
            json={
                "name": "Reject Admin Asset",
                "business_owner_user_id": test_user_platform_admin.id,
                "ict_owner_user_id": test_user_cro.id,
                "owning_department_id": test_department.id,
            },
        )
        vendor_create = await client.post(
            "/api/v1/vendors",
            json={
                "name": "Reject Admin Vendor",
                "process": "IT",
                "department_id": test_department.id,
                "outsourcing_owner_user_id": test_user_platform_admin.id,
            },
        )
        risk_create = await client.post(
            "/api/v1/risks",
            json={
                "risk_id_code": "R-REJ-ADMIN",
                "name": "Reject Admin Risk",
                "process": "Operations",
                "description": "Should reject platform admin owner",
                "category": "Operational",
                "department_id": test_department.id,
                "owner_id": test_user_platform_admin.id,
                "risk_type": "operational",
                "gross_probability": 2,
                "gross_impact": 2,
                "net_probability": 2,
                "net_impact": 2,
                "status": "active",
            },
        )
        control_create = await client.post(
            "/api/v1/controls",
            json={
                "name": "Reject Admin Control",
                "description": "Should reject platform admin owner",
                "department_id": test_department.id,
                "control_owner_id": test_user_platform_admin.id,
                "control_form": "manual",
                "frequency": "monthly",
                "risk_level": 2,
                "status": "active",
            },
        )
        kri_create = await client.post(
            "/api/v1/kris",
            json={
                "risk_id": admin_risk.id,
                "metric_name": "Reject Admin KRI",
                "description": "Should reject platform admin reporting owner",
                "current_value": 5.0,
                "lower_limit": 0.0,
                "upper_limit": 20.0,
                "unit": "%",
                "reporting_owner_id": test_user_platform_admin.id,
            },
        )

    assert vendor_lookup.status_code == 200 and vendor_lookup.json() == []
    assert asset_lookup.status_code == 200 and asset_lookup.json() == []
    assert asset_create.status_code == 400, asset_create.text
    assert vendor_create.status_code == 400, vendor_create.text
    assert risk_create.status_code == 400, risk_create.text
    assert control_create.status_code == 400, control_create.text
    assert kri_create.status_code == 400, kri_create.text

    # 2. Platform Admin cannot read or mutate legacy-owned business records via owner bypass.
    async with client_factory(user=test_user_platform_admin) as client:
        assert (await client.get("/api/v1/assets")).json()["items"] == []
        assert (await client.get(f"/api/v1/assets/{admin_asset.id}")).status_code == 404
        assert (await client.patch(f"/api/v1/assets/{admin_asset.id}", json={"name": "Nope"})).status_code == 404
        assert (await client.get("/api/v1/vendors")).status_code == 403
        assert (await client.get(f"/api/v1/vendors/{admin_vendor.id}")).status_code == 404
        assert (await client.patch(f"/api/v1/vendors/{admin_vendor.id}", json={"name": "Nope"})).status_code == 404
        assert (await client.patch(f"/api/v1/risks/{admin_risk.id}", json={"name": "Nope"})).status_code == 403
        assert (await client.patch(f"/api/v1/controls/{admin_control.id}", json={"name": "Nope"})).status_code == 403
        assert (await client.post(f"/api/v1/kris/{admin_kri.id}/values", json={"value": 12.0})).status_code == 403


@pytest.mark.asyncio
async def test_c_a2_07_vendor_kri_filter_and_lookup_work_with_risks_read(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    from app.models import VendorKRILink

    risk = _make_risk(
        code="R-W1-VKRI",
        name="Vendor KRI Risk",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    vendor = Vendor(
        name="KRI Linked Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add_all([risk, vendor])
    await db_session.flush()
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Vendor Availability KRI",
        description="Linked to vendor",
        current_value=99.0,
        lower_limit=95.0,
        upper_limit=100.0,
        unit="%",
    )
    db_session.add(kri)
    await db_session.flush()
    db_session.add(VendorKRILink(vendor_id=vendor.id, kri_id=kri.id))
    await db_session.commit()

    async with client_factory(user=test_user_employee) as client:
        lookup = await client.get("/api/v1/vendors/lookups/kris")
        filtered = await client.get("/api/v1/vendors", params={"linked_kri_ids": [kri.id]})

    assert lookup.status_code == 200, lookup.text
    assert [row["id"] for row in lookup.json()] == [kri.id]
    assert filtered.status_code == 200, filtered.text
    assert [row["id"] for row in filtered.json()["items"]] == [vendor.id]


@pytest.mark.asyncio
async def test_c_a2_08_my_approvals_surfaces_pending_privileged_to_eligible_resolvers(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    rm_role = await _create_role(
        db_session,
        name=RoleType.RISK_MANAGER.value,
        permissions=[("approvals", "write"), ("risks", "read")],
    )
    risk_manager = User(
        name="Risk Manager Resolver",
        email="rm-resolver@example.test",
        role_id=rm_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add(risk_manager)
    await db_session.flush()

    risk_both = _make_risk(
        code="R-W1-PRIV-1",
        name="Escalated Both",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    risk_cro_only = _make_risk(
        code="R-W1-PRIV-2",
        name="Escalated CRO Only",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    db_session.add_all([risk_both, risk_cro_only])
    await db_session.flush()

    escalated_both = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk_both.id,
        resource_name=risk_both.name,
        requested_by_id=test_user_employee.id,
        primary_approver_id=test_user_employee.id,
        reason="Escalated to CRO or RM",
        status=ApprovalStatus.PENDING_PRIVILEGED,
        requires_privileged_approval=True,
        scenario_key="risk_edit_priority",
        scenario_approver_roles=["risk_owner", "risk_manager", "cro"],
    )
    escalated_cro = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk_cro_only.id,
        resource_name=risk_cro_only.name,
        requested_by_id=test_user_employee.id,
        primary_approver_id=test_user_employee.id,
        reason="Escalated to CRO only",
        status=ApprovalStatus.PENDING_PRIVILEGED,
        requires_privileged_approval=True,
        scenario_key="kri_history_correction",
        scenario_approver_roles=["risk_owner", "cro"],
    )
    db_session.add_all([escalated_both, escalated_cro])
    await db_session.commit()
    risk_manager = await _reload_user(db_session, risk_manager.id)

    async with client_factory(user=test_user_cro) as client:
        cro_resp = await client.get("/api/v1/approvals/my-approvals")
    async with client_factory(user=risk_manager) as client:
        rm_resp = await client.get("/api/v1/approvals/my-approvals")
    async with client_factory(user=test_user_employee) as client:
        emp_resp = await client.get("/api/v1/approvals/my-approvals")

    assert cro_resp.status_code == 200, cro_resp.text
    assert {item["id"] for item in cro_resp.json()["items"]} == {escalated_both.id, escalated_cro.id}
    assert rm_resp.status_code == 200, rm_resp.text
    assert {item["id"] for item in rm_resp.json()["items"]} == {escalated_both.id}
    assert emp_resp.status_code == 200, emp_resp.text
    assert emp_resp.json()["items"] == []


@pytest.mark.asyncio
async def test_c_a2_09_internal_audit_immutable_and_restricted_permissions_blocked(
    client_factory,
    db_session: AsyncSession,
    test_user_cro: User,
):
    ia_role = await _create_role(
        db_session,
        name=RoleType.INTERNAL_AUDIT.value,
        permissions=[("risks", "read")],
        is_system=True,
    )
    custom_role = await _create_role(db_session, name="custom_mutable_role", permissions=[("risks", "read")])
    wildcard_perm = (
        await db_session.execute(select(Permission).where(Permission.resource == "*", Permission.action == "*"))
    ).scalar_one()
    users_write_perm = Permission(resource="users", action="write", description="Manage users")
    admin_revoke_perm = Permission(resource="admin", action="session.revoke", description="Revoke sessions")
    db_session.add_all([users_write_perm, admin_revoke_perm])
    await db_session.commit()

    async with client_factory(user=test_user_cro) as client:
        ia_patch = await client.patch(
            f"/api/v1/riskhub/roles/{ia_role.id}",
            json={"display_name": "Tampered Audit"},
        )
        create_wildcard = await client.post(
            "/api/v1/riskhub/roles",
            json={"name": "escalated_wc", "display_name": "Wildcard Role", "permission_ids": [wildcard_perm.id]},
        )
        patch_users_write = await client.patch(
            f"/api/v1/riskhub/roles/{custom_role.id}",
            json={"permission_ids": [users_write_perm.id]},
        )
        patch_admin_revoke = await client.patch(
            f"/api/v1/riskhub/roles/{custom_role.id}",
            json={"permission_ids": [admin_revoke_perm.id]},
        )

    assert ia_patch.status_code == 400, ia_patch.text
    assert create_wildcard.status_code == 400, create_wildcard.text
    assert patch_users_write.status_code == 400, patch_users_write.text
    assert patch_admin_revoke.status_code == 400, patch_admin_revoke.text


@pytest.mark.asyncio
async def test_c_a2_10_committee_summary_gates_recent_activity_on_activity_log_read(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    ia_role = await _create_role(
        db_session,
        name=RoleType.INTERNAL_AUDIT.value,
        permissions=[("risks", "read")],
        is_system=True,
    )
    auditor = User(
        name="Internal Auditor No ActLog",
        email="ia-no-actlog@example.test",
        role_id=ia_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add(auditor)
    await db_session.flush()
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.RISK,
            entity_id=1,
            entity_name="Sensitive Risk Activity",
            action=ActivityAction.CREATE,
            actor_id=test_user_cro.id,
            actor_name=test_user_cro.name,
            department_id=test_department.id,
            description="Sensitive activity description",
            created_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    await db_session.commit()
    auditor = await _reload_user(db_session, auditor.id)

    async with client_factory(user=auditor) as client:
        no_perm_resp = await client.get("/api/v1/dashboard/committee-summary")
    async with client_factory(user=test_user_cro) as client:
        cro_resp = await client.get("/api/v1/dashboard/committee-summary")

    assert no_perm_resp.status_code == 200, no_perm_resp.text
    assert no_perm_resp.json()["recent_activity"] == []
    assert "Sensitive activity description" not in no_perm_resp.text
    assert cro_resp.status_code == 200, cro_resp.text
    assert len(cro_resp.json()["recent_activity"]) == 1


@pytest.mark.asyncio
async def test_c_a2_11_dashboard_department_and_issue_metrics_enforce_strict_b1_filter(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = Department(name="B1 Other Dept", code="B1OTH", is_active=True)
    role = await _create_role(
        db_session,
        name="w1_b1_dashboard_user",
        permissions=[("risks", "read"), ("controls", "read"), ("issues", "read"), ("departments", "read")],
    )
    db_session.add(other_dept)
    await db_session.flush()
    user_a = User(
        name="Dept A B1 User",
        email="depta-b1@example.test",
        role_id=role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(user_a)
    await db_session.flush()
    db_session.add(
        Issue(
            title="Cross-dept owned issue in Dept B",
            description="Owned by Dept A user",
            severity=IssueSeverity.high.value,
            status=IssueStatus.open.value,
            source_type=IssueSourceType.manual.value,
            department_id=other_dept.id,
            owner_user_id=user_a.id,
            created_by_id=test_user_cro.id,
            opened_at=datetime.now(UTC) - timedelta(days=2),
        )
    )
    await db_session.commit()
    user_a = await _reload_user(db_session, user_a.id)

    async with client_factory(user=user_a) as client:
        dept_other = await client.get("/api/v1/dashboard/departments", params={"department_id": other_dept.id})
        dept_own = await client.get("/api/v1/dashboard/departments", params={"department_id": test_department.id})
        issues_all = await client.get("/api/v1/dashboard/issues-summary")
        issues_other = await client.get("/api/v1/dashboard/issues-summary", params={"department_id": other_dept.id})

    assert dept_other.status_code == 200 and dept_other.json() == []
    assert dept_own.status_code == 200 and [d["department_id"] for d in dept_own.json()] == [test_department.id]
    assert issues_all.status_code == 200 and issues_all.json()["open_issues"] == 1
    assert issues_other.status_code == 200 and issues_other.json()["open_issues"] == 0


@pytest.mark.asyncio
async def test_c_a2_12_archived_write_guards_write_scope_and_link_capabilities(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = Department(name="Write Scope Other Dept", code="WSOD", is_active=True)
    role = await _create_role(
        db_session,
        name="w1_write_scope_tester",
        permissions=[
            ("risks", "read"),
            ("risks", "write"),
            ("threats", "read"),
            ("processes", "read"),
            ("assets", "read"),
        ],
    )
    db_session.add(other_dept)
    await db_session.flush()
    dept_a_writer = User(
        name="Dept A Writer",
        email="depta-writer@example.test",
        role_id=role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(dept_a_writer)
    await db_session.flush()

    dept_b_risk = _make_risk(
        code="R-W1-DEPTB",
        name="Dept B Risk",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    archived_risk = _make_risk(
        code="R-W1-ARCH-12",
        name="Archived Risk 12",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    active_risk = _make_risk(
        code="R-W1-ACT-12",
        name="Active Risk 12",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    archived_control = _make_control(
        name="Archived Control 12",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    active_control = _make_control(
        name="Active Control 12",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    active_threat = Threat(
        name="Active Threat",
        category="Kybernetická",
        threat_steward_user_id=test_user_cro.id,
    )
    archived_threat = Threat(
        name="Archived Threat",
        category="Kybernetická",
        threat_steward_user_id=test_user_cro.id,
        is_archived=True,
    )
    active_process = _make_process(
        f_code="F-W1-12",
        name="Active Process 12",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    active_asset = _make_asset(
        name="Active Asset 12",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    db_session.add_all(
        [
            dept_b_risk,
            archived_risk,
            active_risk,
            archived_control,
            active_control,
            active_threat,
            archived_threat,
            active_process,
            active_asset,
        ]
    )
    await db_session.flush()

    dept_b_kri = KeyRiskIndicator(
        risk_id=dept_b_risk.id,
        metric_name="Dept B KRI",
        description="Read-only reporting owner in Dept A",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
        reporting_owner_id=dept_a_writer.id,
    )
    archived_kri = KeyRiskIndicator(
        risk_id=active_risk.id,
        metric_name="Archived KRI 12",
        description="Archived",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
        is_archived=True,
    )
    kri_on_archived_risk = KeyRiskIndicator(
        risk_id=archived_risk.id,
        metric_name="KRI on Archived Risk 12",
        description="Parent risk archived",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
    )
    db_session.add_all([dept_b_kri, archived_kri, kri_on_archived_risk])
    await db_session.flush()

    hist_b = KRIValueHistory(
        kri_id=dept_b_kri.id,
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        recorded_at=datetime.now(UTC),
        recorded_by_id=test_user_cro.id,
        value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        breach_status="within",
    )
    hist_archived_kri = KRIValueHistory(
        kri_id=archived_kri.id,
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        recorded_at=datetime.now(UTC),
        recorded_by_id=test_user_cro.id,
        value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        breach_status="within",
    )
    hist_archived_risk = KRIValueHistory(
        kri_id=kri_on_archived_risk.id,
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        recorded_at=datetime.now(UTC),
        recorded_by_id=test_user_cro.id,
        value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        breach_status="within",
    )
    db_session.add_all(
        [
            hist_b,
            hist_archived_kri,
            hist_archived_risk,
            ControlRiskLink(control_id=archived_control.id, risk_id=active_risk.id, effectiveness="medium"),
            ControlRiskLink(control_id=active_control.id, risk_id=archived_risk.id, effectiveness="medium"),
            ThreatRiskLink(threat_id=active_threat.id, risk_id=archived_risk.id),
            ThreatRiskLink(threat_id=archived_threat.id, risk_id=active_risk.id),
            RiskProcessLink(risk_id=archived_risk.id, process_id=active_process.id),
            RiskAssetLink(risk_id=archived_risk.id, asset_id=active_asset.id),
        ]
    )
    await db_session.commit()
    dept_a_writer = await _reload_user(db_session, dept_a_writer.id)

    # Cross-dept read-only KRI reporting owner with risks:write cannot correct history or mutate risk links.
    async with client_factory(user=dept_a_writer) as client:
        xdept_hist = await client.patch(
            f"/api/v1/kris/{dept_b_kri.id}/history/{hist_b.id}",
            json={"value": 30.0, "reason": "Unauthorized cross-dept correction"},
        )
        xdept_link = await client.post(
            f"/api/v1/risks/{dept_b_risk.id}/threat-links",
            json={"threat_id": active_threat.id},
        )
    assert xdept_hist.status_code == 403, xdept_hist.text
    assert xdept_link.status_code == 403, xdept_link.text

    # Archived write guards (409) and archived link capabilities (can_delete=False).
    async with client_factory(user=test_user_cro) as client:
        kri_on_arch = await client.post(
            "/api/v1/kris",
            json={
                "risk_id": archived_risk.id,
                "metric_name": "No KRI on archived risk",
                "description": "Should 409",
                "current_value": 10.0,
                "lower_limit": 0.0,
                "upper_limit": 50.0,
                "unit": "%",
            },
        )
        corr_arch_kri = await client.patch(
            f"/api/v1/kris/{archived_kri.id}/history/{hist_archived_kri.id}",
            json={"value": 25.0, "reason": "Archived KRI"},
        )
        corr_arch_risk = await client.patch(
            f"/api/v1/kris/{kri_on_archived_risk.id}/history/{hist_archived_risk.id}",
            json={"value": 25.0, "reason": "Archived Risk"},
        )
        ctrl_link_add_arch_ctrl = await client.post(
            f"/api/v1/controls/{archived_control.id}/risks",
            json={"risk_id": dept_b_risk.id, "effectiveness": "medium"},
        )
        ctrl_link_del_arch_ctrl = await client.delete(f"/api/v1/controls/{archived_control.id}/risks/{active_risk.id}")
        risk_link_add_arch_risk = await client.post(
            f"/api/v1/risks/{archived_risk.id}/controls",
            json={"control_id": archived_control.id, "effectiveness": "medium"},
        )
        risk_link_del_arch_risk = await client.delete(f"/api/v1/risks/{archived_risk.id}/controls/{active_control.id}")

        arch_risk_threats = await client.get(f"/api/v1/risks/{archived_risk.id}/threat-links")
        arch_threat_risks = await client.get(f"/api/v1/threats/{archived_threat.id}/risk-links")
        arch_risk_procs = await client.get(f"/api/v1/risks/{archived_risk.id}/process-links")
        arch_risk_assets = await client.get(f"/api/v1/risks/{archived_risk.id}/asset-links")

    assert kri_on_arch.status_code == 409, kri_on_arch.text
    assert corr_arch_kri.status_code == 409, corr_arch_kri.text
    assert corr_arch_risk.status_code == 409, corr_arch_risk.text
    assert ctrl_link_add_arch_ctrl.status_code == 409, ctrl_link_add_arch_ctrl.text
    assert ctrl_link_del_arch_ctrl.status_code == 409, ctrl_link_del_arch_ctrl.text
    assert risk_link_add_arch_risk.status_code == 409, risk_link_add_arch_risk.text
    assert risk_link_del_arch_risk.status_code == 409, risk_link_del_arch_risk.text

    assert arch_risk_threats.json()[0]["capabilities"]["can_delete"] is False
    assert arch_threat_risks.json()[0]["capabilities"]["can_delete"] is False
    assert arch_risk_procs.json()[0]["capabilities"]["can_delete"] is False
    assert arch_risk_assets.json()[0]["capabilities"]["can_delete"] is False


@pytest.mark.asyncio
async def test_c_a5_05_vendor_export_sets_no_store_and_enforces_row_cap(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    monkeypatch,
):
    db_session.add_all(
        [
            Vendor(
                name="Export Vendor 1",
                process="IT",
                department_id=test_department.id,
                outsourcing_owner_user_id=test_user_cro.id,
            ),
            Vendor(
                name="Export Vendor 2",
                process="IT",
                department_id=test_department.id,
                outsourcing_owner_user_id=test_user_cro.id,
            ),
        ]
    )
    await db_session.commit()

    async with client_factory(user=test_user_cro) as client:
        ok_resp = await client.get("/api/v1/vendors/export")
        assert ok_resp.status_code == 200, ok_resp.text
        assert ok_resp.headers.get("cache-control") == "no-store"
        assert ok_resp.headers.get("pragma") == "no-cache"

        too_long_search = await client.get("/api/v1/vendors", params={"search": "x" * 201})
        assert too_long_search.status_code == 422, too_long_search.text

        monkeypatch.setattr(vendor_crud, "MAX_VENDOR_EXPORT_ROWS", 1)
        capped_resp = await client.get("/api/v1/vendors/export")
        assert capped_resp.status_code == 413, capped_resp.text
        assert capped_resp.json()["detail"]["code"] == "synchronous_export_limit_exceeded"


@pytest.mark.asyncio
async def test_c_a5_10_control_execution_and_control_risk_links_emit_activity_logs(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    control = _make_control(name="Audited Control", department_id=test_department.id, owner_id=test_user_cro.id)
    risk = _make_risk(
        code="R-W1-AUDIT",
        name="Audited Risk",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    db_session.add_all([control, risk])
    await db_session.commit()

    async with client_factory(user=test_user_cro) as client:
        exec_resp = await client.post(
            f"/api/v1/controls/{control.id}/executions",
            json={"result": "passed", "notes": "Routine check"},
        )
        link_create = await client.post(
            f"/api/v1/controls/{control.id}/risks",
            json={"risk_id": risk.id, "effectiveness": "high"},
        )
        link_delete = await client.delete(f"/api/v1/controls/{control.id}/risks/{risk.id}")
        risk_side_create = await client.post(
            f"/api/v1/risks/{risk.id}/controls",
            json={"control_id": control.id, "effectiveness": "high"},
        )
        risk_side_delete = await client.delete(f"/api/v1/risks/{risk.id}/controls/{control.id}")

    assert exec_resp.status_code == 201, exec_resp.text
    assert link_create.status_code == 201, link_create.text
    assert link_delete.status_code == 204, link_delete.text
    assert risk_side_create.status_code == 201, risk_side_create.text
    assert risk_side_delete.status_code == 204, risk_side_delete.text

    logs = (await db_session.execute(select(ActivityLog).order_by(ActivityLog.id.asc()))).scalars().all()
    log_pairs = [(row.entity_type, row.action) for row in logs]
    assert (ActivityEntityType.CONTROL_EXECUTION, ActivityAction.CREATE) in log_pairs
    assert log_pairs.count((ActivityEntityType.CONTROL_RISK_LINK, ActivityAction.CREATE)) == 2
    assert log_pairs.count((ActivityEntityType.CONTROL_RISK_LINK, ActivityAction.DELETE)) == 2


@pytest.mark.asyncio
async def test_c_a2_01_dq_link_checks_dq11_and_dq15_enforce_both_endpoints(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    from app.models import ProcessVendorLink
    from app.services._ict_register_lifecycle.derivation import (
        AssetDerivationInput,
        IctRegisterGraph,
        ProcessAssetLinkInput,
        ProcessDerivationInput,
    )
    from app.services._ict_register_lifecycle.derivation_inputs import load_dq_viewer_scope
    from app.services._ict_register_lifecycle.dq import (
        IctRegisterDqGraph,
        derive_ict_register_dq,
        visible_dq_result,
    )
    from app.services._ict_register_reference.parameters import load_ict_workbook_parameter_set

    other_dept = Department(name="DQ Link Hidden Dept", code="DQLH", is_active=True)
    db_session.add(other_dept)
    await db_session.flush()

    vis_proc = _make_process(
        f_code="F-DQL-VIS",
        name="Visible Link Process",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    hid_proc = _make_process(
        f_code="F-DQL-HID",
        name="Hidden Link Process",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    vis_asset = _make_asset(
        name="Visible Link Asset",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    hid_asset = _make_asset(
        name="Hidden Link Asset",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    vis_vendor = Vendor(
        name="Visible Link Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    hid_vendor = Vendor(
        name="Hidden Link Vendor",
        process="IT",
        department_id=other_dept.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add_all([vis_proc, hid_proc, vis_asset, hid_asset, vis_vendor, hid_vendor])
    await db_session.flush()
    db_session.add_all(
        [
            ProcessVendorLink(process_id=vis_proc.id, vendor_id=vis_vendor.id),
            ProcessVendorLink(process_id=vis_proc.id, vendor_id=hid_vendor.id),
            ProcessVendorLink(process_id=hid_proc.id, vendor_id=vis_vendor.id),
        ]
    )
    await db_session.commit()

    # DQ-15 end-to-end HTTP check: only the pair where BOTH Process & Vendor are visible survives.
    async with client_factory(user=test_user_employee) as client:
        dq15_resp = await client.get("/api/v1/ict-register/dq/DQ-15/violations")

    assert dq15_resp.status_code == 200, dq15_resp.text
    dq15_items = dq15_resp.json()["items"]
    assert len(dq15_items) == 1
    assert dq15_items[0]["entity_id"] == vis_vendor.id
    assert "Hidden Link Process" not in dq15_resp.text
    assert "Hidden Link Vendor" not in dq15_resp.text

    # DQ-11 (duplicate Process<->Asset pairs): both Process AND Asset must be readable.
    dq_graph = IctRegisterDqGraph(
        graph=IctRegisterGraph(
            processes=(
                ProcessDerivationInput(id=vis_proc.id, l1_process=vis_proc.l1_process),
                ProcessDerivationInput(id=hid_proc.id, l1_process=hid_proc.l1_process),
            ),
            assets=(
                AssetDerivationInput(id=vis_asset.id, name=vis_asset.name),
                AssetDerivationInput(id=hid_asset.id, name=hid_asset.name),
            ),
            process_asset_links=(
                ProcessAssetLinkInput(process_id=vis_proc.id, asset_id=vis_asset.id),
                ProcessAssetLinkInput(process_id=vis_proc.id, asset_id=vis_asset.id),
                ProcessAssetLinkInput(process_id=vis_proc.id, asset_id=hid_asset.id),
                ProcessAssetLinkInput(process_id=vis_proc.id, asset_id=hid_asset.id),
                ProcessAssetLinkInput(process_id=hid_proc.id, asset_id=vis_asset.id),
                ProcessAssetLinkInput(process_id=hid_proc.id, asset_id=vis_asset.id),
            ),
        )
    )
    parameter_set = await load_ict_workbook_parameter_set(db_session)
    global_dq = derive_ict_register_dq(dq_graph, parameter_set)
    viewer_scope = await load_dq_viewer_scope(db_session, test_user_employee, global_dq)
    filtered_dq = visible_dq_result(global_dq, viewer_scope)
    dq11 = next(check for check in filtered_dq.checks if check.check_id == "DQ-11")
    assert dq11.count == 6
    assert len(dq11.violating_rows) == 2
    assert all(
        row.process_scope_ids == (vis_proc.id,) and row.asset_scope_ids == (vis_asset.id,)
        for row in dq11.violating_rows
    )


@pytest.mark.asyncio
async def test_c_a2_04_department_head_approval_resource_and_asset_links_no_missing_greenlet(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_department_head: User,
):
    from app.services.approval_scenario_policy import can_view_approval_resource

    other_dept = Department(name="Dept Head Foreign Dept", code="DHFD", is_active=True)
    db_session.add(other_dept)
    await db_session.flush()

    own_asset_a = _make_asset(
        name="Dept Head Asset A",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        preliminary_criticality="low",
    )
    own_asset_b = _make_asset(
        name="Dept Head Asset B",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        preliminary_criticality="low",
    )
    foreign_asset = _make_asset(
        name="Foreign Dept Asset",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
        preliminary_criticality="low",
    )
    own_process = _make_process(
        f_code="F-DH-LINK",
        name="Dept Head Process",
        department_id=test_department.id,
        owner_id=test_user_department_head.id,
    )
    db_session.add_all([own_asset_a, own_asset_b, foreign_asset, own_process])
    await db_session.flush()

    own_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.ASSET,
        resource_id=own_asset_a.id,
        resource_name=own_asset_a.name,
        requested_by_id=test_user_cro.id,
        reason="Test own dept asset approval view",
        status=ApprovalStatus.PENDING,
    )
    foreign_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.ASSET,
        resource_id=foreign_asset.id,
        resource_name=foreign_asset.name,
        requested_by_id=test_user_cro.id,
        reason="Test foreign dept asset approval view",
        status=ApprovalStatus.PENDING,
    )
    db_session.add_all([own_approval, foreign_approval])
    await db_session.commit()

    own_approval_id = own_approval.id
    foreign_approval_id = foreign_approval.id
    asset_a_id = own_asset_a.id
    asset_b_id = own_asset_b.id
    process_id = own_process.id
    dept_head_id = test_user_department_head.id

    # Expire ORM cache so Asset.owning_department MUST be eager-loaded (proving no MissingGreenlet).
    db_session.expire_all()
    dept_head = await _reload_user(db_session, dept_head_id)
    loaded_own_approval = await db_session.get(ApprovalRequest, own_approval_id)
    loaded_foreign_approval = await db_session.get(ApprovalRequest, foreign_approval_id)
    assert loaded_own_approval is not None and loaded_foreign_approval is not None
    assert await can_view_approval_resource(db_session, dept_head, loaded_own_approval) is True
    assert await can_view_approval_resource(db_session, dept_head, loaded_foreign_approval) is False

    async with client_factory(user=dept_head) as client:
        add_aa = await client.post(
            f"/api/v1/assets/{asset_a_id}/asset-links",
            json={
                "dependent_asset_id": asset_a_id,
                "supporting_asset_id": asset_b_id,
                "dependency_type": "Datová",
                "spof": "Ne",
            },
        )
        assert add_aa.status_code == 201, add_aa.text
        link_id = add_aa.json()["id"]

        del_aa = await client.delete(f"/api/v1/assets/{asset_a_id}/asset-links/{link_id}")
        assert del_aa.status_code == 204, del_aa.text

        add_pa = await client.post(
            f"/api/v1/assets/{asset_a_id}/process-links",
            json={
                "process_id": process_id,
                "is_primary": True,
            },
        )
        assert add_pa.status_code == 201, add_pa.text


@pytest.mark.asyncio
async def test_c_a2_05_direct_issue_source_rejects_archived_and_capabilities_match(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = Department(name="Cap Foreign Dept", code="CAPF", is_active=True)
    role = await _create_role(
        db_session,
        name="w1_issue_cap_tester",
        permissions=[
            ("issues", "read"),
            ("issues", "write"),
            ("risks", "read"),
            ("controls", "read"),
            ("vendors", "read"),
        ],
    )
    db_session.add(other_dept)
    await db_session.flush()
    dept_user = User(
        name="Dept Issue Cap User",
        email="dept-issue-cap@example.test",
        role_id=role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add(dept_user)
    await db_session.flush()

    active_risk = _make_risk(
        code="R-W1-C05-ACT",
        name="Active Risk C05",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    archived_risk = _make_risk(
        code="R-W1-C05-ARCH",
        name="Archived Risk C05",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    foreign_risk = _make_risk(
        code="R-W1-C05-FOR",
        name="Foreign Risk C05",
        department_id=other_dept.id,
        owner_id=dept_user.id,
    )
    active_control = _make_control(
        name="Active Control C05",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    archived_control = _make_control(
        name="Archived Control C05",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    foreign_control = _make_control(
        name="Foreign Control C05",
        department_id=other_dept.id,
        owner_id=dept_user.id,
    )
    foreign_vendor = Vendor(
        name="Foreign Owned Vendor C05",
        process="IT",
        department_id=other_dept.id,
        outsourcing_owner_user_id=dept_user.id,
    )
    db_session.add_all(
        [
            active_risk,
            archived_risk,
            foreign_risk,
            active_control,
            archived_control,
            foreign_control,
            foreign_vendor,
        ]
    )
    await db_session.flush()

    archived_exec = ControlExecution(
        control_id=archived_control.id,
        executed_by_id=test_user_cro.id,
        result="failed",
    )
    archived_kri = KeyRiskIndicator(
        risk_id=active_risk.id,
        metric_name="Archived KRI C05",
        description="Archived",
        current_value=80.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=True,
    )
    kri_on_archived_risk = KeyRiskIndicator(
        risk_id=archived_risk.id,
        metric_name="KRI on Archived Risk C05",
        description="Parent archived",
        current_value=80.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
    )
    foreign_kri = KeyRiskIndicator(
        risk_id=foreign_risk.id,
        metric_name="Foreign Owned KRI C05",
        description="Cross-dept reporting owner",
        current_value=80.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        reporting_owner_id=dept_user.id,
    )
    active_kri = KeyRiskIndicator(
        risk_id=active_risk.id,
        metric_name="Active KRI C05",
        description="In-dept active KRI",
        current_value=80.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
    )
    existing_issue = Issue(
        title="Existing Manual Issue",
        description="For update source switch test",
        severity=IssueSeverity.medium.value,
        status=IssueStatus.open.value,
        source_type=IssueSourceType.manual.value,
        department_id=test_department.id,
        created_by_id=test_user_cro.id,
        opened_at=datetime.now(UTC),
    )
    db_session.add_all(
        [archived_exec, archived_kri, kri_on_archived_risk, foreign_kri, active_kri, existing_issue]
    )
    await db_session.commit()
    dept_user = await _reload_user(db_session, dept_user.id)

    # 1. Direct POST /issues and PATCH /issues/{id} reject archived control/KRI/parent-Risk sources with 409.
    async with client_factory(user=test_user_cro) as client:
        for source_type, source_id in (
            ("control_execution", archived_exec.id),
            ("kri_breach", archived_kri.id),
            ("kri_breach", kri_on_archived_risk.id),
        ):
            create_resp = await client.post(
                "/api/v1/issues",
                json={
                    "title": f"Direct archived {source_type}",
                    "severity": "high",
                    "department_id": test_department.id,
                    "source_type": source_type,
                    "source_id": source_id,
                },
            )
            assert create_resp.status_code == 409, f"create {source_type}: {create_resp.text}"

            patch_resp = await client.patch(
                f"/api/v1/issues/{existing_issue.id}",
                json={"source_type": source_type, "source_id": source_id},
            )
            assert patch_resp.status_code == 409, f"patch {source_type}: {patch_resp.text}"

        # Archived entities report can_create_issue=False even for CRO.
        assert (await client.get(f"/api/v1/risks/{archived_risk.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False
        assert (await client.get(f"/api/v1/controls/{archived_control.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False
        assert (
            await client.get(f"/api/v1/kris/{archived_kri.id}", params={"include_archived": True})
        ).json()["capabilities"]["can_create_issue"] is False
        assert (await client.get(f"/api/v1/kris/{kri_on_archived_risk.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False

    # 2. Dept-scoped user sees can_create_issue=True for active in-dept items, False for foreign-dept owned items.
    async with client_factory(user=dept_user) as client:
        assert (await client.get(f"/api/v1/risks/{active_risk.id}")).json()["capabilities"][
            "can_create_issue"
        ] is True
        assert (await client.get(f"/api/v1/controls/{active_control.id}")).json()["capabilities"][
            "can_create_issue"
        ] is True
        assert (await client.get(f"/api/v1/kris/{active_kri.id}")).json()["capabilities"][
            "can_create_issue"
        ] is True
        assert (await client.get(f"/api/v1/risks/{foreign_risk.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False
        assert (await client.get(f"/api/v1/controls/{foreign_control.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False
        assert (await client.get(f"/api/v1/kris/{foreign_kri.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False
        assert (await client.get(f"/api/v1/vendors/{foreign_vendor.id}")).json()["capabilities"][
            "can_create_issue"
        ] is False


@pytest.mark.asyncio
async def test_c_a2_06_orphan_resolution_governed_replay_and_vendor_helpers_reject_platform_admin(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
    test_user_platform_admin: User,
):
    from app.core.permissions import can_read_vendor, can_read_vendor_id
    from app.models import OrphanedItem
    from app.services._authorization_capabilities import vendor_capabilities
    from app.services._governed_mutations.asset_resolution_replay import asset_edit_references_are_live
    from app.services._orphaned_items.resolution import (
        _get_fallback_owner_id,
        resolve_orphan,
        validate_resolution_context,
    )

    # 1. _get_fallback_owner_id prefers active CRO/Risk Manager and never returns Platform Admin.
    fallback_id = await _get_fallback_owner_id(db_session)
    assert fallback_id == test_user_cro.id
    assert fallback_id != test_user_platform_admin.id

    test_user_cro.is_active = False
    await db_session.flush()
    assert await _get_fallback_owner_id(db_session) is None
    test_user_cro.is_active = True
    await db_session.flush()

    # 2. Orphan resolution rejects canonical Platform Admin for risk, control, kri, vendor.
    risk = _make_risk(
        code="R-W1-ORPH-ADM",
        name="Orphan Risk Admin Test",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
    )
    target_risk = _make_risk(
        code="R-W1-ORPH-TGT",
        name="Target Risk Admin Test",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    control = _make_control(
        name="Orphan Control Admin Test",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
    )
    vendor = Vendor(
        name="Orphan Vendor Admin Test",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_employee.id,
        replaceability="not_substitutable",
    )
    legacy_admin_vendor = Vendor(
        name="Legacy Admin Owned Vendor Helper Test",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_platform_admin.id,
    )
    db_session.add_all([risk, target_risk, control, vendor, legacy_admin_vendor])
    await db_session.flush()
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Orphan KRI Admin Test",
        description="Orphan KRI",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
    )
    db_session.add(kri)
    await db_session.flush()

    orphans = {
        "risk": OrphanedItem(
            item_type="risk", item_id=risk.id, previous_owner_id=test_user_employee.id, status="pending"
        ),
        "control": OrphanedItem(
            item_type="control", item_id=control.id, previous_owner_id=test_user_employee.id, status="pending"
        ),
        "kri": OrphanedItem(
            item_type="kri", item_id=kri.id, previous_owner_id=test_user_employee.id, status="pending"
        ),
        "vendor": OrphanedItem(
            item_type="vendor",
            item_id=vendor.id,
            previous_owner_id=test_user_employee.id,
            responsibility_role="outsourcing_owner",
            status="pending",
        ),
    }
    db_session.add_all(orphans.values())
    await db_session.commit()

    for item_type, orphan in orphans.items():
        kwargs: dict[str, int] = {"new_owner_id": test_user_platform_admin.id}
        if item_type == "kri":
            kwargs["target_risk_id"] = target_risk.id
        with pytest.raises(ValueError, match="Platform admins cannot own"):
            await validate_resolution_context(db_session, orphan_id=orphan.id, **kwargs)

    with pytest.raises(ValueError, match="Platform admins cannot own"):
        await resolve_orphan(
            db_session,
            orphans["vendor"].id,
            resolved_by_id=test_user_cro.id,
            new_owner_id=test_user_platform_admin.id,
        )

    # 3. can_read_vendor, can_read_vendor_id, and vendor_capabilities deny canonical Platform Admin.
    platform_admin = await _reload_user(db_session, test_user_platform_admin.id)
    assert can_read_vendor(legacy_admin_vendor, platform_admin) is False
    assert await can_read_vendor_id(db_session, platform_admin, legacy_admin_vendor.id) is False
    caps = vendor_capabilities(platform_admin, legacy_admin_vendor)
    assert all(value is False for value in caps.model_dump().values())

    # 4. Governed Asset edit replay rejects Platform Admin owner (asset_edit_references_are_live).
    assert (
        await asset_edit_references_are_live(
            db_session,
            proposed_updates={"business_owner_user_id": test_user_platform_admin.id},
        )
        is False
    )
    assert (
        await asset_edit_references_are_live(
            db_session,
            proposed_updates={"business_owner_user_id": test_user_cro.id},
        )
        is True
    )

    # 5. Governed Vendor edit replay expires if proposed owner becomes Platform Admin before approval.
    for key in ("protected_vendor_edit", "accountability_reassignment"):
        scenario = (
            await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == key))
        ).scalar_one_or_none()
        if scenario is None:
            db_session.add(
                ApprovalScenario(
                    key=key,
                    display_name=key,
                    description=key,
                    requires_approval=True,
                    approver_roles=["cro", "risk_manager"],
                )
            )
        else:
            scenario.requires_approval = True
            scenario.approver_roles = ["cro", "risk_manager"]

    future_admin = User(
        name="Promoted To Admin Later",
        email="promoted-admin-later@example.test",
        role_id=test_user_employee.role_id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    rm_role = await _create_role(
        db_session,
        name=RoleType.RISK_MANAGER.value,
        permissions=[("approvals", "write"), ("vendors", "read"), ("vendors", "write")],
    )
    risk_manager = User(
        name="RM Vendor Approver",
        email="rm-vendor-approver@example.test",
        role_id=rm_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    protected_vendor = Vendor(
        name="Governed Replay Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_employee.id,
        replaceability="not_substitutable",
    )
    db_session.add_all([future_admin, risk_manager, protected_vendor])
    await db_session.commit()

    protected_vendor_id = protected_vendor.id
    employee_id = test_user_employee.id
    cro = await _reload_user(db_session, test_user_cro.id)
    risk_manager = await _reload_user(db_session, risk_manager.id)
    async with client_factory(user=cro) as client:
        queued = await client.patch(
            f"/api/v1/vendors/{protected_vendor_id}",
            json={
                "outsourcing_owner_user_id": future_admin.id,
                "request_reason": "Owner handoff before role change",
            },
        )
    assert queued.status_code == 202, queued.text
    approval_id = queued.json()["approval_id"]

    # Promote proposed owner to canonical Platform Admin before approval replay runs.
    promoted_row = await db_session.get(User, future_admin.id)
    assert promoted_row is not None
    promoted_row.role_id = test_user_platform_admin.role_id
    await db_session.commit()

    async with client_factory(user=risk_manager) as client:
        approve_resp = await client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            json={"resolution_notes": "Attempt replay after promotion"},
        )
    assert approve_resp.status_code == 200, approve_resp.text
    assert approve_resp.json()["status"] == "expired"
    db_session.expire_all()
    persisted_vendor = await db_session.get(Vendor, protected_vendor_id)
    assert persisted_vendor is not None
    assert persisted_vendor.outsourcing_owner_user_id == employee_id


@pytest.mark.asyncio
async def test_c_a2_12_kri_intake_no_oracle_and_archived_parent_risk_guards(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    other_dept = Department(name="KRI Oracle Other Dept", code="KOOD", is_active=True)
    db_session.add(other_dept)
    await db_session.flush()

    active_risk_other_dept = _make_risk(
        code="R-W1-KRI-OTH",
        name="Other Dept Risk",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
    )
    archived_parent_risk = _make_risk(
        code="R-W1-KRI-ARCHP",
        name="Archived Parent Risk",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    db_session.add_all([active_risk_other_dept, archived_parent_risk])
    await db_session.flush()

    archived_foreign_kri = KeyRiskIndicator(
        risk_id=active_risk_other_dept.id,
        metric_name="Archived Foreign KRI",
        description="Should 403 not 409 for unauthorized user",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=True,
    )
    active_kri_on_archived_risk = KeyRiskIndicator(
        risk_id=archived_parent_risk.id,
        metric_name="Active KRI on Archived Risk",
        description="Parent risk is archived",
        current_value=10.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=False,
    )
    db_session.add_all([archived_foreign_kri, active_kri_on_archived_risk])
    await db_session.commit()

    # Unauthorized caller probing archived KRI gets 403 (eliminating 409-before-403 oracle).
    async with client_factory(user=test_user_employee) as client:
        oracle_resp = await client.post(
            f"/api/v1/kris/{archived_foreign_kri.id}/values",
            json={"value": 25.0},
        )
    assert oracle_resp.status_code == 403, oracle_resp.text

    # Authorized CRO cannot submit values or update an active KRI whose parent Risk is archived.
    async with client_factory(user=test_user_cro) as client:
        submit_archived_parent = await client.post(
            f"/api/v1/kris/{active_kri_on_archived_risk.id}/values",
            json={"value": 25.0},
        )
        update_archived_parent = await client.put(
            f"/api/v1/kris/{active_kri_on_archived_risk.id}",
            json={"metric_name": "Should Not Update"},
        )
        detail_resp = await client.get(f"/api/v1/kris/{active_kri_on_archived_risk.id}")

    assert submit_archived_parent.status_code == 409, submit_archived_parent.text
    assert update_archived_parent.status_code == 409, update_archived_parent.text
    assert detail_resp.status_code == 200, detail_resp.text
    caps = detail_resp.json()["capabilities"]
    for key in (
        "can_update",
        "can_update_sensitive_fields",
        "can_request_update_approval",
        "can_submit_value",
        "can_submit_backdated_value",
        "can_request_value_submission_approval",
        "can_request_history_correction",
        "can_apply_history_correction_immediately",
        "can_link_vendors",
        "can_unlink_vendors",
        "can_create_issue",
    ):
        assert caps[key] is False, f"Expected {key}=False when parent risk is archived"


@pytest.mark.asyncio
async def test_c_a2_15_vendor_unassigned_owner_denial_and_b1_strict_filter(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    from app.core.permissions import (
        can_read_vendor,
        can_read_vendor_id,
        vendor_visibility_clause,
    )
    from app.services._authorization_capabilities import vendor_capabilities

    other_dept = Department(name="Vendor B1 Foreign Dept", code="VB1F", is_active=True)
    no_vendor_read_role = await _create_role(
        db_session,
        name="w1_owner_only_no_vendor_read",
        permissions=[("risks", "read")],
    )
    vendor_read_role = await _create_role(
        db_session,
        name="w1_scoped_vendor_reader",
        permissions=[("vendors", "read")],
    )
    db_session.add(other_dept)
    await db_session.flush()

    owner_only_user = User(
        name="Owner Only Scoped User",
        email="owner-only-scoped@example.test",
        role_id=no_vendor_read_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    scoped_reader = User(
        name="Scoped Vendor Reader",
        email="scoped-vendor-reader@example.test",
        role_id=vendor_read_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add_all([owner_only_user, scoped_reader])
    await db_session.flush()

    unassigned_vendor = Vendor(
        name="Unassigned Owned Vendor",
        process="IT",
        department_id=None,
        outsourcing_owner_user_id=owner_only_user.id,
    )
    unassigned_reader_vendor = Vendor(
        name="Unassigned Reader Owned Vendor",
        process="IT",
        department_id=None,
        outsourcing_owner_user_id=scoped_reader.id,
    )
    own_dept_vendor = Vendor(
        name="Own Dept Owned Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=owner_only_user.id,
    )
    foreign_dept_vendor = Vendor(
        name="Foreign Dept Owned Vendor",
        process="IT",
        department_id=other_dept.id,
        outsourcing_owner_user_id=owner_only_user.id,
    )
    db_session.add_all(
        [unassigned_vendor, unassigned_reader_vendor, own_dept_vendor, foreign_dept_vendor]
    )
    await db_session.commit()

    owner_only_user = await _reload_user(db_session, owner_only_user.id)
    scoped_reader = await _reload_user(db_session, scoped_reader.id)

    # 1. Unassigned vendors are denied to non-privileged scoped owners across every predicate.
    for user, target in (
        (owner_only_user, unassigned_vendor),
        (scoped_reader, unassigned_reader_vendor),
    ):
        assert can_read_vendor(target, user) is False
        assert await can_read_vendor_id(db_session, user, target.id) is False
        caps = vendor_capabilities(user, target)
        assert caps.can_read is False
        assert caps.can_update is False
        clause = vendor_visibility_clause(user, include_owner_without_permission=True)
        visible_ids = set(
            (await db_session.execute(select(Vendor.id).where(clause))).scalars().all()
            if clause is not None
            else ()
        )
        assert target.id not in visible_ids

    from app.services._vendor_workflow import apply_vendor_visibility_scope

    # 2. B1 strict department filter applies when include_owner_without_permission=True.
    foreign_clause = vendor_visibility_clause(
        owner_only_user,
        department_id=other_dept.id,
        include_owner_without_permission=True,
    )
    assert (await db_session.execute(select(Vendor.id).where(foreign_clause))).scalars().all() == []
    assert (
        await db_session.execute(
            apply_vendor_visibility_scope(select(Vendor.id), owner_only_user, department_id=other_dept.id)
        )
    ).scalars().all() == []

    own_clause = vendor_visibility_clause(
        owner_only_user,
        department_id=test_department.id,
        include_owner_without_permission=True,
    )
    assert (await db_session.execute(select(Vendor.id).where(own_clause))).scalars().all() == [
        own_dept_vendor.id
    ]
    assert (
        await db_session.execute(
            apply_vendor_visibility_scope(select(Vendor.id), owner_only_user, department_id=test_department.id)
        )
    ).scalars().all() == [own_dept_vendor.id]

    async with client_factory(user=owner_only_user) as client:
        unfiltered = await client.get("/api/v1/vendors")
        own_filtered = await client.get("/api/v1/vendors", params={"department_id": test_department.id})
        unassigned_detail = await client.get(f"/api/v1/vendors/{unassigned_vendor.id}")

    assert unfiltered.status_code == 200, unfiltered.text
    assert {item["id"] for item in unfiltered.json()["items"]} == {
        own_dept_vendor.id,
        foreign_dept_vendor.id,
    }
    assert own_filtered.status_code == 200, own_filtered.text
    assert [item["id"] for item in own_filtered.json()["items"]] == [own_dept_vendor.id]
    assert unassigned_detail.status_code == 404


@pytest.mark.asyncio
async def test_minor_fetch_committee_core_defaults_fail_closed_on_activity_log(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    from app.services._dashboard_metrics.committee_projection import fetch_committee_core

    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.RISK,
            entity_id=1,
            entity_name="Fail Closed Activity",
            action=ActivityAction.CREATE,
            actor_id=test_user_cro.id,
            actor_name=test_user_cro.name,
            department_id=test_department.id,
            description="Must not appear when can_read_activity_log is omitted",
            created_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    await db_session.commit()

    _, _, default_activity, _ = await fetch_committee_core(db_session, dept_ids=None)
    assert default_activity == []

    _, _, allowed_activity, _ = await fetch_committee_core(
        db_session,
        dept_ids=None,
        can_read_activity_log=True,
    )
    assert len(allowed_activity) == 1


@pytest.mark.asyncio
async def test_c_a2_15_vendor_http_b1_strict_department_filters_and_export_cap(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
):
    import csv
    import io

    other_dept = Department(name="Vendor HTTP B1 Foreign Dept", code="VHB1", is_active=True)
    no_vendor_read_role = await _create_role(
        db_session,
        name="w1_p2_owner_only_vendor",
        permissions=[("risks", "read"), ("reports", "read")],
    )
    scoped_reader_role = await _create_role(
        db_session,
        name="w1_p2_scoped_vendor_reader",
        permissions=[("vendors", "read"), ("reports", "read")],
    )
    db_session.add(other_dept)
    await db_session.flush()

    owner_only = User(
        name="Owner Only B1 User",
        email="owner-only-b1@example.test",
        role_id=no_vendor_read_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    scoped_reader = User(
        name="Scoped Reader B1 User",
        email="scoped-reader-b1@example.test",
        role_id=scoped_reader_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    db_session.add_all([owner_only, scoped_reader])
    await db_session.flush()

    own_owner_vendor = Vendor(
        name="Own Dept Owner Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=owner_only.id,
    )
    foreign_owner_vendor = Vendor(
        name="Foreign Dept Owner Vendor",
        process="IT",
        department_id=other_dept.id,
        outsourcing_owner_user_id=owner_only.id,
    )
    own_reader_vendor = Vendor(
        name="Own Dept Reader Vendor",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=scoped_reader.id,
    )
    foreign_reader_vendor = Vendor(
        name="Foreign Dept Reader Vendor",
        process="IT",
        department_id=other_dept.id,
        outsourcing_owner_user_id=scoped_reader.id,
    )
    db_session.add_all([own_owner_vendor, foreign_owner_vendor, own_reader_vendor, foreign_reader_vendor])
    await db_session.commit()

    owner_only = await _reload_user(db_session, owner_only.id)
    scoped_reader = await _reload_user(db_session, scoped_reader.id)

    # 1. owner_only: unfiltered keeps cross-dept owned vendor, explicit foreign filter returns 0 items.
    async with client_factory(user=owner_only) as client:
        unfiltered = await client.get("/api/v1/vendors")
        foreign_scalar = await client.get("/api/v1/vendors", params={"department_id": other_dept.id})
        foreign_multi = await client.get("/api/v1/vendors", params=[("department_ids", str(other_dept.id))])
        mixed_multi = await client.get(
            "/api/v1/vendors",
            params=[("department_ids", str(test_department.id)), ("department_ids", str(other_dept.id))],
        )
        export_denied = await client.get("/api/v1/vendors/export", params={"department_id": other_dept.id})

    assert unfiltered.status_code == 200, unfiltered.text
    assert {item["id"] for item in unfiltered.json()["items"]} == {own_owner_vendor.id, foreign_owner_vendor.id}
    assert foreign_scalar.status_code == 200 and foreign_scalar.json()["items"] == []
    assert foreign_scalar.json()["total"] == 0
    assert foreign_multi.status_code == 200 and foreign_multi.json()["items"] == []
    assert foreign_multi.json()["total"] == 0
    assert mixed_multi.status_code == 200
    assert [item["id"] for item in mixed_multi.json()["items"]] == [own_owner_vendor.id]
    assert export_denied.status_code == 403

    # 2. scoped_reader: unfiltered keeps cross-dept owned vendor, explicit foreign filter & export return 0 items.
    async with client_factory(user=scoped_reader) as client:
        unfiltered_r = await client.get("/api/v1/vendors")
        foreign_scalar_r = await client.get("/api/v1/vendors", params={"department_id": other_dept.id})
        foreign_multi_r = await client.get("/api/v1/vendors", params=[("department_ids", str(other_dept.id))])
        mixed_multi_r = await client.get(
            "/api/v1/vendors",
            params=[("department_ids", str(test_department.id)), ("department_ids", str(other_dept.id))],
        )
        export_foreign_scalar = await client.get("/api/v1/vendors/export", params={"department_id": other_dept.id})
        export_foreign_multi = await client.get(
            "/api/v1/vendors/export",
            params=[("department_ids", str(other_dept.id))],
        )
        export_own = await client.get("/api/v1/vendors/export", params={"department_id": test_department.id})

    assert unfiltered_r.status_code == 200, unfiltered_r.text
    assert {item["id"] for item in unfiltered_r.json()["items"]} == {
        own_owner_vendor.id,
        own_reader_vendor.id,
        foreign_reader_vendor.id,
    }
    assert foreign_scalar_r.status_code == 200 and foreign_scalar_r.json()["items"] == []
    assert foreign_scalar_r.json()["total"] == 0
    assert foreign_multi_r.status_code == 200 and foreign_multi_r.json()["items"] == []
    assert foreign_multi_r.json()["total"] == 0
    assert mixed_multi_r.status_code == 200
    assert {item["id"] for item in mixed_multi_r.json()["items"]} == {own_owner_vendor.id, own_reader_vendor.id}

    assert export_foreign_scalar.status_code == 200, export_foreign_scalar.text
    assert list(csv.DictReader(io.StringIO(export_foreign_scalar.text))) == []
    assert export_foreign_multi.status_code == 200, export_foreign_multi.text
    assert list(csv.DictReader(io.StringIO(export_foreign_multi.text))) == []
    assert export_own.status_code == 200, export_own.text
    own_export_names = {row["name"] for row in csv.DictReader(io.StringIO(export_own.text))}
    assert own_export_names == {"Own Dept Owner Vendor", "Own Dept Reader Vendor"}

    # 3. Export with group_by and no group_value enforces the sync export row cap against response.total.
    monkeypatch.setattr(vendor_crud, "MAX_VENDOR_EXPORT_ROWS", 1)
    async with client_factory(user=test_user_cro) as client:
        grouped_export = await client.get("/api/v1/vendors/export", params={"group_by": "type"})
    assert grouped_export.status_code == 413, grouped_export.text


@pytest.mark.asyncio
async def test_c_a2_06_governed_vendor_create_replay_expires_on_platform_admin_promotion(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
    test_user_platform_admin: User,
):
    scenario = (
        await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == "protected_vendor_edit"))
    ).scalar_one_or_none()
    if scenario is None:
        db_session.add(
            ApprovalScenario(
                key="protected_vendor_edit",
                display_name="Protected Vendor mutations",
                description="Protected Vendor approval",
                requires_approval=True,
                approver_roles=["cro", "risk_manager"],
            )
        )
    else:
        scenario.requires_approval = True
        scenario.approver_roles = ["cro", "risk_manager"]

    writer_role = await _create_role(
        db_session,
        name="w1_p2_vendor_creator",
        permissions=[("vendors", "read"), ("vendors", "write")],
    )
    readonly_role = await _create_role(
        db_session,
        name="w1_p2_vendor_readonly",
        permissions=[("vendors", "read")],
    )
    rm_role = await _create_role(
        db_session,
        name=RoleType.RISK_MANAGER.value,
        permissions=[("approvals", "write"), ("vendors", "read"), ("vendors", "write")],
    )
    promoted_requester = User(
        name="Requester Promoted To Admin",
        email="req-promoted-admin@example.test",
        role_id=writer_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    demoted_requester = User(
        name="Requester Losing Write",
        email="req-losing-write@example.test",
        role_id=writer_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    promoted_owner = User(
        name="Proposed Owner Promoted To Admin",
        email="owner-promoted-admin@example.test",
        role_id=test_user_employee.role_id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    risk_manager = User(
        name="RM Vendor Create Approver",
        email="rm-vendor-create-approver@example.test",
        role_id=rm_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add_all([promoted_requester, demoted_requester, promoted_owner, risk_manager])
    await db_session.commit()

    promoted_requester = await _reload_user(db_session, promoted_requester.id)
    demoted_requester = await _reload_user(db_session, demoted_requester.id)
    cro = await _reload_user(db_session, test_user_cro.id)
    risk_manager = await _reload_user(db_session, risk_manager.id)

    # 1. Queue protected CREATE by requester, then promote requester to Platform Admin before replay.
    async with client_factory(user=promoted_requester) as client:
        req_promo_resp = await client.post(
            "/api/v1/vendors",
            json={
                "name": "Governed Create Requester Promoted",
                "process": "IT",
                "department_id": test_department.id,
                "outsourcing_owner_user_id": test_user_employee.id,
                "replaceability": "not_substitutable",
                "request_reason": "Protected vendor create",
            },
        )
    assert req_promo_resp.status_code == 202, req_promo_resp.text
    req_promo_approval_id = req_promo_resp.json()["approval_id"]

    # 2. Queue protected CREATE with proposed_owner, then promote proposed_owner to Platform Admin before replay.
    async with client_factory(user=cro) as client:
        owner_promo_resp = await client.post(
            "/api/v1/vendors",
            json={
                "name": "Governed Create Owner Promoted",
                "process": "IT",
                "department_id": test_department.id,
                "outsourcing_owner_user_id": promoted_owner.id,
                "replaceability": "not_substitutable",
                "request_reason": "Protected vendor create with future admin owner",
            },
        )
    assert owner_promo_resp.status_code == 202, owner_promo_resp.text
    owner_promo_approval_id = owner_promo_resp.json()["approval_id"]

    # 3. Queue protected CREATE by requester who loses vendors:write before replay.
    async with client_factory(user=demoted_requester) as client:
        req_demote_resp = await client.post(
            "/api/v1/vendors",
            json={
                "name": "Governed Create Requester Demoted",
                "process": "IT",
                "department_id": test_department.id,
                "outsourcing_owner_user_id": test_user_employee.id,
                "replaceability": "not_substitutable",
                "request_reason": "Protected vendor create before permission loss",
            },
        )
    assert req_demote_resp.status_code == 202, req_demote_resp.text
    req_demote_approval_id = req_demote_resp.json()["approval_id"]

    # Apply role changes before approval replay.
    req_row = await db_session.get(User, promoted_requester.id)
    owner_row = await db_session.get(User, promoted_owner.id)
    demote_row = await db_session.get(User, demoted_requester.id)
    assert req_row is not None and owner_row is not None and demote_row is not None
    req_row.role_id = test_user_platform_admin.role_id
    owner_row.role_id = test_user_platform_admin.role_id
    demote_row.role_id = readonly_role.id
    await db_session.commit()

    async with client_factory(user=risk_manager) as client:
        approve_req_promo = await client.post(
            f"/api/v1/approvals/{req_promo_approval_id}/approve",
            json={"resolution_notes": "Attempt replay after requester promoted"},
        )
        approve_owner_promo = await client.post(
            f"/api/v1/approvals/{owner_promo_approval_id}/approve",
            json={"resolution_notes": "Attempt replay after proposed owner promoted"},
        )
        approve_req_demote = await client.post(
            f"/api/v1/approvals/{req_demote_approval_id}/approve",
            json={"resolution_notes": "Attempt replay after requester demoted"},
        )

    assert approve_req_promo.status_code == 200, approve_req_promo.text
    assert approve_req_promo.json()["status"] == "expired"
    assert approve_owner_promo.status_code == 200, approve_owner_promo.text
    assert approve_owner_promo.json()["status"] == "expired"
    assert approve_req_demote.status_code == 200, approve_req_demote.text
    assert approve_req_demote.json()["status"] == "expired"

    db_session.expire_all()
    created_names = set(
        (
            await db_session.execute(
                select(Vendor.name).where(
                    Vendor.name.in_(
                        (
                            "Governed Create Requester Promoted",
                            "Governed Create Owner Promoted",
                            "Governed Create Requester Demoted",
                        )
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    assert created_names == set()


@pytest.mark.asyncio
async def test_c_a2_05_issue_links_reject_archived_and_vendor_unassigned_issue_capability(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    other_dept = Department(name="Issue Link Hidden Dept", code="ILHD", is_active=True)
    dept_role = await _create_role(
        db_session,
        name="w1_p2_issue_linker",
        permissions=[
            ("issues", "read"),
            ("issues", "write"),
            ("risks", "read"),
            ("controls", "read"),
        ],
    )
    db_session.add(other_dept)
    await db_session.flush()

    dept_user = User(
        name="Dept Issue Linker",
        email="dept-issue-linker@example.test",
        role_id=dept_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    no_dept_owner = User(
        name="Owner Without Dept",
        email="owner-without-dept@example.test",
        role_id=test_user_employee.role_id,
        department_id=None,
        access_scope=AccessScope.GLOBAL,
        is_active=True,
    )
    db_session.add_all([dept_user, no_dept_owner])
    await db_session.flush()

    issue = Issue(
        title="Manual Issue For Link Checks",
        description="Checks archived link rejection",
        severity=IssueSeverity.medium.value,
        status=IssueStatus.open.value,
        source_type=IssueSourceType.manual.value,
        department_id=test_department.id,
        created_by_id=test_user_cro.id,
        opened_at=datetime.now(UTC),
    )
    active_risk = _make_risk(
        code="R-P2-IL-ACT",
        name="Active Risk IL",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    archived_risk = _make_risk(
        code="R-P2-IL-ARCH",
        name="Archived Risk IL",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    archived_control = _make_control(
        name="Archived Control IL",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    foreign_archived_risk = _make_risk(
        code="R-P2-IL-FARCH",
        name="Foreign Archived Risk IL",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    foreign_archived_control = _make_control(
        name="Foreign Archived Control IL",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    unassigned_vendor_unresolved = Vendor(
        name="Unassigned Vendor No Owner Dept",
        process="IT",
        department_id=None,
        outsourcing_owner_user_id=no_dept_owner.id,
    )
    unassigned_vendor_owner_dept = Vendor(
        name="Unassigned Vendor With Owner Dept",
        process="IT",
        department_id=None,
        outsourcing_owner_user_id=test_user_employee.id,
    )
    db_session.add_all(
        [
            issue,
            active_risk,
            archived_risk,
            archived_control,
            foreign_archived_risk,
            foreign_archived_control,
            unassigned_vendor_unresolved,
            unassigned_vendor_owner_dept,
        ]
    )
    await db_session.flush()

    archived_exec = ControlExecution(
        control_id=archived_control.id,
        executed_by_id=test_user_cro.id,
        result="failed",
    )
    foreign_archived_exec = ControlExecution(
        control_id=foreign_archived_control.id,
        executed_by_id=test_user_cro.id,
        result="failed",
    )
    archived_kri = KeyRiskIndicator(
        risk_id=active_risk.id,
        metric_name="Archived KRI IL",
        description="Archived",
        current_value=75.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=True,
    )
    kri_on_archived_risk = KeyRiskIndicator(
        risk_id=archived_risk.id,
        metric_name="Active KRI On Archived Risk IL",
        description="Parent risk archived",
        current_value=75.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=False,
    )
    foreign_kri_on_archived_risk = KeyRiskIndicator(
        risk_id=foreign_archived_risk.id,
        metric_name="Foreign KRI On Archived Risk IL",
        description="Unreadable parent risk archived",
        current_value=75.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=False,
    )
    db_session.add_all(
        [
            archived_exec,
            foreign_archived_exec,
            archived_kri,
            kri_on_archived_risk,
            foreign_kri_on_archived_risk,
        ]
    )
    await db_session.commit()
    dept_user = await _reload_user(db_session, dept_user.id)

    # 1. CRO receives 409 for every archived link target (Risk, Control, Execution, KRI, KRI on archived Risk).
    async with client_factory(user=test_user_cro) as client:
        for payload in (
            {"risk_id": archived_risk.id},
            {"control_id": archived_control.id},
            {"execution_id": archived_exec.id},
            {"kri_id": archived_kri.id},
            {"kri_id": kri_on_archived_risk.id},
        ):
            resp = await client.post(f"/api/v1/issues/{issue.id}/links", json=payload)
            assert resp.status_code == 409, f"{payload}: {resp.status_code} {resp.text}"

        # 2. Vendor can_create_issue matches POST /issues/contextual for unassigned vendors.
        unresolved_detail = await client.get(f"/api/v1/vendors/{unassigned_vendor_unresolved.id}")
        assert unresolved_detail.status_code == 200, unresolved_detail.text
        assert unresolved_detail.json()["capabilities"]["can_create_issue"] is False
        unresolved_ctx = await client.post(
            "/api/v1/issues/contextual",
            json={
                "entity_type": "vendor",
                "entity_id": unassigned_vendor_unresolved.id,
                "title": "Should fail unresolved vendor",
                "severity": "medium",
            },
        )
        assert unresolved_ctx.status_code == 409, unresolved_ctx.text

        fallback_detail = await client.get(f"/api/v1/vendors/{unassigned_vendor_owner_dept.id}")
        assert fallback_detail.status_code == 200, fallback_detail.text
        assert fallback_detail.json()["capabilities"]["can_create_issue"] is True
        fallback_ctx = await client.post(
            "/api/v1/issues/contextual",
            json={
                "entity_type": "vendor",
                "entity_id": unassigned_vendor_owner_dept.id,
                "title": "Should succeed via owner dept",
                "severity": "medium",
            },
        )
        assert fallback_ctx.status_code == 201, fallback_ctx.text

    # 3. Dept-scoped user probing unreadable archived foreign entities receives 404 (404-before-409).
    async with client_factory(user=dept_user) as client:
        for payload in (
            {"risk_id": foreign_archived_risk.id},
            {"control_id": foreign_archived_control.id},
            {"execution_id": foreign_archived_exec.id},
            {"kri_id": foreign_kri_on_archived_risk.id},
        ):
            probe = await client.post(f"/api/v1/issues/{issue.id}/links", json=payload)
            assert probe.status_code == 404, f"{payload}: {probe.status_code} {probe.text}"


@pytest.mark.asyncio
async def test_c_a2_12_vendor_linked_kris_rejects_active_kri_on_archived_parent_risk(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = Department(name="Vendor KRI Archived Risk Foreign", code="VKAF", is_active=True)
    dept_role = await _create_role(
        db_session,
        name="w1_p2_vendor_kri_linker",
        permissions=[("vendors", "read"), ("vendors", "write"), ("risks", "read")],
    )
    db_session.add(other_dept)
    await db_session.flush()

    dept_user = User(
        name="Dept Vendor KRI Linker",
        email="dept-vendor-kri-linker@example.test",
        role_id=dept_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
        is_active=True,
    )
    vendor = Vendor(
        name="Vendor KRI Archived Parent Guard",
        process="IT",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    archived_risk = _make_risk(
        code="R-P2-VK-ARCH",
        name="Archived Risk For Vendor KRI",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    foreign_archived_risk = _make_risk(
        code="R-P2-VK-FARCH",
        name="Foreign Archived Risk For Vendor KRI",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    db_session.add_all([dept_user, vendor, archived_risk, foreign_archived_risk])
    await db_session.flush()

    active_kri_on_archived_risk = KeyRiskIndicator(
        risk_id=archived_risk.id,
        metric_name="Active KRI On Archived Risk For Vendor",
        description="Parent risk is archived",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=False,
    )
    foreign_active_kri_on_archived_risk = KeyRiskIndicator(
        risk_id=foreign_archived_risk.id,
        metric_name="Foreign Active KRI On Archived Risk",
        description="Unreadable parent risk is archived",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=50.0,
        unit="%",
        is_archived=False,
    )
    db_session.add_all([active_kri_on_archived_risk, foreign_active_kri_on_archived_risk])
    await db_session.commit()
    dept_user = await _reload_user(db_session, dept_user.id)

    async with client_factory(user=test_user_cro) as client:
        resp = await client.post(
            f"/api/v1/vendors/{vendor.id}/linked-kris",
            json={"kri_id": active_kri_on_archived_risk.id},
        )
    assert resp.status_code == 409, resp.text
    assert "archived risk" in resp.json()["detail"].lower()

    # Preserves 404-before-409 anti-enumeration when caller cannot read the KRI.
    async with client_factory(user=dept_user) as client:
        probe = await client.post(
            f"/api/v1/vendors/{vendor.id}/linked-kris",
            json={"kri_id": foreign_active_kri_on_archived_risk.id},
        )
    assert probe.status_code == 404, probe.text


