from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Control, ControlExecution, Department, KeyRiskIndicator, Risk, Role, User, Vendor

from .issues_api_helpers import _create_department_scoped_user, _create_global_user, _grant

pytest_plugins = ("tests.backend.pytest.api.v1.issues_api_support",)


@pytest.mark.asyncio
async def test_issue_link_requires_exactly_one_target(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_department: Department,
    test_user: User,
):
    risk = Risk(
        risk_id_code="ISS-R-002",
        name="Issue link risk",
        process="Finance",
        description="Risk for multi-link validation",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    control = Control(
        name="Issue link control",
        description="Control for multi-link validation",
        department_id=test_department.id,
        control_owner_id=test_user.id,
        status="active",
    )
    db_session.add_all([risk, control])
    await db_session.commit()

    create_resp = await auth_client.post(
        "/api/v1/issues",
        json={
            "title": "Validation test issue",
            "description": "Testing link payload validation",
            "severity": "medium",
            "source_type": "manual",
            "department_id": test_department.id,
        },
    )
    assert create_resp.status_code == 201
    issue_id = create_resp.json()["id"]

    invalid_resp = await auth_client.post(
        f"/api/v1/issues/{issue_id}/links",
        json={"risk_id": risk.id, "control_id": control.id},
    )
    assert invalid_resp.status_code == 422


@pytest.mark.asyncio
async def test_update_issue_rejects_department_move_when_links_cross_departments(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_department: Department,
    test_user: User,
    second_department: Department,
):
    linked_risk = Risk(
        risk_id_code="ISS-R-DEP-MOVE",
        name="Linked risk for department move",
        process="Operations",
        description="Risk used to test department move guard",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    db_session.add(linked_risk)
    await db_session.commit()

    create_resp = await auth_client.post(
        "/api/v1/issues",
        json={
            "title": "Department move guard issue",
            "severity": "medium",
            "source_type": "manual",
            "department_id": test_department.id,
        },
    )
    assert create_resp.status_code == 201
    issue_id = create_resp.json()["id"]

    link_resp = await auth_client.post(f"/api/v1/issues/{issue_id}/links", json={"risk_id": linked_risk.id})
    assert link_resp.status_code == 201

    move_resp = await auth_client.patch(
        f"/api/v1/issues/{issue_id}",
        json={"department_id": second_department.id},
    )
    assert move_resp.status_code == 409
    assert "relink/unlink" in move_resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_contextual_issue_create_supports_all_entity_types(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_department: Department,
    test_user: User,
):
    risk = Risk(
        risk_id_code="ISS-CONTEXT-RISK-001",
        name="Context Source Risk",
        process="Operations",
        description="Risk source for contextual issue creation",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=3,
        gross_impact=3,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    control = Control(
        name="Context Source Control",
        description="Control source for contextual issue creation",
        department_id=test_department.id,
        control_owner_id=test_user.id,
        status="active",
    )
    db_session.add_all([risk, control])
    await db_session.flush()

    execution = ControlExecution(
        control_id=control.id,
        executed_by_id=test_user.id,
        result="failed",
        findings="Execution issue findings",
    )
    db_session.add(execution)
    await db_session.flush()

    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Contextual KRI",
        description="Contextual KRI source",
        current_value=95.0,
        lower_limit=10.0,
        upper_limit=80.0,
        unit="%",
    )
    vendor = Vendor(
        name="Context Source Vendor",
        process="Procurement",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user.id,
        vendor_type="ict",
        status="active",
    )
    db_session.add_all([kri, vendor])
    await db_session.commit()

    cases = [
        ("risk", risk.id, "manual", None, "risk"),
        ("control", control.id, "manual", None, "control"),
        ("execution", execution.id, "control_execution", execution.id, "execution"),
        ("kri", kri.id, "kri_breach", kri.id, "kri"),
        ("vendor", vendor.id, "manual", None, "vendor"),
    ]

    for entity_type, entity_id, expected_source, expected_source_id, expected_link_type in cases:
        response = await auth_client.post(
            "/api/v1/issues/contextual",
            json={
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": f"Contextual issue {entity_type}",
                "description": "Contextual create test",
                "severity": "high",
                "due_at": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
            },
        )
        assert response.status_code == 201
        payload = response.json()
        assert payload["source_type"] == expected_source
        assert payload["source_id"] == expected_source_id
        assert payload["source_link"] is not None
        assert payload["department_id"] == test_department.id
        assert payload["links"]
        assert payload["links"][0]["linked_entity_type"] == expected_link_type
        assert payload["source_link"]["linked_entity_type"] == expected_link_type
        link_id_field = f"{expected_link_type}_id"
        assert payload["source_link"][link_id_field] == entity_id


@pytest.mark.asyncio
async def test_contextual_vendor_fallback_uses_owner_department(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_department: Department,
    test_role_employee: Role,
):
    vendor_owner = await _create_department_scoped_user(
        db_session,
        email="context.vendor.owner@test.com",
        name="Context Vendor Owner",
        department_id=test_department.id,
        role_id=test_role_employee.id,
    )
    vendor = Vendor(
        name="Fallback Vendor",
        process="Finance",
        department_id=None,
        outsourcing_owner_user_id=vendor_owner.id,
        vendor_type="outsourcing",
        status="active",
    )
    db_session.add(vendor)
    await db_session.commit()

    response = await auth_client.post(
        "/api/v1/issues/contextual",
        json={
            "entity_type": "vendor",
            "entity_id": vendor.id,
            "title": "Vendor fallback issue",
            "severity": "medium",
        },
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["department_id"] == test_department.id
    assert payload["department_name"] == test_department.name
    assert payload["links"][0]["linked_entity_type"] == "vendor"


@pytest.mark.asyncio
async def test_contextual_vendor_create_fails_when_department_unresolved(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_role_employee: Role,
):
    owner_without_department = await _create_global_user(
        db_session,
        email="context.vendor.owner.nodept@test.com",
        name="No Department Owner",
        department_id=None,
        role_id=test_role_employee.id,
    )
    vendor = Vendor(
        name="Unresolved Vendor",
        process="Operations",
        department_id=None,
        outsourcing_owner_user_id=owner_without_department.id,
        vendor_type="ict",
        status="active",
    )
    db_session.add(vendor)
    await db_session.commit()

    response = await auth_client.post(
        "/api/v1/issues/contextual",
        json={
            "entity_type": "vendor",
            "entity_id": vendor.id,
            "title": "Should fail vendor context",
            "severity": "medium",
        },
    )
    assert response.status_code == 409
    assert "owner department" in response.json()["detail"].lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("entity_type", ["risk", "control", "execution", "kri"])
async def test_contextual_create_fails_when_source_department_unresolved(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_user: User,
    entity_type: str,
):
    risk = Risk(
        risk_id_code=f"ISS-CTX-NODEPT-{entity_type}",
        name="Department-less context risk",
        process="Operations",
        description="Risk without a department",
        category="Operational",
        department_id=None,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    control = Control(
        name="Department-less context control",
        description="Control without a department",
        department_id=None,
        control_owner_id=test_user.id,
        status="active",
    )
    db_session.add_all([risk, control])
    await db_session.flush()
    execution = ControlExecution(
        control_id=control.id,
        executed_by_id=test_user.id,
        result="failed",
        findings="Execution of a department-less control",
    )
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Department-less context KRI",
        description="KRI whose risk has no department",
        current_value=95.0,
        lower_limit=10.0,
        upper_limit=80.0,
        unit="%",
    )
    db_session.add_all([execution, kri])
    await db_session.commit()
    entity_ids = {"risk": risk.id, "control": control.id, "execution": execution.id, "kri": kri.id}

    response = await auth_client.post(
        "/api/v1/issues/contextual",
        json={
            "entity_type": entity_type,
            "entity_id": entity_ids[entity_type],
            "title": "Should fail without a source department",
            "severity": "medium",
        },
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "issue_source_department_missing"
    assert "department" in detail["message"].lower()


@pytest.mark.asyncio
async def test_contextual_create_returns_404_for_out_of_scope_source(
    db_session: AsyncSession,
    client_employee: AsyncClient,
    test_role_employee: Role,
    second_department: Department,
):
    second_department_id = second_department.id
    await _grant(db_session, test_role_employee, "issues", "write")

    hidden_risk = Risk(
        risk_id_code="ISS-CONTEXT-HIDDEN",
        name="Hidden Context Risk",
        process="Operations",
        description="Out-of-scope context risk",
        category="Operational",
        department_id=second_department_id,
        owner_id=None,
        risk_type="operational",
        gross_probability=3,
        gross_impact=3,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    db_session.add(hidden_risk)
    await db_session.commit()

    response = await client_employee.post(
        "/api/v1/issues/contextual",
        json={
            "entity_type": "risk",
            "entity_id": hidden_risk.id,
            "title": "Out of scope issue",
            "severity": "high",
        },
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_issue_link_exactly_one_target_includes_vendor_dimension(
    db_session: AsyncSession,
    auth_client: AsyncClient,
    test_department: Department,
    test_user: User,
):
    risk = Risk(
        risk_id_code="ISS-LINK-VENDOR-001",
        name="Vendor Dimension Risk",
        process="Finance",
        description="Risk for vendor-link validation",
        category="Operational",
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    vendor = Vendor(
        name="Vendor Dimension Source",
        process="Finance",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user.id,
        vendor_type="ict",
        status="active",
    )
    db_session.add_all([risk, vendor])
    await db_session.commit()

    issue_resp = await auth_client.post(
        "/api/v1/issues",
        json={
            "title": "Vendor dimension validation issue",
            "severity": "medium",
            "source_type": "manual",
            "department_id": test_department.id,
        },
    )
    assert issue_resp.status_code == 201
    issue_id = issue_resp.json()["id"]

    invalid_resp = await auth_client.post(
        f"/api/v1/issues/{issue_id}/links",
        json={"risk_id": risk.id, "vendor_id": vendor.id},
    )
    assert invalid_resp.status_code == 422


@pytest.mark.asyncio
async def test_contextual_create_blocks_foreign_kri_reporting_and_vendor_owners_but_allows_risk_and_control_owners(
    db_session: AsyncSession,
    client_employee: AsyncClient,
    test_user_employee: User,
    test_role_employee: Role,
    second_department: Department,
):
    second_department_id = second_department.id
    employee_user_id = test_user_employee.id
    for resource, action in (
        ("issues", "read"),
        ("issues", "write"),
        ("risks", "read"),
        ("controls", "read"),
        ("vendors", "read"),
    ):
        await _grant(db_session, test_role_employee, resource, action)
        await db_session.refresh(test_role_employee)

    # 1. Read-only KRI reporting owner on a foreign risk/KRI -> must be blocked (403)
    foreign_kri_risk = Risk(
        risk_id_code="CTX-FOREIGN-KRI-RO",
        name="Foreign Risk For Reporting Owner Only",
        process="Operations",
        description="Employee only has KRI reporting-owner read visibility",
        category="Operational",
        department_id=second_department_id,
        owner_id=None,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    # 2. Cross-department direct Risk Owner -> must be allowed (201)
    owned_foreign_risk = Risk(
        risk_id_code="CTX-FOREIGN-RISK-OWNER",
        name="Foreign Risk Owned By Employee",
        process="Operations",
        description="Employee directly owns this foreign risk",
        category="Operational",
        department_id=second_department_id,
        owner_id=employee_user_id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    # 3. Cross-department direct Control Owner -> must be allowed (201)
    owned_foreign_control = Control(
        name="Foreign Control Owned By Employee",
        description="Employee directly owns this foreign control",
        department_id=second_department_id,
        control_owner_id=employee_user_id,
        status="active",
    )
    # 4. Cross-department Vendor outsourcing owner only -> must be blocked (403)
    foreign_vendor = Vendor(
        name="Foreign Vendor Owned By Employee",
        process="Procurement",
        department_id=second_department_id,
        outsourcing_owner_user_id=employee_user_id,
        vendor_type="ict",
        status="active",
    )
    db_session.add_all([foreign_kri_risk, owned_foreign_risk, owned_foreign_control, foreign_vendor])
    await db_session.flush()

    reporting_only_kri = KeyRiskIndicator(
        risk_id=foreign_kri_risk.id,
        metric_name="Foreign Reporting-Only KRI",
        description="Reporting-owner-only KRI in foreign department",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        reporting_owner_id=employee_user_id,
    )
    owned_risk_kri = KeyRiskIndicator(
        risk_id=owned_foreign_risk.id,
        metric_name="Owned Foreign Risk KRI",
        description="KRI under employee-owned foreign risk",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
    )
    owned_control_execution = ControlExecution(
        control_id=owned_foreign_control.id,
        executed_by_id=employee_user_id,
        result="failed",
        findings="Execution under employee-owned foreign control",
    )
    db_session.add_all([reporting_only_kri, owned_risk_kri, owned_control_execution])
    await db_session.commit()

    # Blocked foreign-department contextual creates
    for entity_type, entity_id in (
        ("kri", reporting_only_kri.id),
        ("risk", foreign_kri_risk.id),
        ("vendor", foreign_vendor.id),
    ):
        denied = await client_employee.post(
            "/api/v1/issues/contextual",
            json={
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": f"Blocked foreign {entity_type} contextual issue",
                "severity": "high",
            },
        )
        assert denied.status_code == 403, (
            f"Expected 403 for foreign {entity_type}, got {denied.status_code}: {denied.text}"
        )

    # Allowed cross-department Risk Owner and Control Owner contextual creates
    for entity_type, entity_id in (
        ("risk", owned_foreign_risk.id),
        ("kri", owned_risk_kri.id),
        ("control", owned_foreign_control.id),
        ("execution", owned_control_execution.id),
    ):
        allowed = await client_employee.post(
            "/api/v1/issues/contextual",
            json={
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": f"Allowed cross-dept {entity_type} contextual issue",
                "severity": "medium",
            },
        )
        assert allowed.status_code == 201, (
            f"Expected 201 for owned {entity_type}, got {allowed.status_code}: {allowed.text}"
        )
        assert allowed.json()["department_id"] == second_department_id
        assert allowed.json()["capabilities"]["can_update"] is True

    # Capability parity: Risk detail and list must report can_create_issue=False for
    # read-only cross-department KRI reporting owners, and True for risk / linked control owners.
    from app.models import ControlRiskLink

    control_linked_foreign_risk = Risk(
        risk_id_code="CTX-FOREIGN-CTRL-RISK",
        name="Foreign Risk Linked To Owned Control",
        process="Operations",
        description="Employee owns a control linked to this foreign risk",
        category="Operational",
        department_id=second_department_id,
        owner_id=None,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    db_session.add(control_linked_foreign_risk)
    await db_session.flush()
    db_session.add(
        ControlRiskLink(
            risk_id=control_linked_foreign_risk.id,
            control_id=owned_foreign_control.id,
        )
    )
    await db_session.commit()

    kri_only_detail = await client_employee.get(f"/api/v1/risks/{foreign_kri_risk.id}")
    owned_risk_detail = await client_employee.get(f"/api/v1/risks/{owned_foreign_risk.id}")
    ctrl_linked_detail = await client_employee.get(f"/api/v1/risks/{control_linked_foreign_risk.id}")
    risk_list = await client_employee.get("/api/v1/risks")

    assert kri_only_detail.status_code == 200
    assert owned_risk_detail.status_code == 200
    assert ctrl_linked_detail.status_code == 200
    assert risk_list.status_code == 200

    assert kri_only_detail.json()["capabilities"]["can_create_issue"] is False
    assert owned_risk_detail.json()["capabilities"]["can_create_issue"] is True
    assert ctrl_linked_detail.json()["capabilities"]["can_create_issue"] is True

    list_by_id = {item["id"]: item["capabilities"]["can_create_issue"] for item in risk_list.json()["items"]}
    assert list_by_id[foreign_kri_risk.id] is False
    assert list_by_id[owned_foreign_risk.id] is True
    assert list_by_id[control_linked_foreign_risk.id] is True


@pytest.mark.asyncio
async def test_can_create_issue_capabilities_align_with_contextual_issue_create(
    db_session: AsyncSession,
    client_factory,
    test_department: Department,
    second_department: Department,
    test_user: User,
    test_user_employee: User,
    test_role_employee: Role,
):
    from sqlalchemy import select

    from app.core.user_query_options import user_selectinload_options
    from app.services._authorization_capabilities.vendors import vendor_capabilities

    second_department_id = second_department.id
    test_department_id = test_department.id
    admin_user_id = test_user.id
    employee_user_id = test_user_employee.id
    for resource, action in (
        ("issues", "read"),
        ("issues", "write"),
        ("risks", "read"),
        ("controls", "read"),
        ("vendors", "read"),
    ):
        await _grant(db_session, test_role_employee, resource, action)
        await db_session.refresh(test_role_employee)

    owner_without_department = await _create_global_user(
        db_session,
        email="cap.vendor.nodept@test.com",
        name="Capability No Dept Owner",
        department_id=None,
        role_id=test_role_employee.id,
    )
    owner_with_department = await _create_department_scoped_user(
        db_session,
        email="cap.vendor.withdept@test.com",
        name="Capability With Dept Owner",
        department_id=test_department_id,
        role_id=test_role_employee.id,
    )

    foreign_kri_risk = Risk(
        risk_id_code="CAP-FOREIGN-KRI-RO",
        name="Foreign Risk For KRI Capability",
        process="Operations",
        description="Reporting-owner-only risk",
        category="Operational",
        department_id=second_department_id,
        owner_id=None,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    owned_foreign_risk = Risk(
        risk_id_code="CAP-FOREIGN-RISK-OWNER",
        name="Owned Foreign Risk For KRI Capability",
        process="Operations",
        description="Cross-dept owned risk",
        category="Operational",
        department_id=second_department_id,
        owner_id=employee_user_id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    unassigned_risk = Risk(
        risk_id_code="CAP-NODEPT-RISK",
        name="Unassigned Department Risk",
        process="Operations",
        description="No department",
        category="Operational",
        department_id=None,
        owner_id=admin_user_id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status="active",
    )
    unassigned_control = Control(
        name="Unassigned Department Control",
        description="No department",
        department_id=None,
        control_owner_id=admin_user_id,
        status="active",
    )
    foreign_vendor = Vendor(
        name="Foreign Cross-Dept Vendor",
        process="Procurement",
        department_id=second_department_id,
        outsourcing_owner_user_id=employee_user_id,
        vendor_type="ict",
        status="active",
    )
    in_dept_vendor = Vendor(
        name="Same-Dept Vendor",
        process="Procurement",
        department_id=test_department_id,
        outsourcing_owner_user_id=employee_user_id,
        vendor_type="ict",
        status="active",
    )
    unassigned_vendor = Vendor(
        name="Unassigned Unresolved Vendor",
        process="Procurement",
        department_id=None,
        outsourcing_owner_user_id=owner_without_department.id,
        vendor_type="ict",
        status="active",
    )
    fallback_dept_vendor = Vendor(
        name="Unassigned Fallback-Dept Vendor",
        process="Procurement",
        department_id=None,
        outsourcing_owner_user_id=owner_with_department.id,
        vendor_type="ict",
        status="active",
    )
    db_session.add_all(
        [
            foreign_kri_risk,
            owned_foreign_risk,
            unassigned_risk,
            unassigned_control,
            foreign_vendor,
            in_dept_vendor,
            unassigned_vendor,
            fallback_dept_vendor,
        ]
    )
    await db_session.flush()

    reporting_only_kri = KeyRiskIndicator(
        risk_id=foreign_kri_risk.id,
        metric_name="Cap Reporting-Only KRI",
        description="Reporting-owner-only KRI",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        reporting_owner_id=employee_user_id,
    )
    owned_risk_kri = KeyRiskIndicator(
        risk_id=owned_foreign_risk.id,
        metric_name="Cap Owned Risk KRI",
        description="KRI under employee-owned foreign risk",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
    )
    unassigned_kri = KeyRiskIndicator(
        risk_id=unassigned_risk.id,
        metric_name="Cap Unassigned Risk KRI",
        description="KRI under department-less risk",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
    )
    db_session.add_all([reporting_only_kri, owned_risk_kri, unassigned_kri])
    await db_session.commit()

    reporting_only_kri_id = reporting_only_kri.id
    owned_risk_kri_id = owned_risk_kri.id
    foreign_vendor_id = foreign_vendor.id
    in_dept_vendor_id = in_dept_vendor.id
    unassigned_risk_id = unassigned_risk.id
    unassigned_kri_id = unassigned_kri.id
    unassigned_control_id = unassigned_control.id
    unassigned_vendor_id = unassigned_vendor.id
    fallback_vendor_id = fallback_dept_vendor.id

    loaded_employee = (
        await db_session.execute(
            select(User).options(*user_selectinload_options()).where(User.id == employee_user_id)
        )
    ).scalar_one()
    loaded_admin = (
        await db_session.execute(
            select(User).options(*user_selectinload_options()).where(User.id == admin_user_id)
        )
    ).scalar_one()

    async with client_factory(user=loaded_employee) as employee_client:
        # KRI reporting owner on foreign-department Risk -> can_create_issue=False
        ro_kri_detail = await employee_client.get(f"/api/v1/kris/{reporting_only_kri_id}")
        assert ro_kri_detail.status_code == 200, ro_kri_detail.text
        assert ro_kri_detail.json()["capabilities"]["can_create_issue"] is False

        # Cross-department Risk Owner KRI -> can_create_issue=True
        owned_kri_detail = await employee_client.get(f"/api/v1/kris/{owned_risk_kri_id}")
        assert owned_kri_detail.status_code == 200, owned_kri_detail.text
        assert owned_kri_detail.json()["capabilities"]["can_create_issue"] is True

        # Cross-department Vendor outsourcing owner -> can_create_issue=False
        foreign_vendor_detail = await employee_client.get(f"/api/v1/vendors/{foreign_vendor_id}")
        assert foreign_vendor_detail.status_code == 200, foreign_vendor_detail.text
        assert foreign_vendor_detail.json()["capabilities"]["can_create_issue"] is False

        # Same-department Vendor -> can_create_issue=True
        in_dept_vendor_detail = await employee_client.get(f"/api/v1/vendors/{in_dept_vendor_id}")
        assert in_dept_vendor_detail.status_code == 200, in_dept_vendor_detail.text
        assert in_dept_vendor_detail.json()["capabilities"]["can_create_issue"] is True

    async with client_factory(user=loaded_admin) as admin_client:
        # Unassigned (department_id is None) Risk / KRI / Control / Vendor -> can_create_issue=False
        unassigned_risk_detail = await admin_client.get(f"/api/v1/risks/{unassigned_risk_id}")
        unassigned_kri_detail = await admin_client.get(f"/api/v1/kris/{unassigned_kri_id}")
        unassigned_control_detail = await admin_client.get(f"/api/v1/controls/{unassigned_control_id}")
        unassigned_vendor_detail = await admin_client.get(f"/api/v1/vendors/{unassigned_vendor_id}")
        fallback_vendor_detail = await admin_client.get(f"/api/v1/vendors/{fallback_vendor_id}")

        assert unassigned_risk_detail.status_code == 200
        assert unassigned_kri_detail.status_code == 200
        assert unassigned_control_detail.status_code == 200
        assert unassigned_vendor_detail.status_code == 200
        assert fallback_vendor_detail.status_code == 200

        assert unassigned_risk_detail.json()["capabilities"]["can_create_issue"] is False
        assert unassigned_kri_detail.json()["capabilities"]["can_create_issue"] is False
        assert unassigned_control_detail.json()["capabilities"]["can_create_issue"] is False
        assert unassigned_vendor_detail.json()["capabilities"]["can_create_issue"] is False
        assert fallback_vendor_detail.json()["capabilities"]["can_create_issue"] is True

    # Calling vendor_capabilities with an unloaded outsourcing_owner must not trigger async lazy load.
    from sqlalchemy import inspect as sa_inspect

    db_session.expire_all()
    loaded_admin = (
        await db_session.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True, include_manager=False))
            .where(User.id == admin_user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    bare_vendor = (await db_session.execute(select(Vendor).where(Vendor.id == fallback_vendor_id))).scalar_one()
    assert "outsourcing_owner" in sa_inspect(bare_vendor).unloaded
    bare_caps = vendor_capabilities(loaded_admin, bare_vendor)
    assert bare_caps.can_create_issue is False

