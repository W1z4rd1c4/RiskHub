"""Public HTTP comparisons for exact previews, confirmation and durable execution."""

import pytest
from sqlalchemy import func, select

from app.models import ActivityLog, PluginPlan, PluginReceipt
from tests.backend.pytest import mcp_support
from tests.backend.pytest import test_mcp_reads as reads_cases
from tests.backend.pytest.mcp_support import invoke

deployment = mcp_support.deployment
two_units = reads_cases.two_units
pytestmark = pytest.mark.asyncio


def change(risk, **values):
    return {"operation": "risks.update_risk", "parameters": {"risk_id": risk.id}, "values": values}


async def call(client, auth, tokens, name, arguments, **kwargs):
    response = await invoke(client, auth, tokens, name="riskhub_" + name, arguments=arguments, **kwargs)
    assert response.status_code == 200
    return response.json()["result"]


async def prepare(client, auth, tokens, *steps, **kwargs):
    result = await call(client, auth, tokens, "plan_changes", {"steps": list(steps)}, **kwargs)
    assert not result["isError"]
    return result["structuredContent"]


async def execute(client, auth, tokens, plan, *, confirmed=False, presented=False, **kwargs):
    claims = kwargs.pop("claims", {})
    if presented or confirmed:
        claims["presented_sha256"] = plan["fingerprint"]
    if confirmed:
        claims["confirmed_sha256"] = plan["fingerprint"]
    return await call(client, auth, tokens, "execute_plan", {"plan_id": plan["plan_id"]}, claims=claims, **kwargs)


@pytest.mark.parametrize("surface", ["chatgpt", "codex"])
async def test_typo_requires_presentation_and_each_edit_has_one_receipt(
    client_factory, deployment, two_units, db_session, surface, monkeypatch
):
    from unittest.mock import Mock

    from app.core import activity_logger
    from app.integrations.mcp import plans

    siem = Mock()
    monkeypatch.setattr(activity_logger, "audit_logger", siem)
    monkeypatch.setattr(plans, "get_audit_logger", lambda: siem)
    auth, risk, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        old = risk.name
        edits = change(risk, name="Synthetic claims")
        before = await db_session.scalar(select(func.count()).select_from(ActivityLog))
        plan = await prepare(client, auth, tokens, edits, surface=surface)
        assert plan["state"] == "waiting", plan
        assert not plan["confirmation_required"]
        assert plan["steps"][0]["changes"]["name"] == {"before": old, "after": "Synthetic claims"}
        assert "Synthetic" not in (await db_session.get(PluginPlan, plan["plan_id"])).material
        assert (await db_session.scalar(select(func.count()).select_from(ActivityLog))) == before
        siem.info.assert_not_called()
        for flags in (
            {},
            {"claims": {"confirmed_sha256": plan["fingerprint"]}},
            {"presented": True, "claims": {"host_allowed": False}},
        ):
            assert (await execute(client, auth, tokens, plan, surface=surface, **flags))["isError"]
        await db_session.refresh(risk)
        assert risk.name == old
        result = await execute(client, auth, tokens, plan, presented=True, surface=surface)
        assert not result["isError"]
        progress = result["structuredContent"]
        assert progress["state"] == "complete", progress
        assert progress["steps"][0]["outcome"] == "applied"
        await db_session.refresh(risk)
        assert risk.name == "Synthetic claims"
        retry = await execute(client, auth, tokens, plan, surface=surface)
        assert retry == result
        assert (await db_session.scalar(select(func.count()).select_from(PluginReceipt))) == 1
        assert (await db_session.scalar(select(func.count()).select_from(ActivityLog))) == before + 1
        siem.info.assert_called_once()


@pytest.mark.parametrize("priority", [False, True])
async def test_score_confirmation_effects_and_approval_routing(
    client_factory, deployment, two_units, db_session, priority
):
    from app.models import ApprovalRequest, Notification

    auth, risk, _ = two_units
    risk.is_priority = priority
    risk.net_impact = 5
    risk.net_score = 10
    risk.gross_impact = 5
    risk.gross_score = 15
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        edits = change(risk, net_probability=3)
        plan = await prepare(client, auth, tokens, edits)
        assert plan["state"] == "waiting", plan
        preview = plan["steps"][0]
        assert plan["confirmation_required"]
        assert preview["changes"]["net_score"] == {"before": 10, "after": 15}
        assert preview["outcome"] == ("pending" if priority else "applied"), preview
        assert (await db_session.scalar(select(func.count()).select_from(ApprovalRequest))) == 0
        assert (await db_session.scalar(select(func.count()).select_from(Notification))) == 0
        assert (await execute(client, auth, tokens, plan, presented=True))["isError"]
        assert (await execute(client, auth, tokens, plan, confirmed=True, surface="codex"))["isError"]
        assert (await execute(client, auth, tokens, plan, presented=True, claims={"confirmed_sha256": "a" * 64}))[
            "isError"
        ]
        assert (await call(client, auth, tokens, "execute_plan", {"plan_id": plan["plan_id"], "confirm": True}))[
            "isError"
        ]
        await db_session.refresh(risk)
        assert risk.net_score == 10
        result = await execute(client, auth, tokens, plan, confirmed=True)
        assert not result["isError"]
        progress = result["structuredContent"]
        assert progress["state"] == "complete", progress
        assert progress["steps"][0]["outcome"] == preview["outcome"]
        assert await execute(client, auth, tokens, plan) == result
        await db_session.refresh(risk)
        assert risk.net_score == (10 if priority else 15)
        requests = list(await db_session.scalars(select(ApprovalRequest)))
        assert len(requests) == int(priority)
        if priority:
            assert requests[0].pending_changes["net_probability"]["new"] == 3
            assert requests[0].requested_by_id == auth.user.id
            assert str(requests[0].status.value) == "PENDING"


@pytest.mark.parametrize("decision", ["confirm", "cancel", "presented"])
async def test_review_in_trusted_browser_bound_to_identity_and_exact_proof(
    client_factory, deployment, two_units, db_session, decision
):
    auth, risk, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        edits = change(risk, **({"name": "Synthetic claims"} if decision == "presented" else {"net_probability": 3}))
        plan = await prepare(client, auth, tokens, edits)
        path = auth.root + "/plans/" + plan["plan_id"]
        response = await client.get(path, headers=auth.headers)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store" and response.headers["referrer-policy"] == "no-referrer"
        review = response.json()
        assert "proof" not in plan and review["steps"] == plan["steps"]
        body = {"proof": review["proof"], "decision": decision}
        for header in ("Origin", "X-CSRF-Token"):
            missing = {k: v for k, v in auth.headers.items() if k != header}
            assert (await client.post(path, headers=missing, json=body)).status_code == 403
        assert (await client.post(path, headers=auth.headers, json={**body, "proof": "0" * 64})).status_code == 404
        other = "confirm" if decision == "presented" else "presented"
        assert (await client.post(path, headers=auth.headers, json={**body, "decision": other})).status_code == 404
        saved = await client.post(path, headers=auth.headers, json=body)
        assert saved.status_code == 200
        assert (await client.post(path, headers=auth.headers, json=body)).status_code == 404
        await db_session.refresh(risk)
        assert risk.net_score == 4 and risk.name == "Synthetic claim"
        result = await execute(client, auth, tokens, plan)
        await db_session.refresh(risk)
        if decision == "cancel":
            assert result["isError"] and risk.net_score == 4
            assert (await db_session.get(PluginPlan, plan["plan_id"])).material is None
        else:
            assert result["structuredContent"]["state"] == "complete"
            assert risk.name == "Synthetic claims" if decision == "presented" else risk.net_score == 6


def approval(verb, request_id, **values):
    return {
        "operation": "approvals." + verb + "_request",
        "parameters": {"approval_id": request_id},
        **({"values": values} if values else {}),
    }


@pytest.mark.parametrize("decision", ["approve", "reject", "cancel"])
async def test_requester_and_independent_decisions_match_authoritative_queues(
    client_factory, deployment, test_user_approval_requester, test_user_cro, seed_risk_types, db_session, decision
):
    from app.models import ApprovalRequest, OutboxEvent
    from tests.backend.pytest.factories import create_test_risk
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    requester = await enrolled(db_session, test_user_approval_requester)
    resolver = await enrolled(db_session, test_user_cro)
    await deployment.approve(db_session)
    auth = Authorization(deployment, requester)
    approver = Authorization(deployment, resolver)
    risk = await create_test_risk(db_session, department_id=requester.department_id, owner_id=requester.id)
    creation = {
        "operation": "approvals.create_approval_request",
        "values": {"resource_type": "risk", "resource_id": risk.id, "reason": "Retired by business owner"},
    }
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        submit = await prepare(client, auth, tokens, creation)
        assert submit["state"] == "waiting", submit
        assert submit["steps"][0]["outcome"] == "pending"
        assert not await db_session.scalar(select(ApprovalRequest))
        progress = await execute(client, auth, tokens, submit, confirmed=True)
        assert progress["structuredContent"]["state"] == "complete", progress
        request = await db_session.scalar(select(ApprovalRequest))
        request_id = request.id
        assert request.status.value == "PENDING"
        assert (await execute(client, auth, tokens, submit)) == progress
        params = {"approval_id": request_id}
        for action, url, parameters in [
            ("get_approval_request", f"/{request_id}", params),
            ("get_pending_count", "/pending/count", {}),
            ("list_my_approval_requests", "/my-approvals", {}),
        ]:
            direct = await client.get("/api/v1/approvals" + url, headers=auth.headers)
            assert direct.status_code == 200
            response = await reads_cases.read(client, auth, tokens, "approvals." + action, parameters)
            assert response["structuredContent"]["evidence"] == direct.json()
        self_decide = approval("approve", request_id, resolution_notes="I would approve")
        assert (await prepare(client, auth, tokens, self_decide, surface="codex"))["state"] == "blocked"
        whoever, access = (auth, tokens) if decision == "cancel" else (approver, await approver.link(client))
        if decision != "cancel":
            for value in (None, " ", ""):
                missing = approval(decision, request_id, resolution_notes=value)
                assert (await prepare(client, whoever, access, missing))["state"] == "blocked"
        notes = {} if decision == "cancel" else {"resolution_notes": "Checked governance context."}
        action = approval(decision, request_id, **notes)
        preview = await prepare(client, whoever, access, action)
        assert preview["state"] == "waiting", preview
        assert preview["confirmation_required"]
        assert (await execute(client, whoever, access, preview, presented=True))["isError"]
        await db_session.refresh(request)
        assert request.status.value == "PENDING"
        result = await execute(client, whoever, access, preview, confirmed=True)
        assert result["structuredContent"]["state"] == "complete", result
        count = await db_session.scalar(select(func.count()).select_from(OutboxEvent))
        assert await execute(client, whoever, access, preview) == result
        assert count == await db_session.scalar(select(func.count()).select_from(OutboxEvent))
        await db_session.refresh(request)
        expected = {"approve": "approved", "cancel": "cancelled", "reject": "rejected"}[decision]
        assert (
            request.status.value.lower() == expected
            or decision == "approve"
            and request.status.value == "PENDING_PRIVILEGED"
        )
        assert result["structuredContent"]["steps"][0]["outcome"] == preview["steps"][0]["outcome"]
        assert (await prepare(client, whoever, access, action))["state"] == "blocked"


async def test_two_stage_request_owner_escalates_and_privileged_decision_applies(
    client_factory,
    deployment,
    db_session,
    test_user_approval_requester,
    test_user_employee,
    test_user_risk_manager,
    seed_risk_types,
):
    from app.models import ApprovalRequest
    from tests.backend.pytest.factories import create_test_risk
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    people = [test_user_approval_requester, test_user_employee, test_user_risk_manager]
    for person in people:
        await enrolled(db_session, person)
    await deployment.approve(db_session)
    requester, owner, resolver = [Authorization(deployment, person) for person in people]
    risk = await create_test_risk(
        db_session,
        department_id=test_user_employee.department_id,
        owner_id=test_user_employee.id,
        overrides={
            "gross_probability": 5,
            "gross_impact": 4,
            "net_probability": 5,
            "net_impact": 2,
            "gross_score": 20,
            "net_score": 10,
        },
    )
    async with client_factory(settings=deployment.settings) as client:
        creation = await client.post(
            "/api/v1/approvals",
            headers=requester.headers,
            json={"resource_type": "risk", "resource_id": risk.id, "reason": "Independent threshold check"},
        )
        assert creation.status_code == 201
        key = creation.json()["id"]
        request = await db_session.get(ApprovalRequest, key)
        assert request.primary_approver_id == owner.user.id and request.requires_privileged_approval
        primary = await owner.link(client)
        actor = await resolver.link(client)
        for auth, tokens, expected in [(owner, primary, "escalated"), (resolver, actor, "approved")]:
            status = (await client.get(f"/api/v1/approvals/{key}", headers=auth.headers)).json()
            assert status["capabilities"]["can_approve"]
            note = "Review completed by " + auth.user.name
            step = approval("approve", key, resolution_notes=note)
            plan = await prepare(client, auth, tokens, step)
            assert plan["state"] == "waiting", plan
            preview = plan["steps"][0]
            assert preview["outcome"] == expected
            assert preview["proposal"]["reason"] == "Independent threshold check"
            assert preview["changes"]["resolution_notes"]["after"] == note
            await db_session.refresh(risk)
            assert not risk.is_archived
            response = await execute(client, auth, tokens, plan, confirmed=True)
            result = response["structuredContent"]
            assert result["steps"][0]["outcome"] == expected
            assert result["steps"][0]["citations"][0]["url"].endswith(f"/approvals?approvalId={key}")
            assert await execute(client, auth, tokens, plan) == response
            await db_session.refresh(request)
            await db_session.refresh(risk)
            if expected == "escalated":
                assert request.status.value == "PENDING_PRIVILEGED" and not risk.is_archived
            else:
                assert request.status.value == "APPROVED" and risk.is_archived


async def test_another_person_or_link_cannot_use_the_review_or_its_confirmation(
    client_factory, deployment, two_units, db_session, test_user
):
    from app.core.tokens import CSRF_TOKEN_COOKIE
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    auth, risk, _ = two_units
    other = Authorization(deployment, await enrolled(db_session, test_user))
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, change(risk, net_probability=3))
        path = auth.root + "/plans/" + plan["plan_id"]
        review = (await client.get(path, headers=auth.headers)).json()
        foreign = await other.link(client)
        assert (await client.get(path, headers=other.headers)).status_code == 404
        payload = {"decision": "confirm", "proof": review["proof"]}
        assert (await client.post(path, headers=other.headers, json=payload)).status_code == 404
        assert (await execute(client, other, foreign, plan, confirmed=True))["isError"]
        client.cookies.set(CSRF_TOKEN_COOKIE, auth.csrf)
        await db_session.refresh(risk)
        replacement = await prepare(client, auth, tokens, change(risk, net_probability=1))
        second = auth.root + "/plans/" + replacement["plan_id"]
        assert (await client.post(second, headers=auth.headers, json=payload)).status_code == 404
        assert (
            await execute(
                client, auth, tokens, replacement, presented=True, claims={"confirmed_sha256": plan["fingerprint"]}
            )
        )["isError"]
        await db_session.refresh(risk)
        assert risk.net_score == 4
        assert not await db_session.scalar(select(PluginReceipt))


async def test_approval_is_bound_to_the_underlying_record_even_if_timestamp_unchanged(
    client_factory, deployment, db_session, test_user_approval_requester, test_user_cro, seed_risk_types
):
    from sqlalchemy import update

    from app.models import ApprovalRequest, Risk
    from tests.backend.pytest.factories import create_test_risk
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    requester = await enrolled(db_session, test_user_approval_requester)
    resolver = await enrolled(db_session, test_user_cro)
    await deployment.approve(db_session)
    auth = Authorization(deployment, requester)
    approver = Authorization(deployment, resolver)
    risk = await create_test_risk(db_session, department_id=requester.department_id, owner_id=requester.id)
    async with client_factory(settings=deployment.settings) as client:
        request = await client.post(
            "/api/v1/approvals",
            headers=auth.headers,
            json={"resource_type": "risk", "resource_id": risk.id, "reason": "Proposed replacement"},
        )
        key = request.json()["id"]
        tokens = await approver.link(client)
        step = approval("approve", key, resolution_notes="Evidence reviewed.")
        plan = await prepare(client, approver, tokens, step)
        assert plan["state"] == "waiting"
        await db_session.execute(
            update(Risk)
            .where(Risk.id == risk.id)
            .values(description="New evidence arrived", updated_at=risk.updated_at)
        )
        await db_session.commit()
        result = await execute(client, approver, tokens, plan, confirmed=True)
        assert result["structuredContent"]["state"] == "stale"
        assert not await db_session.scalar(select(PluginReceipt))
        assert (await db_session.get(ApprovalRequest, key)).status.value == "PENDING"
        await db_session.refresh(risk)
        assert not risk.is_archived
