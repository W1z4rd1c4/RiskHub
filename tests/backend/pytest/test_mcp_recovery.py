"""Plan execution and failure boundaries under retried or competing requests."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.core.datetime_utils import utc_now
from app.models import ActivityLog, ApprovalRequest, PluginPlan, PluginReceipt, Risk
from tests.backend.pytest import mcp_support
from tests.backend.pytest import test_mcp_reads as reads_cases
from tests.backend.pytest.factories import create_test_risk
from tests.backend.pytest.test_mcp_plans import call, change, execute, prepare

deployment = mcp_support.deployment
two_units = reads_cases.two_units
pytestmark = pytest.mark.asyncio


async def sibling(db, risk, number=1, owner=None):
    return await create_test_risk(
        db,
        department_id=risk.department_id,
        owner_id=owner or risk.owner_id,
        risk_id_code=f"R-UNIT-{number}",
        name=f"Record {number}",
    )


async def test_mixed_eligibility_stops_everything_until_eligible_subset_separately_confirmed(
    client_factory, deployment, two_units, db_session, test_user
):
    auth, risk, _ = two_units
    rows = [risk] + [await sibling(db_session, risk, i, owner=test_user.id if i > 7 else None) for i in range(1, 10)]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        edits = [change(row, net_probability=3) for row in rows]
        for row in rows[-2:]:
            web = await client.get(f"/api/v1/risks/{row.id}", headers=auth.headers)
            assert web.status_code == 200
        blocked = await prepare(client, auth, tokens, *edits)
        assert blocked["state"] == "blocked" and blocked["unavailable"] == [9, 10], blocked
        assert blocked["eligible"] == list(range(1, 9)) and "plan_id" not in blocked
        assert not await db_session.scalar(select(PluginPlan))
        assert not await db_session.scalar(select(PluginReceipt))
        plan = await prepare(client, auth, tokens, *edits[:8])
        assert len(plan["steps"]) == 8 and plan["confirmation_required"]
        assert (await execute(client, auth, tokens, plan, presented=True))["isError"]
        assert not await db_session.scalar(select(Risk).where(Risk.net_probability == 3))
        result = await execute(client, auth, tokens, plan, confirmed=True)
        assert result["structuredContent"]["state"] == "complete", result
        assert len(result["structuredContent"]["steps"]) == 8
        assert await execute(client, auth, tokens, plan) == result
        for index, row in enumerate(rows):
            await db_session.refresh(row)
            assert row.net_probability == (3 if index < 8 else 2)


async def test_pending_dependency_never_runs(client_factory, deployment, two_units, db_session):
    auth, risk, _ = two_units
    risk.is_priority = True
    other = await sibling(db_session, risk)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(
            client,
            auth,
            tokens,
            change(risk, net_probability=3),
            {**change(other, net_probability=3), "depends_on": [1]},
        )
        assert plan["steps"][1]["depends_on"] == [1]
        response = await execute(client, auth, tokens, plan, confirmed=True)
        status = response["structuredContent"]
        assert status["state"] == "stopped" and status["not_attempted"] == [2]
        assert status["steps"][0]["outcome"] == "pending"
        assert await execute(client, auth, tokens, plan) == response
        await db_session.refresh(other)
        assert other.net_probability == 2
        assert (await db_session.scalar(select(func.count()).select_from(ApprovalRequest))) == 1


async def test_stale_second_input_stops_whole_plan_before_first_commit(
    client_factory, deployment, two_units, db_session
):
    auth, risk, _ = two_units
    other = await sibling(db_session, risk)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(
            client, auth, tokens, change(risk, name="Synthetic claims"), change(other, net_probability=3)
        )
        web = await client.patch(f"/api/v1/risks/{other.id}", headers=auth.headers, json={"description": "New context"})
        assert web.status_code == 200
        result = await execute(client, auth, tokens, plan, confirmed=True)
        status = result["structuredContent"]
        assert status["state"] == "stale" and status["not_attempted"] == [1, 2]
        await db_session.refresh(risk)
        assert risk.name == "Synthetic claim"
        assert not await db_session.scalar(select(PluginReceipt))


async def test_retries_require_continued_visibility_and_expire_protected_material(
    client_factory, deployment, two_units, db_session, test_user
):
    auth, risk, hidden = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, change(risk, name="Synthetic claims"))
        identifier = plan["plan_id"]
        saved = await execute(client, auth, tokens, plan, presented=True)
        assert not saved["isError"]
        risk.owner_id = test_user.id
        risk.department_id = hidden.department_id
        await db_session.commit()
        assert (await execute(client, auth, tokens, plan))["isError"]
        row = await db_session.get(PluginPlan, identifier)
        row.expires_at = utc_now() - timedelta(seconds=1)
        await db_session.commit()
        assert (await call(client, auth, tokens, "plan_status", {"plan_id": identifier}))["isError"]
        assert (await prepare(client, auth, tokens, change(risk, name="Something else")))["state"] == "blocked"
        await db_session.refresh(row)
        assert row.material is None
        receipt = await db_session.get(PluginReceipt, (identifier, 1))
        assert receipt.outcome == "applied" and receipt.result is None


async def test_changes_in_effects_during_the_final_commit_roll_back(
    client_factory, deployment, two_units, db_session, monkeypatch
):
    from app.integrations.mcp import effects

    auth, risk, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, change(risk, name="Synthetic claims"))
        real = effects.summarize
        first = True

        def shifted(*args, **kwargs):
            nonlocal first
            result = real(*args, **kwargs)
            if not first:
                result["routing"].append("different_recipient")
            first = False
            return result

        monkeypatch.setattr(effects, "summarize", shifted)
        status = (await execute(client, auth, tokens, plan, presented=True))["structuredContent"]
        assert status["state"] == "stale"
        assert not await db_session.scalar(select(PluginReceipt))
        assert not await db_session.scalar(select(ActivityLog))
        await db_session.refresh(risk)
        assert risk.name == "Synthetic claim"


@pytest.mark.parametrize(
    "extra",
    [
        {"values": {"token": "never"}},
        {"parameters": {"risk_id": "invalid"}},
        {"values": {"extra": True}},
        {"values": {"net_probability": 100}},
        {"values": {"net_probability": True}},
        {"values": {"name": None}},
        {"operation": "admin.unknown_operation"},
    ],
)
async def test_malformed_steps_never_return_input_or_create_a_plan(
    client_factory, deployment, two_units, db_session, extra
):
    auth, risk, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        outcome = await prepare(client, auth, tokens, {**change(risk, name="Synthetic claims"), **extra})
        assert outcome["state"] == "blocked" and "never" not in str(outcome)
        assert not await db_session.scalar(select(PluginPlan))


async def test_loss_of_response_after_a_commit_reconciles_then_resumes_once(
    client_factory, deployment, two_units, db_session, monkeypatch
):
    from app.integrations.mcp import plans
    from app.integrations.mcp.authority import LinkDenied

    auth, risk, _ = two_units
    other = await sibling(db_session, risk)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, change(risk, net_probability=3), change(other, net_probability=3))

        async def stop_at_first_receipt(*args, **kwargs):
            raise LinkDenied

        with monkeypatch.context() as patch:
            patch.setattr(plans, "_refresh", stop_at_first_receipt)
            interrupted = await execute(client, auth, tokens, plan, confirmed=True)
            assert interrupted["isError"]
        progress = await call(client, auth, tokens, "plan_status", {"plan_id": plan["plan_id"]})
        assert progress["structuredContent"]["state"] == "running"
        assert progress["structuredContent"]["not_attempted"] == [2]
        assert [r["step"] for r in progress["structuredContent"]["steps"]] == [1]
        await db_session.refresh(other)
        assert other.net_probability == 2
        resumed = await execute(client, auth, tokens, plan)
        assert resumed["structuredContent"]["state"] == "complete"
        assert (await db_session.scalar(select(func.count()).select_from(ActivityLog))) == 2
        assert (await db_session.scalar(select(func.count()).select_from(PluginReceipt))) == 2


async def test_second_step_service_failure_preserves_first_and_stops_third(
    client_factory, deployment, two_units, db_session, monkeypatch
):
    from app.integrations.mcp import plans

    auth, risk, _ = two_units
    second, third = await sibling(db_session, risk), await sibling(db_session, risk, 2)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, *(change(row, net_probability=3) for row in [risk, second, third]))
        real = plans.evaluate

        async def fail_second(db, context, step, **kwargs):
            if kwargs.get("expected") and step.parameters.get("risk_id") == second.id:
                raise RuntimeError("Unavailable protected service")
            return await real(db, context, step, **kwargs)

        monkeypatch.setattr(plans, "evaluate", fail_second)
        result = await execute(client, auth, tokens, plan, confirmed=True)
        status = result["structuredContent"]
        assert status["state"] == "failed" and "protected" not in str(result)
        assert [r["step"] for r in status["steps"]] == [1]
        assert status["failed_step"] == 2 and status["not_attempted"] == [3]
        assert await execute(client, auth, tokens, plan) == result
        for row in [risk, second, third]:
            await db_session.refresh(row)
        assert (risk.net_probability, second.net_probability, third.net_probability) == (3, 2, 2)


@pytest.mark.postgres
@pytest.mark.parametrize("concurrent", ["revoke", "repeat"])
async def test_postgres_between_steps_serializes_revocation_and_parallel_redelivery(
    async_engine, client_factory, deployment, two_units, db_session, monkeypatch, concurrent
):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.integrations.mcp import plans
    from app.models import PluginConnection

    if async_engine.dialect.name != "postgresql":
        pytest.skip("Independent transactional connections require PostgreSQL")
    auth, risk, _ = two_units
    other = await sibling(db_session, risk)
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    reached, release = asyncio.Event(), asyncio.Event()
    real = plans._refresh

    async def independent_db():
        async with maker() as db:
            yield db

    async def pause_before_second(*args):
        if not reached.is_set():
            reached.set()
            await asyncio.wait_for(release.wait(), timeout=20)
        return await real(*args)

    async with client_factory(settings=deployment.settings, db_override=independent_db) as client:
        tokens = await auth.link(client)
        link = await db_session.scalar(select(PluginConnection))
        plan = await prepare(client, auth, tokens, change(risk, net_probability=3), change(other, net_probability=3))
        monkeypatch.setattr(plans, "_refresh", pause_before_second)
        first = asyncio.create_task(execute(client, auth, tokens, plan, confirmed=True))
        try:
            await asyncio.wait_for(reached.wait(), timeout=18)
            assert (await db_session.scalar(select(func.count()).select_from(PluginReceipt))) == 1
            if concurrent == "revoke":
                response = await client.post(auth.root + f"/{link.id}/disconnect", headers=auth.headers)
                assert response.status_code == 204
            else:
                second = await execute(client, auth, tokens, plan, confirmed=True)
                assert second["structuredContent"]["state"] == "complete"
        finally:
            release.set()
            result = await first
        await db_session.refresh(risk)
        await db_session.refresh(other)
        expected = 1 if concurrent == "revoke" else 2
        assert risk.net_probability == 3 and other.net_probability == (2 if expected == 1 else 3)
        assert (await db_session.scalar(select(func.count()).select_from(PluginReceipt))) == expected
        assert (await db_session.scalar(select(func.count()).select_from(ActivityLog))) == expected
        if concurrent == "revoke":
            assert result["isError"] and "structuredContent" not in result
        else:
            assert result == second


async def test_proof_expiring_during_service_call_prevents_commit(
    client_factory, deployment, two_units, db_session, monkeypatch
):
    from app.integrations.mcp import effects

    auth, risk, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, change(risk, net_probability=3))
        real = effects.commit_service_boundary

        async def late(db, *, boundary):
            await real(db, boundary=boundary)
            monkeypatch.setattr(effects, "utc_now", lambda: utc_now() + timedelta(seconds=62))

        monkeypatch.setattr(effects, "commit_service_boundary", late)
        progress = await execute(client, auth, tokens, plan, confirmed=True)
        assert progress["structuredContent"]["state"] == "stale"
        assert not await db_session.scalar(select(PluginReceipt))
        assert not await db_session.scalar(select(ActivityLog))
        await db_session.refresh(risk)
        assert risk.net_score == 4


async def test_audit_sink_interruption_never_repeats_a_business_commit(
    client_factory, deployment, two_units, db_session, monkeypatch
):
    from unittest.mock import Mock

    from app.integrations.mcp import plans
    from app.models import PluginEvent

    auth, risk, _ = two_units
    sink = Mock()
    sink.info.side_effect = RuntimeError("Synthetic sink offline")
    monkeypatch.setattr(plans, "get_audit_logger", lambda: sink)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        plan = await prepare(client, auth, tokens, change(risk, net_probability=3))
        progress = await execute(client, auth, tokens, plan, confirmed=True)
        assert progress["structuredContent"]["state"] == "complete"
        assert (await execute(client, auth, tokens, plan)) == progress
        assert (await db_session.scalar(select(func.count()).select_from(ActivityLog))) == 1
        assert (await db_session.scalar(select(func.count()).select_from(PluginReceipt))) == 1
        delivery = await db_session.scalar(select(PluginEvent).where(PluginEvent.operation == "plan.audit_forward"))
        assert delivery.outcome == "failed" and delivery.target == plan["plan_id"]
        sink.info.assert_called_once()
