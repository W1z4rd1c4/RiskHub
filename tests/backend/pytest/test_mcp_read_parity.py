"""Compare the business read catalog over the public API with both signed test surfaces."""

import re
from datetime import date

import pytest
from sqlalchemy import select

from app.core.datetime_utils import utc_now
from app.integrations.mcp.catalog import operations
from app.models import ApprovalRequest, ControlExecution, Department, Issue, OrphanedItem, RiskQuestionnaire
from app.models.global_config import GlobalConfig
from tests.backend.pytest import mcp_support, test_mcp_administration, test_mcp_registers
from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk
from tests.backend.pytest.test_mcp_reads import read

pytestmark = pytest.mark.asyncio
deployment = mcp_support.deployment
principals = test_mcp_administration.principals
ciso = test_mcp_registers.ciso


async def seed(client, db, principals, ciso, requester):
    owner = principals["cro"]
    worker = principals["employee"].user
    scope = {"department_id": worker.department_id, "owner_id": worker.id}
    risk = await create_test_risk(db, **scope, risk_id_code="R-SCOPE", name="Example exposure")
    control = await create_test_control(db, **scope)
    indicator = await create_test_kri(db, risk_id=risk.id, overrides={"frequency": "monthly"})
    key = "kri_reminder_days_before"
    if not await db.scalar(select(GlobalConfig).where(GlobalConfig.key == key)):
        db.add(GlobalConfig(key=key, value="3", value_type="int", category="kri", display_name="Reminder"))
        await db.commit()
    unassigned = Department(name="Unassigned example", code="UNCAT")
    db.add(unassigned)
    await db.commit()
    orphan = await create_test_risk(
        db, department_id=unassigned.id, owner_id=worker.id, risk_id_code="R-OPEN", name="Needs review"
    )
    pending = await create_test_risk(
        db, department_id=requester.user.department_id, owner_id=requester.user.id, risk_id_code="R-REVIEW"
    )
    for path, author, fields in (
        ("/executions", owner, {"result": "passed", "control_id": control.id, "evidence_reference": "Example"}),
        (
            "/issues",
            owner,
            {
                "title": "Outstanding finding",
                "source_type": "manual",
                "severity": "high",
                "department_id": worker.department_id,
            },
        ),
        (f"/risks/{risk.id}/questionnaires/send", owner, None),
        ("/orphaned-items/scan", owner, None),
        ("/approvals", requester, {"resource_type": "risk", "resource_id": pending.id, "reason": "Retired"}),
    ):
        result = await client.post("/api/v1" + path, headers=author.headers, json=fields)
        assert result.is_success, (path, result.status_code)
    identifiers = {
        "risk_id": risk.id,
        "department_id": worker.department_id,
        "control_id": control.id,
        "kri_id": indicator.id,
        "category": "kri",
        "key": key,
        "approval_id": await db.scalar(select(ApprovalRequest.id).where(ApprovalRequest.resource_id == pending.id)),
        "questionnaire_id": await db.scalar(select(RiskQuestionnaire.id)),
        "id": await db.scalar(select(ControlExecution.id)),
        "orphan_id": await db.scalar(select(OrphanedItem.id).where(OrphanedItem.item_id == orphan.id)),
        "issue_id": await db.scalar(select(Issue.id)),
    }
    for kind in ("asset", "vendor", "process", "threat"):
        obj = await test_mcp_registers.create(client, owner, kind, ciso)
        identifiers[kind + "_id"] = obj["id"]
    assert all(identifiers.values())
    return identifiers


@pytest.mark.parametrize("role", ["employee", "cro", "platform"])
async def test_business_reads_match_current_web_fields_and_denials(
    client_factory,
    db_session,
    deployment,
    principals,
    ciso,
    seed_risk_types,
    test_user_approval_requester,
    role,
    monkeypatch,
):
    actor = principals[role]
    async with client_factory(settings=deployment.settings) as client:
        requester = mcp_support.Authorization(
            deployment, await mcp_support.enrolled(db_session, test_user_approval_requester)
        )
        records = await seed(client, db_session, principals, ciso, requester)
        # Live quarter boundaries and snapshot observation times are relative to the request.
        # Compare exactly the same reporting interval, including every timestamp and metric.
        instant = utc_now()
        monkeypatch.setattr("app.services._quarterly_comparison.composition.utc_now", lambda: instant)
        monkeypatch.setattr("app.api.v1.endpoints.dashboard.overview.utc_now", lambda: instant)
        # A never-reported monthly KRI is both overdue for last month and due this week.
        monkeypatch.setattr("app.services._kri_history.clock.today", lambda: date(2026, 10, 26))
        tokens = await actor.link(client)
        compared = set()
        for op in operations():
            # The dedicated directory, telemetry, account, roster, ICT quality and
            # time-sensitive history tests use their own fixtures and projections.
            if (
                op.mode != "read"
                or op.module in {"admin", "auth", "directory"}
                or op.ticket in {"382", "389", "392", "396"}
            ):
                continue
            values = {**records, "kind": "departments" if op.module == "vendors" else "risks"}
            path = {key: values[key] for key in re.findall(r"{(.*?)}", op.path)}
            query = {
                "dashboard.get_risks_by_cell": {"probability": 2, "impact": 2},
                "issues.list_issue_assignable_owners": {"department_id": records["department_id"]},
                "go_to.list_go_to_records": {"q": "Example"},
            }.get(op.key, {})
            response = await client.get("/api/v1" + op.path.format(**path), params=query, headers=actor.headers)
            assert response.status_code in {200, 403, 404}, (op.key, response.status_code)
            check_due = role == "cro" and op.action in {"list_overdue_kris", "list_due_soon_kris"}
            if check_due:
                assert response.status_code == 200
            for surface in ("chatgpt", "codex"):
                result = await read(client, actor, tokens, op.key, {**path, **query}, surface=surface)
                compared.add((op.key, surface))
                if response.status_code != 200:
                    assert result["isError"] and "structuredContent" not in result, (op.key, surface)
                    continue
                assert not result["isError"], (op.key, surface)
                evidence = result["structuredContent"]["evidence"]
                assert evidence == response.json(), (op.key, surface)
                if check_due:
                    assert len(evidence) == 1
                    assert evidence[0]["reporting_owner_name"] == principals["employee"].user.name
                    assert result["structuredContent"]["citations"] == [
                        {"label": "Test KRI", "code": None, "url": actor.origin + f"/kris/{records['kri_id']}"}
                    ]
        # Each of the 105 current business reads needs a result from both surfaces.
        assert len(compared) >= 105 * 2
