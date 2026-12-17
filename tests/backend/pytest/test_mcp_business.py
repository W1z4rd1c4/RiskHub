"""Public-interface comparisons for risk management tasks and authorized cross-record work."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models import Control, ControlExecution, Issue, KeyRiskIndicator, Risk
from tests.backend.pytest import mcp_support
from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk
from tests.backend.pytest.test_mcp_plans import execute, prepare
from tests.backend.pytest.test_mcp_reads import read

deployment = mcp_support.deployment
flow = mcp_support.flow
pytestmark = pytest.mark.asyncio


def action(operation, values=None, **parameters):
    return {"operation": operation, "parameters": parameters, **({"values": values} if values is not None else {})}


async def apply_once(client, auth, tokens, step, *, outcome="applied", surface="codex"):
    preview = await prepare(client, auth, tokens, step, surface=surface)
    assert preview["state"] == "waiting", (step["operation"], preview)
    assert preview["steps"][0]["outcome"] == outcome, preview
    assert preview["confirmation_required"]
    assert (await execute(client, auth, tokens, preview, presented=True, surface=surface))["isError"]
    complete = await execute(client, auth, tokens, preview, confirmed=True, surface=surface)
    assert not complete["isError"], step["operation"]
    status = complete["structuredContent"]
    assert status["state"] == "complete", (step["operation"], status)
    assert status["steps"][0]["outcome"] == outcome
    assert (await execute(client, auth, tokens, preview, surface=surface)) == complete
    return preview["steps"][0], status["steps"][0]


@pytest.mark.parametrize(
    "module,model,values",
    [
        (
            "risks",
            Risk,
            {"name": "Claim settlement", "process": "Claims", "risk_type": "operational", "description": "Synthetic"},
        ),
        ("controls", Control, {"name": "Check totals", "description": "Synthetic", "status": "active"}),
        ("issues", Issue, {"title": "Improve processing", "severity": "medium", "description": "Synthetic"}),
        (
            "kris",
            KeyRiskIndicator,
            {
                "metric_name": "Exceptions",
                "description": "Synthetic",
                "current_value": 0,
                "lower_limit": 0,
                "upper_limit": 10,
                "unit": "%",
            },
        ),
    ],
)
async def test_core_insert_preview_has_no_effect_and_returns_one_authorized_record(
    client_factory, flow, db_session, deployment, seed_risk_types, module, model, values
):
    account = flow.user
    if module == "kris":
        parent = await create_test_risk(db_session, department_id=account.department_id, owner_id=account.id)
        values = {**values, "risk_id": parent.id}
    else:
        values = {**values, "department_id": account.department_id}
    singular = module[:-1]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        step = action(f"{module}.create_{singular}", values)
        first = await prepare(client, flow, tokens, step)
        assert first["state"] == "waiting", first
        assert not await db_session.scalar(select(model))
        preview, receipt = await apply_once(client, flow, tokens, step)
        assert preview["target"] in values.values()
        rows = list(await db_session.scalars(select(model)))
        assert len(rows) == 1
        identifier = rows[0].id
        assert receipt["citations"][0]["url"] == flow.origin + f"/{module}/{identifier}"
        direct = await client.get(f"/api/v1/{module}/{identifier}", headers=flow.headers)
        assert direct.status_code == 200
        for surface in ("chatgpt", "codex"):
            response = await read(
                client, flow, tokens, f"{module}.get_{singular}", {singular + "_id": identifier}, surface=surface
            )
            assert response["structuredContent"]["evidence"] == direct.json()


@pytest.mark.parametrize("kind", ["risk", "control", "kri"])
async def test_archive_requires_reason_and_restore_matches_live_scope(
    client_factory, flow, db_session, deployment, seed_risk_types, kind
):
    account = flow.user
    risk = await create_test_risk(db_session, department_id=account.department_id, owner_id=account.id)
    if kind == "risk":
        item = risk
    elif kind == "control":
        item = await create_test_control(db_session, department_id=account.department_id, owner_id=account.id)
    else:
        item = await create_test_kri(db_session, risk_id=risk.id)
    module = kind + "s"
    key = {kind + "_id": item.id}
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        remove = module + ".delete_" + kind
        denied = await prepare(client, flow, tokens, action(remove, **key))
        assert denied["state"] == "blocked"
        deletion = action(remove, reason="Retired synthetic record", **key)
        preview, _ = await apply_once(client, flow, tokens, deletion)
        assert preview["changes"]["reason"]["after"] == "Retired synthetic record"
        await db_session.refresh(item)
        assert item.is_archived
        listing = await read(client, flow, tokens, module + ".list_" + module)
        assert not listing["structuredContent"]["evidence"]["items"]
        restore = action(module + ".restore_" + kind, **key)
        await apply_once(client, flow, tokens, restore)
        await db_session.refresh(item)
        assert not item.is_archived


@pytest.mark.parametrize("direction", ["risk", "control"])
async def test_control_links_and_execution_history_in_both_directions(
    client_factory, flow, db_session, deployment, seed_risk_types, direction
):
    from app.models import ControlRiskLink

    account = flow.user
    risk = await create_test_risk(db_session, department_id=account.department_id, owner_id=account.id)
    control = await create_test_control(db_session, department_id=account.department_id, owner_id=account.id)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        if direction == "risk":
            link = action("risks.link_risk_to_control", {"control_id": control.id}, risk_id=risk.id)
            unlink = action("controls.unlink_control_from_risk", risk_id=risk.id, control_id=control.id)
            execution = action(
                "controls.log_execution",
                {"result": "passed", "evidence_reference": "Synthetic file"},
                control_id=control.id,
            )
        else:
            link = action("controls.link_control_to_risk", {"risk_id": risk.id}, control_id=control.id)
            unlink = action("risks.unlink_risk_from_control", control_id=control.id, risk_id=risk.id)
            execution = action(
                "executions.create_execution",
                {"result": "passed", "control_id": control.id, "evidence_reference": "Synthetic file"},
            )
        preview, _ = await apply_once(client, flow, tokens, link)
        assert preview["changes"]["related_records"]["after"] == [risk.name if direction == "control" else control.name]
        assert (await db_session.scalar(select(func.count()).select_from(ControlRiskLink))) == 1
        assert (await prepare(client, flow, tokens, link))["state"] == "blocked"
        await apply_once(client, flow, tokens, execution)
        history = list(await db_session.scalars(select(ControlExecution)))
        assert len(history) == 1 and history[0].result == "passed"
        direct = await client.get(f"/api/v1/controls/{control.id}/executions", headers=flow.headers)
        result = await read(client, flow, tokens, "controls.list_executions", {"control_id": control.id})
        assert result["structuredContent"]["evidence"] == direct.json()
        assert "Synthetic file" in str(result["structuredContent"]["evidence"])
        trends = await client.get("/api/v1/dashboard/control-trends", headers=flow.headers)
        assert trends.status_code == 200 and sum(item["execution_count"] for item in trends.json()) == 1
        for surface in ("chatgpt", "codex"):
            chart = await read(client, flow, tokens, "dashboard.get_control_trends", {}, surface=surface)
            assert chart["structuredContent"]["evidence"] == trends.json()
        await apply_once(client, flow, tokens, unlink)
        assert not await db_session.scalar(select(ControlRiskLink))


async def test_issue_assignment_remediation_and_closure(
    client_factory, flow, db_session, deployment, test_user_employee
):
    from datetime import timedelta

    from app.core.datetime_utils import utc_now

    account = flow.user
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        create = action(
            "issues.create_issue",
            {
                "title": "Outstanding finding",
                "severity": "high",
                "source_type": "manual",
                "department_id": account.department_id,
            },
        )
        await apply_once(client, flow, tokens, create)
        issue = await db_session.scalar(select(Issue))
        key = {"issue_id": issue.id}
        close = action("issues.close_issue", {"validation_note": "Independent evidence received"}, **key)
        assert (await prepare(client, flow, tokens, close))["state"] == "blocked"
        for operation, values, state in [
            (
                "assign_issue",
                {"owner_user_id": test_user_employee.id, "due_at": (utc_now() + timedelta(days=7)).isoformat()},
                "triaged",
            ),
            ("start_remediation", {}, "in_progress"),
            ("update_remediation_progress", {"progress_percent": 55}, "in_progress"),
            ("update_remediation_progress", {"remediation_status": "completed"}, "ready_for_validation"),
            ("close_issue", close["values"], "closed"),
        ]:
            step = action("issues." + operation, values, **key)
            preview, _ = await apply_once(client, flow, tokens, step)
            detail = await read(client, flow, tokens, "issues.get_issue", key)
            assert detail["structuredContent"]["evidence"]["status"] == state
            if operation == "assign_issue":
                assert test_user_employee.name in str(preview)
        assert (await prepare(client, flow, tokens, close))["state"] == "blocked"


async def test_issue_exception_requires_an_independent_approver_and_can_be_revoked(
    client_factory, flow, db_session, deployment, test_user_employee
):
    from datetime import timedelta

    from app.core.datetime_utils import utc_now
    from app.models import IssueException

    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        creation = await client.post(
            "/api/v1/issues",
            headers=flow.headers,
            json={
                "title": "Exception evidence",
                "severity": "high",
                "source_type": "manual",
                "department_id": flow.user.department_id,
            },
        )
        issue_id = creation.json()["id"]
        request = action("issues.request_exception", {"reason": "Awaiting independent evidence"}, issue_id=issue_id)
        preview, _ = await apply_once(client, flow, tokens, request)
        assert preview["changes"]["status"]["after"] == "requested"
        exception = await db_session.scalar(select(IssueException))
        expiry = (utc_now() + timedelta(days=5)).isoformat()
        approve = action(
            "issues.approve_exception", {"exception_id": exception.id, "expires_at": expiry}, issue_id=issue_id
        )
        assert (await prepare(client, flow, tokens, approve))["state"] == "blocked"
        exception.requested_by_id = test_user_employee.id
        await db_session.commit()
        preview, _ = await apply_once(client, flow, tokens, approve)
        assert preview["changes"]["status"]["after"] == "approved"
        assert (await prepare(client, flow, tokens, request))["state"] == "blocked"
        revoke = action("issues.revoke_exception", {"exception_id": exception.id}, issue_id=issue_id)
        await apply_once(client, flow, tokens, revoke)
        await db_session.refresh(exception)
        assert exception.status.value == "revoked"


async def test_kri_zero_is_recorded_once_and_history_correction_requires_a_reason(
    client_factory, flow, db_session, deployment, seed_risk_types
):
    from app.models import KRIValueHistory

    account = flow.user
    risk = await create_test_risk(db_session, department_id=account.department_id, owner_id=account.id)
    kri = await create_test_kri(db_session, risk_id=risk.id, overrides={"reporting_owner_id": account.id})
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        submit = action("kris.record_kri_value", {"value": 0}, kri_id=kri.id)
        preview, _ = await apply_once(client, flow, tokens, submit)
        assert preview["changes"]["value"] == {"before": 50, "after": 0}
        entries = list(await db_session.scalars(select(KRIValueHistory)))
        assert len(entries) == 1 and entries[0].value == 0
        assert (await prepare(client, flow, tokens, submit))["state"] == "blocked"
        keys = {"kri_id": kri.id, "entry_id": entries[0].id}
        edit = "kris.correct_history_entry"
        assert (await prepare(client, flow, tokens, action(edit, {"value": 1}, **keys)))["state"] == "blocked"
        preview, _ = await apply_once(
            client, flow, tokens, action(edit, {"value": 1, "reason": "Verified correction"}, **keys)
        )
        assert preview["changes"]["value"] == {"before": 0, "after": 1}
        history = await read(client, flow, tokens, "kris.get_kri_history", {"kri_id": kri.id})
        await db_session.refresh(entries[0])
        assert entries[0].value == 1
        direct = await client.get(f"/api/v1/kris/{kri.id}/history", headers=flow.headers)
        assert history["structuredContent"]["evidence"] == direct.json()
        assert len(direct.json()["items"]) == 1 and direct.json()["items"][0]["value"] == 1


def answers():
    return {
        "risk_assessment.q1_description_changed": False,
        "risk_assessment.q4_controls_effective": True,
        "risk_assessment.q8_outlook_trend": "stable",
        "risk_assessment.q9_mitigation_actions": "none",
        "risk_assessment.q11_likelihood_12m": 3,
        "risk_assessment.q12_worst_case_impact": 3,
    }


async def test_questionnaire_history_does_not_open_it_and_clarification_has_one_response(
    client_factory, deployment, db_session, test_user_employee, test_user_cro, seed_risk_types
):
    from app.models import RiskQuestionnaire, RiskQuestionnaireClarification
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    sender = Authorization(deployment, await enrolled(db_session, test_user_cro))
    respondent = Authorization(deployment, await enrolled(db_session, test_user_employee))
    await deployment.approve(db_session)
    risk = await create_test_risk(
        db_session, department_id=test_user_employee.department_id, owner_id=test_user_employee.id
    )
    async with client_factory(settings=deployment.settings) as client:
        reviewer = await sender.link(client)
        owner = await respondent.link(client)
        send = action("risk_questionnaires.send_questionnaire_for_risk", risk_id=risk.id)
        assert (await prepare(client, respondent, owner, send))["state"] == "blocked"
        preview, _ = await apply_once(client, sender, reviewer, send)
        assert test_user_employee.name in str(preview["recipients"])
        questionnaire = await db_session.scalar(select(RiskQuestionnaire))
        key = {"questionnaire_id": questionnaire.id}
        assert (await prepare(client, sender, reviewer, send))["state"] == "blocked"
        detail = await read(client, respondent, owner, "risk_questionnaires.get_questionnaire", key)
        assert detail["structuredContent"]["evidence"]["status"] == "sent"
        await db_session.refresh(questionnaire)
        assert questionnaire.status.value == "sent"
        opened = action("risk_questionnaires.open_questionnaire", **key)
        assert (await prepare(client, sender, reviewer, opened))["state"] == "blocked"
        await apply_once(client, respondent, owner, opened)
        await db_session.refresh(questionnaire)
        assert questionnaire.status.value == "in_progress"
        for verb in ("update_questionnaire_draft", "submit_questionnaire"):
            await apply_once(
                client, respondent, owner, action("risk_questionnaires." + verb, {"answers": answers()}, **key)
            )
        await db_session.refresh(questionnaire)
        assert questionnaire.status.value == "submitted" and questionnaire.answers == answers()
        request = action(
            "risk_questionnaires.create_questionnaire_clarification",
            {
                "section_key": "questionnaire.sections.outlook",
                "request_message": "Please explain the trend.",
                "question_keys": ["risk_assessment.q8_outlook_trend"],
            },
            **key,
        )
        await apply_once(client, sender, reviewer, request)
        clarification = await db_session.scalar(select(RiskQuestionnaireClarification))
        reply = action(
            "risk_questionnaires.respond_to_questionnaire_clarification",
            {"response_message": "The independent controls are unchanged."},
            clarification_id=clarification.id,
            **key,
        )
        await apply_once(client, respondent, owner, reply)
        assert (await prepare(client, respondent, owner, reply))["state"] == "blocked"
        assert await db_session.scalar(select(func.count()).select_from(RiskQuestionnaireClarification)) == 1


async def test_confirmed_questionnaire_batch_checks_every_owner_and_refuses_partial_send(
    client_factory, deployment, db_session, test_user_employee, test_user_cro, seed_risk_types
):
    from app.models import RiskQuestionnaire
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    sender = Authorization(deployment, await enrolled(db_session, test_user_cro))
    await deployment.approve(db_session)
    first, second, orphan = [
        await create_test_risk(
            db_session,
            department_id=test_user_employee.department_id,
            owner_id=test_user_employee.id if i < 2 else None,
            name=f"Unit risk {i}",
            risk_id_code=f"RH-Q-{i}",
        )
        for i in range(3)
    ]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await sender.link(client)

        def batch(*items):
            return action(
                "riskhub_questionnaires.batch_send_questionnaires",
                {"select_all": False, "risk_ids": [item.id for item in items]},
            )

        assert (await prepare(client, sender, tokens, batch(first, second, orphan)))["state"] == "blocked"
        assert not await db_session.scalar(select(RiskQuestionnaire))
        preview, receipt = await apply_once(client, sender, tokens, batch(first, second))
        assert receipt["created_count"] == 2
        assert test_user_employee.name in str(preview) and "RH-Q-0" in str(preview) and "RH-Q-1" in str(preview)
        assert await db_session.scalar(select(func.count()).select_from(RiskQuestionnaire)) == 2
        assert (await prepare(client, sender, tokens, batch(first)))["state"] == "blocked"


@pytest.mark.parametrize("surface", ["chatgpt", "codex"])
async def test_context_issue_and_each_link_require_a_visible_record_and_current_version(
    client_factory, deployment, flow, db_session, seed_risk_types, surface
):
    from app.models import IssueLink

    owner = flow.user
    risk = await create_test_risk(db_session, department_id=owner.department_id, owner_id=owner.id)
    control = await create_test_control(db_session, department_id=owner.department_id, owner_id=owner.id)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        create = action(
            "issues.create_contextual_issue",
            {"entity_type": "risk", "entity_id": risk.id, "title": "Fix the reconciliation"},
        )
        preview, _ = await apply_once(client, flow, tokens, create, surface=surface)
        assert risk.name in preview["changes"]["related_records"]["after"]
        issue = await db_session.scalar(select(Issue))
        assert await db_session.scalar(select(IssueLink).where(IssueLink.risk_id == risk.id))
        key = {"issue_id": issue.id}
        await apply_once(
            client, flow, tokens, action("issues.update_issue", {"severity": "high"}, **key), surface=surface
        )
        step = action("issues.add_issue_link", {"control_id": control.id}, **key)
        stale = await prepare(client, flow, tokens, step, surface=surface)
        control.name = "Revised target"
        await db_session.commit()
        result = await execute(client, flow, tokens, stale, confirmed=True, surface=surface)
        assert result["structuredContent"]["state"] == "stale"
        assert not await db_session.scalar(select(IssueLink).where(IssueLink.control_id == control.id))
        await apply_once(client, flow, tokens, step, surface=surface)
        linked = await db_session.scalar(select(IssueLink).where(IssueLink.control_id == control.id))
        drop = action("issues.delete_issue_link", **key, link_id=linked.id)
        removed, _ = await apply_once(client, flow, tokens, drop, surface=surface)
        assert removed["changes"]["related_records"] == {"before": [control.name], "after": None}
        assert len(list(await db_session.scalars(select(IssueLink)))) == 1


async def test_ordinary_control_and_both_indicator_edit_paths(
    client_factory, flow, deployment, db_session, seed_risk_types
):
    owner = flow.user
    risk = await create_test_risk(db_session, department_id=owner.department_id, owner_id=owner.id)
    control = await create_test_control(db_session, department_id=owner.department_id, owner_id=owner.id)
    metric = await create_test_kri(db_session, risk_id=risk.id)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        for operation, record, field, value in [
            ("controls.update_control", control, "description", "Independent review"),
            ("kris.update_kri", metric, "metric_name", "Repeated payment"),
            ("kris.replace_kri", metric, "description", "Reconciled amount"),
        ]:
            key = "control_id" if record is control else "kri_id"
            previous = getattr(record, field)
            preview, _ = await apply_once(client, flow, tokens, action(operation, {field: value}, **{key: record.id}))
            await db_session.refresh(record)
            assert getattr(record, field) == value
            assert preview["changes"][field] == {"before": previous, "after": value}


async def test_non_privileged_correction_stays_pending_and_frozen_until_an_independent_decision(
    client_factory, deployment, db_session, test_user_approval_requester, seed_risk_types
):
    from datetime import date

    from app.models import ApprovalRequest, KRIValueHistory

    owner = await mcp_support.enrolled(db_session, test_user_approval_requester)
    auth = mcp_support.Authorization(deployment, owner)
    await deployment.approve(db_session)
    risk = await create_test_risk(db_session, department_id=owner.department_id, owner_id=owner.id)
    metric = await create_test_kri(
        db_session,
        risk_id=risk.id,
        overrides={"current_value": 8, "last_period_end": date(2023, 3, 31), "reporting_owner_id": owner.id},
    )
    entry = KRIValueHistory(
        kri_id=metric.id,
        period_start=date(2023, 1, 1),
        period_end=date(2023, 3, 31),
        value=8,
        lower_limit=0,
        upper_limit=100,
        breach_status="normal",
        unit="%",
    )
    db_session.add(entry)
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        step = action(
            "kris.correct_history_entry",
            {"value": 6, "reason": "Verified data entry error"},
            kri_id=metric.id,
            entry_id=entry.id,
        )
        preview, receipt = await apply_once(client, auth, tokens, step, outcome="pending")
        assert preview["changes"]["value"] == {"before": 8, "after": 6}
        assert any("/approvals" in item["url"] for item in receipt["citations"])
        assert (await prepare(client, auth, tokens, step))["state"] == "blocked"
        await db_session.refresh(metric)
        await db_session.refresh(entry)
        assert metric.current_value == entry.value == 8
        assert len(list(await db_session.scalars(select(ApprovalRequest)))) == 1


@pytest.mark.postgres
@pytest.mark.parametrize("kind", ["send", "measurement"])
async def test_two_confirmations_for_the_same_reporting_slot_create_one_record(
    client_factory, deployment, async_engine, db_session, test_user_employee, test_user_cro, seed_risk_types, kind
):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models import KRIValueHistory, PluginReceipt, RiskQuestionnaire

    if async_engine.dialect.name != "postgresql":
        pytest.skip("Concurrent confirmations need independent PostgreSQL connections")
    sender = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_cro))
    await deployment.approve(db_session)
    risk = await create_test_risk(
        db_session, department_id=test_user_employee.department_id, owner_id=test_user_employee.id
    )
    if kind == "measurement":
        metric = await create_test_kri(db_session, risk_id=risk.id, overrides={"reporting_owner_id": sender.user.id})
        step = action("kris.record_kri_value", {"value": 0}, kri_id=metric.id)
        model = KRIValueHistory
    else:
        step = action("risk_questionnaires.send_questionnaire_for_risk", risk_id=risk.id)
        model = RiskQuestionnaire
    sessions = async_sessionmaker(async_engine, expire_on_commit=False)

    async def independent_db():
        async with sessions() as db:
            yield db

    async with client_factory(settings=deployment.settings, db_override=independent_db) as client:
        tokens = await sender.link(client)
        first = await prepare(client, sender, tokens, step, surface="codex")
        second = await prepare(client, sender, tokens, step, surface="chatgpt")
        assert first["state"] == second["state"] == "waiting"
        results = await asyncio.wait_for(
            asyncio.gather(
                execute(client, sender, tokens, first, confirmed=True, surface="codex"),
                execute(client, sender, tokens, second, confirmed=True, surface="chatgpt"),
            ),
            timeout=30,
        )
        assert sorted(x["structuredContent"]["state"] for x in results) == ["complete", "stale"]
        assert await db_session.scalar(select(func.count()).select_from(model)) == 1
        assert await db_session.scalar(select(func.count()).select_from(PluginReceipt)) == 1


@pytest.mark.parametrize("kind", ["asset", "process"])
async def test_manage_ict_relationship_from_risk_and_reconcile_both_ends(
    client_factory, db_session, deployment, test_user_cro, seed_risk_types, kind
):
    account = await mcp_support.enrolled(db_session, test_user_cro)
    auth = mcp_support.Authorization(deployment, account)
    await deployment.approve(db_session)
    risk = await create_test_risk(db_session, department_id=account.department_id, owner_id=account.id)
    module = "assets" if kind == "asset" else "processes"
    fields = (
        {"name": "Synthetic settlement", "business_owner_user_id": account.id, "ict_owner_user_id": account.id}
        if kind == "asset"
        else {
            "l0_area": "Provoz a služby klientům",
            "l1_process": "Správa pojistných smluv",
            "process_owner_user_id": account.id,
        }
    )
    fields["owning_department_id"] = account.department_id
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        created = await client.post(f"/api/v1/{module}", headers=auth.headers, json=fields)
        assert created.status_code == 201
        key = created.json()["id"]
        step = action(f"risks.create_risk_{kind}_link", {kind + "_id": key}, risk_id=risk.id)
        preview, _ = await apply_once(client, auth, tokens, step)
        assert (fields.get("name") or fields.get("l1_process")) in str(preview["changes"]["related_records"])
        reverse = f"/api/v1/{module}/{key}/risk-links"
        response = await client.get(reverse, headers=auth.headers)
        assert response.status_code == 200 and len(response.json()) == 1
        assert response.json()[0]["risk_id"] == risk.id
        assert (await prepare(client, auth, tokens, step))["state"] == "blocked"
        link = response.json()[0]["id"]
        await apply_once(client, auth, tokens, action(f"risks.delete_risk_{kind}_link", risk_id=risk.id, link_id=link))
        assert (await client.get(reverse, headers=auth.headers)).json() == []


async def test_kri_vendor_additions_and_removals_recheck_the_existing_vendor(
    client_factory, db_session, deployment, flow, seed_risk_types
):
    from app.models import VendorKRILink, VendorRiskLink
    from tests.backend.pytest.factories import create_test_vendor

    keys = {"department_id": flow.user.department_id, "owner_id": flow.user.id}
    risk = await create_test_risk(db_session, **keys)
    vendor = await create_test_vendor(db_session, **keys)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await flow.link(client)
        create = action(
            "kris.create_kri",
            {
                "risk_id": risk.id,
                "metric_name": "Rejections",
                "description": "Settlement",
                "lower_limit": 0,
                "upper_limit": 100,
                "current_value": 0,
                "unit": "%",
                "linked_vendor_ids": [vendor.id],
                "ensure_parent_risk_vendor_ids": [vendor.id],
            },
        )
        preview, _ = await apply_once(client, flow, tokens, create)
        assert preview["changes"]["linked_vendor_ids"]["after"] == [vendor.name]
        assert preview["changes"]["ensure_parent_risk_vendor_ids"]["after"] == [vendor.name]
        link = await db_session.scalar(select(VendorKRILink))
        assert await db_session.scalar(select(VendorRiskLink))
        drop = action("kris.update_kri", {"linked_vendor_ids": []}, kri_id=link.kri_id)
        plan = await prepare(client, flow, tokens, drop)
        assert plan["steps"][0]["changes"]["linked_vendor_ids"] == {"before": [vendor.name], "after": []}
        vendor.name = "Updated business name"
        await db_session.commit()
        stale = await execute(client, flow, tokens, plan, confirmed=True)
        assert stale["structuredContent"]["state"] == "stale"
        assert await db_session.scalar(select(VendorKRILink))
        await apply_once(client, flow, tokens, drop)
        assert not await db_session.scalar(select(VendorKRILink))
        assert await db_session.scalar(select(VendorRiskLink))
