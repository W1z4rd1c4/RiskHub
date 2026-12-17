"""Protected operational views and commit-time side effects."""

import json

import pytest

from tests.backend.pytest import mcp_support, test_mcp_administration
from tests.backend.pytest.test_mcp_reads import read

pytestmark = pytest.mark.asyncio
deployment = mcp_support.deployment
principals = test_mcp_administration.principals


async def test_platform_telemetry_filters_raw_data_and_denies_business_principal(
    deployment, principals, client_factory, tmp_path, monkeypatch
):
    from app.core import logging

    sentinel = "synthetic-private-log-value"
    monkeypatch.setattr(logging, "get_log_directory", lambda: tmp_path)
    for name in ("app", "audit"):
        (tmp_path / (name + ".json.log")).write_text(
            json.dumps(
                {
                    "event": "update",
                    "entity_type": "user",
                    "level": "info",
                    "logger": sentinel,
                    "user_id": 88,
                    "other": sentinel,
                    "timestamp": "2026-03-01T10:10:10Z",
                    "request_id": sentinel,
                }
            )
            + "\n"
            + json.dumps({"event": "delete", "level": "info", "entity_type": "risk", "other": sentinel})
            + "\n"
            + json.dumps({"event": sentinel, "level": sentinel, "extra": sentinel})
            + "\n"
        )

    admin, business = principals["platform"], principals["cro"]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        denied = await business.link(client)
        for action in (
            "get_admin_console_capabilities",
            "get_system_health",
            "get_scheduler_status",
            "get_outbox_status",
            "get_system_stats",
            "get_technical_logs",
            "get_recent_logs",
            "get_audit_logs",
            "get_log_config",
            "list_quarterly_snapshots",
        ):
            operation = "admin." + action
            result = await read(client, admin, tokens, operation)
            assert not result["isError"], action
            visible = result["structuredContent"]["evidence"]
            assert sentinel not in str(visible) and "file_path" not in str(visible)
            if action in ("get_audit_logs", "get_recent_logs"):
                assert visible["entries"][0]["event"] == "update"
                assert visible["entries"][0]["level"] == "INFO"
                assert len(visible["entries"]) == visible["total_lines"] == 1
            if action == "get_system_health":
                assert visible["database_status"] == "connected"
                assert "installation_id" not in str(visible)
            assert (await read(client, business, denied, operation))["isError"], action
        for query in ({"lines": -1}, {"event_type": sentinel}):
            assert (await read(client, admin, tokens, "admin.get_audit_logs", query))["isError"]
        for subject, token in ((admin, tokens), (business, denied)):
            for locale in ("en", "cs"):
                docs = await read(client, subject, token, "admin.get_documentation", {"locale": locale})
                page = await client.get(
                    subject.origin + "/api/v1/admin/docs", params={"locale": locale}, headers=subject.headers
                )
                assert page.status_code == 200 and not docs["isError"]
                assert docs["structuredContent"]["evidence"] == page.json()


async def test_rotation_preview_is_inert_and_runtime_is_applied_once(
    deployment, principals, client_factory, monkeypatch
):
    from app.core import logging
    from tests.backend.pytest.test_mcp_business import action, apply_once
    from tests.backend.pytest.test_mcp_plans import prepare

    admin, business = principals["platform"], principals["cro"]
    changes = []
    monkeypatch.setattr(logging, "reconfigure_log_rotation", lambda **kwargs: changes.append(kwargs))
    monkeypatch.setattr(
        "app.api.v1.endpoints.admin.log_config.reconfigure_log_rotation",
        lambda **kwargs: pytest.fail("Premature runtime change"),
    )
    fields = {
        "app_log_rotation_size_mb": 57,
        "app_log_retention_count": 8,
        "audit_log_rotation_size_mb": 63,
        "audit_log_retention_count": 19,
    }
    change = action("admin.update_log_config", fields)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        denied = await business.link(client)
        before = (await read(client, admin, tokens, "admin.get_log_config"))["structuredContent"]["evidence"]
        assert (await prepare(client, business, denied, change))["state"] == "blocked"
        for more in ({"log_retention_count": 5}, {"other": 5}, {"app_log_retention_count": 0}):
            assert (await prepare(client, admin, tokens, action("admin.update_log_config", fields | more)))[
                "state"
            ] == "blocked"
        preview = await prepare(client, admin, tokens, change)
        assert preview["state"] == "waiting", preview
        assert changes == []
        assert before == (await read(client, admin, tokens, "admin.get_log_config"))["structuredContent"]["evidence"]
        applied, _ = await apply_once(client, admin, tokens, change)
        assert applied["changes"]["audit_log_retention_count"]["after"] == 19
        assert changes == [
            {
                "app_rotation_size_mb": 57,
                "app_retention_count": 8,
                "audit_rotation_size_mb": 63,
                "audit_retention_count": 19,
            }
        ]
        result = await client.get(admin.origin + "/api/v1/admin/logs/config", headers=admin.headers)
        assert result.json() == fields
        assert (await prepare(client, admin, tokens, change))["state"] == "blocked"


async def test_rotation_restores_previous_runtime_on_commit_failure(monkeypatch):
    from app.core import logging
    from app.integrations.mcp.platform import rotation
    from app.schemas.admin import LogConfig

    changes = []
    previous = logging.get_active_logging_config()
    monkeypatch.setattr(logging, "reconfigure_log_rotation", lambda **kwargs: changes.append(kwargs))
    monkeypatch.setattr(logging, "configure_logging_from_snapshot", lambda config: changes.append(config))
    with pytest.raises(RuntimeError, match="commit"):
        with rotation(
            LogConfig(
                app_log_rotation_size_mb=39,
                app_log_retention_count=8,
                audit_log_rotation_size_mb=50,
                audit_log_retention_count=15,
            )
        ):
            raise RuntimeError("commit")
    assert len(changes) == 2 and changes[-1] == previous


async def test_quarterly_capture_has_scoped_rows_and_no_duplicate_on_replay(
    client_factory, db_session, deployment, principals
):
    from sqlalchemy import func, select

    from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot
    from tests.backend.pytest.test_mcp_business import action, apply_once
    from tests.backend.pytest.test_mcp_plans import prepare

    admin, business = principals["platform"], principals["cro"]
    async with client_factory(settings=deployment.settings) as client:
        tokens, denied = await admin.link(client), await business.link(client)
        step = action("admin.capture_quarterly_snapshot", notes="Quarterly review")
        assert (await prepare(client, business, denied, step))["state"] == "blocked"
        assert (await prepare(client, admin, tokens, step))["state"] == "waiting"
        assert not await db_session.scalar(select(QuarterlyMetricSnapshot))
        preview, _ = await apply_once(client, admin, tokens, step)
        rows = (await db_session.scalars(select(QuarterlyMetricSnapshot))).all()
        assert len(rows) == 1 + preview["changes"]["department_count"]["after"]
        quarter = preview["changes"]["quarter"]["after"]
        assert all(
            r.quarter == quarter and r.notes == "Quarterly review" and r.captured_by_user_id == admin.user.id
            for r in rows
        )
        retrieved = await read(client, admin, tokens, "admin.get_quarterly_snapshot", {"quarter": quarter})
        assert retrieved["structuredContent"]["evidence"]["metrics"] == preview["changes"]["metrics"]["after"]
        update, _ = await apply_once(
            client, admin, tokens, action("admin.capture_quarterly_snapshot", notes="Refreshed")
        )
        assert update["changes"]["quarter"]["before"] == quarter
        assert await db_session.scalar(select(func.count()).select_from(QuarterlyMetricSnapshot)) == len(rows)


async def test_platform_can_revoke_one_named_connection_without_disabling_siblings(
    client_factory, deployment, principals, db_session
):
    from sqlalchemy import select

    from app.models.plugin import PluginEvent
    from tests.backend.pytest.test_mcp_business import action, apply_once
    from tests.backend.pytest.test_mcp_plans import prepare

    admin, business = principals["platform"], principals["cro"]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        first = await business.link(client)
        old = await read(client, admin, tokens, "admin.get_ai_connections")
        selected = next(row for row in old["structuredContent"]["evidence"] if row["email"] == business.user.email)
        sibling = await business.link(client)
        step = action("admin.disconnect_ai_connection", connection_id=selected["connection"])
        assert (await prepare(client, business, first, step))["state"] == "blocked"
        preview, _ = await apply_once(client, admin, tokens, step)
        assert selected["reference"] in preview["target"] and selected["email"] in preview["target"]
        assert (await mcp_support.invoke(client, business, first)).status_code == 401
        assert (await mcp_support.invoke(client, business, sibling)).status_code == 200
        assert (await prepare(client, admin, tokens, step))["state"] == "blocked"
        revocations = (
            await db_session.scalars(select(PluginEvent).where(PluginEvent.operation == "connection.admin_disconnect"))
        ).all()
        assert len(revocations) == 1 and revocations[0].surface == "codex"
        assert revocations[0].connection == selected["connection"]


async def test_linked_policy_only_narrows_and_shutdown_revokes_the_acting_link(
    client_factory, deployment, principals, db_session
):
    from sqlalchemy import func, select

    from app.models.plugin import PluginPolicy, PluginReceipt
    from tests.backend.pytest.test_mcp_business import action
    from tests.backend.pytest.test_mcp_plans import call, execute, prepare

    admin, business = principals["platform"], principals["cro"]
    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        worker = await business.link(client)
        schema = await call(client, admin, tokens, "describe", {"operation": "admin.configure_ai_integration"})
        assert schema["structuredContent"]["values"]["properties"]["action"]["const"] == "disable"
        assert "candidate" not in str(schema["structuredContent"])

        async def policy():
            return await db_session.get(PluginPolicy, 1, populate_existing=True)

        for operation, values in (
            ("admin.restrict_ai_access", {"blocked": ["module:vendors"]}),
            ("admin.configure_ai_integration", {"action": "disable"}),
        ):
            revision = (await policy()).revision
            step = action(operation, dict(values, revision=revision))
            for forbidden in ("enable", "approve"):
                wider = action("admin.configure_ai_integration", {"action": forbidden, "revision": revision})
                assert (await prepare(client, admin, tokens, wider))["state"] == "blocked"
            if values.get("action") == "disable":
                for blocked in ([], ["module:risks"]):
                    wider = action("admin.restrict_ai_access", {"revision": revision, "blocked": blocked})
                    assert (await prepare(client, admin, tokens, wider))["state"] == "blocked"
            assert (await prepare(client, business, worker, step))["state"] == "blocked"
            combined = await prepare(client, admin, tokens, step, action("admin.capture_quarterly_snapshot"))
            assert combined["state"] == "blocked" and 1 in combined["unavailable"]
            preview = await prepare(client, admin, tokens, step)
            assert preview["state"] == "waiting", preview
            assert (await execute(client, admin, tokens, preview, presented=True))["isError"]
            assert (await policy()).revision == revision
            assert (await execute(client, admin, tokens, preview, confirmed=True))["structuredContent"][
                "state"
            ] == "complete"
            assert (await policy()).revision == revision + 1
            if values.get("blocked"):
                assert (await read(client, business, worker, "vendors.list_vendors"))["isError"]
                assert not (await read(client, business, worker))["isError"]
                assert (await execute(client, admin, tokens, preview, confirmed=True))["isError"]
        assert await db_session.scalar(select(func.count()).select_from(PluginReceipt)) == 2
        for person, grant in ((admin, tokens), (business, worker)):
            assert (await mcp_support.invoke(client, person, grant)).status_code == 404
        assert (await client.get(admin.origin + "/api/v1/admin/ai-integration", headers=admin.headers)).json()[
            "state"
        ] == "disabled"
