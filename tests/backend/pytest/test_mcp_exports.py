"""Public contract for personal, one-use native exports. No external delivery."""

import pytest

from app.integrations.mcp.catalog import operations
from tests.backend.pytest import mcp_support, test_mcp_reads, test_mcp_registers
from tests.backend.pytest.factories import create_test_risk
from tests.backend.pytest.test_mcp_plans import call

deployment = mcp_support.deployment
cro = test_mcp_registers.cro
two_units = test_mcp_reads.two_units
pytestmark = pytest.mark.asyncio

EXPORTS = [item for item in operations() if item.mode == "export"]


@pytest.mark.parametrize("op", EXPORTS, ids=lambda x: x.key)
async def test_csv_collection_matches_authorized_web_bytes_and_expires_after_use(
    client_factory, deployment, cro, db_session, seed_risk_types, op, monkeypatch
):
    from app.core.datetime_utils import utc_now

    # Fix only report metadata so both independently rendered files can be compared byte for byte.
    stamp = utc_now()
    for module in ("exports.issues", "excel"):
        monkeypatch.setattr(f"app.services._reporting.{module}.utc_now", lambda: stamp)
    await create_test_risk(db_session, owner_id=cro.user.id, department_id=cro.user.department_id)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        params = {"format": "csv"}
        if op.action == "download_vendor_annual_report":
            params["year"] = 2024
        if op.action == "export_risks":
            params["department_id"] = cro.user.department_id
        web = await client.get("/api/v1" + op.path, headers=cro.headers, params=params)
        assert web.status_code == 200, (op.key, web.status_code)
        assert web.headers["content-type"].startswith("text/csv")
        request = {"operation": op.key, "parameters": params}
        for surface in ("chatgpt", "codex"):
            response = await call(client, cro, tokens, "prepare_download", request, surface=surface)
            assert not response["isError"], op.key
            data = response["structuredContent"]
            key = data["download_id"]
            assert data["url"] == cro.origin + "/settings?tab=connections&download=" + key
            assert data["external_delivery"] is False
            path = cro.root + "/downloads/" + key
            preview = await client.get(path, headers=cro.headers)
            assert preview.status_code == 200
            assert preview.json()["filename"] in web.headers["content-disposition"]
            proof = {"proof": preview.json()["proof"]}
            actual = await client.post(path, headers=cro.headers, json=proof)
            assert actual.status_code == 200
            assert "no-store" in actual.headers["cache-control"]
            assert actual.content and actual.content == web.content, op.key
            assert (await client.post(path, headers=cro.headers, json=proof)).status_code == 404
            assert (await client.get(path, headers=cro.headers)).status_code == 404


async def test_personal_csv_is_cross_account_safe_and_not_a_change_or_forwarding_capability(
    client_factory, deployment, two_units, test_user, db_session
):
    from sqlalchemy import select

    from app.models import PluginPlan
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    auth, visible, hidden = two_units
    shown, concealed = visible.name, hidden.name
    other = Authorization(deployment, await enrolled(db_session, test_user))
    request = {"operation": "risks.export_risks", "parameters": {"format": "csv"}}
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        for arguments in (
            {**request, "recipients": ["test@example.invalid"]},
            {**request, "parameters": {"url": "https://example.invalid"}},
            {**request, "parameters": {"format": "xlsx"}},
            {"operation": "risks.list_risks"},
            {"operation": "risks.update_risk"},
        ):
            denied = await call(client, auth, tokens, "prepare_download", arguments)
            assert denied["isError"] and "structuredContent" not in denied
        assert await db_session.scalar(select(PluginPlan)) is None
        response = await call(client, auth, tokens, "prepare_download", request)
        assert not response["isError"]
        assert shown not in str(response) and concealed not in str(response)
        key = response["structuredContent"]["download_id"]
        path = auth.root + "/downloads/" + key
        for tool in ("execute_plan", "plan_status"):
            denied = await call(client, auth, tokens, tool, {"plan_id": key})
            assert denied["isError"]
        assert (await client.get(auth.root + "/plans/" + key, headers=auth.headers)).status_code == 404
        assert (await client.get(path, headers=other.headers)).status_code == 404
        preview = await client.get(path, headers=auth.headers)
        assert preview.status_code == 200 and "no-store" in preview.headers["cache-control"]
        proof = {"proof": preview.json()["proof"]}
        assert (
            await client.post(path, headers={**other.headers, "X-CSRF-Token": auth.csrf}, json=proof)
        ).status_code == 404
        assert (
            await client.post(path, headers={**auth.headers, "Origin": "https://example.invalid"}, json=proof)
        ).status_code == 403
        assert (
            await client.post(path, headers={**auth.headers, "X-CSRF-Token": "invalid"}, json=proof)
        ).status_code == 403
        assert (await client.post(path, headers=auth.headers, json={"proof": "a" * 64})).status_code == 404
        collected = await client.post(path, headers=auth.headers, json=proof)
        assert collected.status_code == 200
        assert shown in collected.text and concealed not in collected.text
        row = await db_session.get(PluginPlan, key, populate_existing=True)
        assert row.state == "downloaded" and row.material is None


@pytest.mark.parametrize("reason", ["permissions", "alias", "revocation", "expiry"])
async def test_export_is_reevaluated_before_collection(
    client_factory, deployment, two_units, db_session, test_user, test_user_cro, reason
):
    from sqlalchemy import select

    from app.core.datetime_utils import utc_now
    from app.models import Permission, PluginPlan
    from tests.backend.pytest.mcp_support import Authorization, enrolled

    auth, visible, hidden = two_units
    shown, concealed = visible.name, hidden.name
    role_id = auth.user.role_id
    if reason == "permissions":
        auth.user.role.name = "custom_reader"
    admin = Authorization(deployment, await enrolled(db_session, test_user))
    cro = Authorization(deployment, await enrolled(db_session, test_user_cro))
    request = {"operation": "reports.export_risks", "parameters": {"format": "csv"}}
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        response = await call(client, auth, tokens, "prepare_download", request)
        assert not response["isError"]
        key = response["structuredContent"]["download_id"]
        path = auth.root + "/downloads/" + key
        preview = await client.get(path, headers=auth.headers)
        assert preview.status_code == 200
        if reason == "expiry":
            row = await db_session.get(PluginPlan, key)
            row.expires_at = utc_now()
            await db_session.commit()
        elif reason == "permissions":
            ids = (
                await db_session.scalars(select(Permission.id).where(Permission.resource.not_in(["reports", "*"])))
            ).all()
            changed = await client.patch(
                f"/api/v1/riskhub/roles/{role_id}", json={"permission_ids": list(ids)}, headers=cro.headers
            )
            assert changed.status_code == 200
            # Test clients share a single identity map. A real request starts with a fresh actor.
            from app.services._auth_session_workflow.authority import lock_session_user

            await lock_session_user(db_session, user_id=auth.user.id)
            assert (await client.get("/api/v1/risks", headers=auth.headers)).status_code == 200
            assert (
                await client.get("/api/v1/reports/risks/export", params=request["parameters"], headers=auth.headers)
            ).status_code == 403
        elif reason == "alias":
            path_limits = test_mcp_reads.ADMIN + "/limits"
            revision = (await client.get(path_limits, headers=admin.headers)).json()["revision"]
            changed = await client.post(
                path_limits, headers=admin.headers, json={"revision": revision, "blocked": ["risks.export_risks"]}
            )
            assert changed.status_code == 200
        else:
            link = (await client.get(auth.root, headers=auth.headers)).json()["connections"][0]["connection"]
            assert (await client.post(auth.root + "/" + link + "/disconnect", headers=auth.headers)).status_code == 204
        refused = await client.post(path, headers=auth.headers, json={"proof": preview.json()["proof"]})
        assert refused.status_code == 404
        assert concealed not in refused.text and shown not in refused.text
        assert (await client.get(path, headers=auth.headers)).status_code == 404
        if reason in ("permissions", "alias"):
            for name in ("reports.export_risks", "risks.export_risks"):
                denied = await call(client, auth, tokens, "prepare_download", {**request, "operation": name})
                assert denied["isError"]


async def test_history_and_report_access_remain_distinct_from_platform_administration(
    client_factory, deployment, cro, test_user_platform_admin, db_session
):
    from tests.backend.pytest.mcp_support import Authorization, enrolled
    from tests.backend.pytest.test_mcp_reads import read
    from tests.backend.pytest.test_mcp_registers import create

    tech = Authorization(deployment, await enrolled(db_session, test_user_platform_admin))
    async with client_factory(settings=deployment.settings) as client:
        await create(client, cro, "vendor")
        for actor in (cro, tech):
            tokens = await actor.link(client)
            for op in (item for item in operations() if item.ticket == "389" and item.mode == "read"):
                params = {"limit": 1, "entity_type": ["vendor"]} if op.action == "list_activity_logs" else {}
                web = await client.get("/api/v1" + op.path, headers=actor.headers, params=params)
                if op.module == "activity_log":
                    assert web.status_code == (200 if actor is cro else 403)
                for surface in ("chatgpt", "codex"):
                    value = await read(client, actor, tokens, op.key, params, surface=surface)
                    if web.status_code == 200:
                        assert value["structuredContent"]["evidence"] == web.json()
                    else:
                        assert value["isError"] and "structuredContent" not in value


async def test_report_budget_cannot_be_reset_by_changing_client_link_or_alias(client_factory, deployment, two_units):
    auth, _, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        links = [await auth.link(client), await auth.link(client)]
        for position in range(6):
            key = ("risks.export_risks", "reports.export_risks")[position % 2]
            response = await call(
                client,
                auth,
                links[position % 2],
                "prepare_download",
                {"operation": key, "parameters": {"format": "csv"}},
                surface=("codex", "chatgpt")[position % 2],
            )
            assert response["isError"] == (position == 5)
        assert not (await test_mcp_reads.read(client, auth, links[1]))["isError"]


async def test_kri_export_uses_the_canonical_risk_source_right(client_factory, deployment, two_units):
    auth, _, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        for key in ("kris.export_kris", "reports.export_kris"):
            result = await call(
                client, auth, tokens, "prepare_download", {"operation": key, "parameters": {"format": "csv"}}
            )
            assert not result["isError"]


@pytest.mark.postgres
async def test_two_browser_collectors_receive_only_one_authorized_file(
    client_factory, deployment, async_engine, two_units, db_session
):
    import asyncio

    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models import PluginEvent

    if async_engine.dialect.name != "postgresql":
        pytest.skip("This serialization check needs independent PostgreSQL transactions")
    auth, _, _ = two_units
    sessions = async_sessionmaker(async_engine, expire_on_commit=False)

    async def independent_db():
        async with sessions() as db:
            yield db

    async with client_factory(settings=deployment.settings, db_override=independent_db) as client:
        tokens = await auth.link(client)
        request = {"operation": "risks.export_risks", "parameters": {"format": "csv"}}
        response = await call(client, auth, tokens, "prepare_download", request)
        identifier = response["structuredContent"]["download_id"]
        path = auth.root + "/downloads/" + identifier
        proof = (await client.get(path, headers=auth.headers)).json()["proof"]
        results = await asyncio.wait_for(
            asyncio.gather(*(client.post(path, headers=auth.headers, json={"proof": proof}) for _ in range(2))),
            timeout=15,
        )
        assert sorted(row.status_code for row in results) == [200, 404]
        assert sum("Synthetic claim" in row.text for row in results) == 1
        completed = (
            select(func.count())
            .select_from(PluginEvent)
            .where(PluginEvent.outcome == "downloaded", PluginEvent.target == identifier)
        )
        assert await db_session.scalar(completed) == 1
