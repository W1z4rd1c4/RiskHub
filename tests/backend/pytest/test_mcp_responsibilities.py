"""Orphaned responsibilities keep web visibility, approval locks and role separation."""

import pytest
from sqlalchemy import func, select

from app.models import ApprovalRequest, Department, OrphanedItem
from app.models.scheduler_job_run import SchedulerJobRun
from tests.backend.pytest import mcp_support, test_mcp_administration
from tests.backend.pytest.factories import create_test_risk
from tests.backend.pytest.mcp_support import Authorization, enrolled
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import approval, execute, prepare
from tests.backend.pytest.test_mcp_reads import read
from tests.backend.pytest.test_orphan_accountability_reassignment import (
    _accountability_scenario,
    _orphan_reassignment_case,
)

pytestmark = pytest.mark.asyncio
deployment = mcp_support.deployment
principals = test_mcp_administration.principals


@pytest.mark.parametrize("admin", [True, False])
async def test_manual_scan_and_separate_mapping_resolution(
    client_factory, deployment, db_session, principals, test_user_risk_manager, admin, seed_risk_types
):
    cro, platform, employee = principals["cro"], principals["platform"], principals["employee"]
    uncat = Department(name="Uncategorised", code="UNCAT")
    db_session.add(uncat)
    await db_session.commit()
    risk = await create_test_risk(
        db_session,
        department_id=uncat.id,
        owner_id=employee.user.id,
        risk_id_code="UNCAT-AGENT",
        name="Unassigned example",
    )
    async with client_factory(settings=deployment.settings) as client:
        business, operations, limited = await cro.link(client), await platform.link(client), await employee.link(client)
        job = action("orphaned_items.scan_orphaned_items")
        assert (await prepare(client, platform, operations, job))["state"] == "blocked"
        assert (await prepare(client, employee, limited, job))["state"] == "blocked"
        assert (await prepare(client, cro, business, job))["state"] == "waiting"
        assert not await db_session.scalar(select(SchedulerJobRun))
        assert not await db_session.scalar(select(OrphanedItem))
        scan, _ = await apply_once(client, cro, business, job)
        assert risk.name in scan["changes"]["flagged"]["after"]
        assert await db_session.scalar(select(func.count()).select_from(SchedulerJobRun)) == 1
        orphan = await db_session.scalar(select(OrphanedItem).where(OrphanedItem.item_id == risk.id))
        assert orphan and orphan.status == "pending"
        for name in ("list_orphaned_items", "get_orphaned_items_overview", "get_orphan_stats", "get_orphan_detail"):
            params = {"orphan_id": orphan.id} if name == "get_orphan_detail" else {}
            result = await read(client, cro, business, "orphaned_items." + name, params)
            assert not result["isError"]
            assert (await read(client, platform, operations, "orphaned_items." + name, params))["isError"]
        changes = {"new_owner_id": test_user_risk_manager.id, "department_id": test_user_risk_manager.department_id}
        resolve = action("orphaned_items.resolve_orphan", changes, orphan_id=orphan.id)
        mapping = action("admin.fix_orphan_mappings", {"resolutions": [dict(changes, orphan_id=orphan.id)]})
        assert (await prepare(client, platform, operations, resolve))["state"] == "blocked"
        assert (await prepare(client, cro, business, mapping))["state"] == "blocked"
        if admin:
            preview, _ = await apply_once(client, platform, operations, mapping)
            assert risk.name not in str(preview)
        else:
            preview, _ = await apply_once(client, cro, business, resolve)
            assert preview["target"] == risk.name
        assert test_user_risk_manager.name in str(preview["changes"])
        await db_session.refresh(risk)
        await db_session.refresh(orphan)
        assert risk.owner_id == test_user_risk_manager.id
        assert risk.department_id == test_user_risk_manager.department_id
        assert orphan.status == "resolved"
        assert (await prepare(client, cro, business, resolve))["state"] == "blocked"


@pytest.mark.parametrize("decision", ["approve", "reject", "stale"])
async def test_accountable_reassignment_waits_for_an_independent_decision(
    client_factory, deployment, db_session, principals, test_user_risk_manager, test_department, decision
):
    cro, platform = principals["cro"], principals["platform"]
    previous = principals["employee"].user
    await _accountability_scenario(db_session)
    process, orphan, replacement, _ = await _orphan_reassignment_case(
        db_session,
        item_type="process",
        test_department=test_department,
        test_user_cro=cro.user,
        test_user_employee=previous,
        test_user_risk_manager=test_user_risk_manager,
    )
    reviewer = Authorization(deployment, await enrolled(db_session, test_user_risk_manager))
    fields = {
        "new_owner_id": replacement,
        "department_id": test_department.id,
        "request_reason": "Restore independent ownership",
    }
    step = action("orphaned_items.resolve_orphan", fields, orphan_id=orphan.id)
    mapping = action(
        "admin.fix_orphan_mappings", {"resolutions": [{"orphan_id": orphan.id, "new_owner_id": replacement}]}
    )
    async with client_factory(settings=deployment.settings) as client:
        access, second, admin = await cro.link(client), await reviewer.link(client), await platform.link(client)
        assert (await prepare(client, platform, admin, mapping))["state"] == "blocked"
        assert (await prepare(client, platform, admin, step))["state"] == "blocked"
        if decision == "stale":
            preview = await prepare(client, cro, access, step)
            assert preview["state"] == "waiting"
            test_user_risk_manager.is_active = False
            await db_session.commit()
            stale = await execute(client, cro, access, preview, confirmed=True)
            assert stale["structuredContent"]["state"] == "stale"
            assert not await db_session.scalar(select(ApprovalRequest))
        else:
            preview, _ = await apply_once(client, cro, access, step, outcome="pending")
            assert reviewer.user.name in preview["changes"]["new_owner"]["after"]
            assert preview["changes"]["department"]["after"] == test_department.name
            request = await db_session.scalar(select(ApprovalRequest))
            assert request and request.status.value == "PENDING"
            await db_session.refresh(orphan)
            await db_session.refresh(process)
            assert orphan.status == "pending" and process.process_owner_user_id == previous.id
            assert orphan.new_owner_id is None
            change = approval(decision, request.id, resolution_notes="Evidence independently reviewed")
            assert (await prepare(client, cro, access, change))["state"] == "blocked"
            await apply_once(
                client, reviewer, second, change, outcome="approved" if decision == "approve" else "rejected"
            )
        await db_session.refresh(orphan)
        await db_session.refresh(process)
        assert process.process_owner_user_id == (replacement if decision == "approve" else previous.id)
        assert orphan.status == ("resolved" if decision == "approve" else "pending")
