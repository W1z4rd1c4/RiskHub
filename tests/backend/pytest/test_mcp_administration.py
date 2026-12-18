"""Public MCP comparisons for administration. Exercise real identities and both client surfaces."""

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models import Permission, Role, User
from tests.backend.pytest import mcp_support
from tests.backend.pytest.mcp_support import Authorization, enrolled
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import prepare
from tests.backend.pytest.test_mcp_reads import read

deployment = mcp_support.deployment
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def principals(deployment, db_session, test_user_employee, test_user_platform_admin, test_user_cro):
    await deployment.approve(db_session)
    return {
        label: Authorization(deployment, await enrolled(db_session, user))
        for label, user in (
            ("employee", test_user_employee),
            ("platform", test_user_platform_admin),
            ("cro", test_user_cro),
        )
    }


@pytest.mark.parametrize("role", ["employee", "platform", "cro"])
async def test_named_pickers_rosters_and_capabilities_follow_the_web_contract(
    client_factory, deployment, principals, role
):
    from app.integrations.mcp.catalog import operations

    actor = principals[role]
    worker = principals["employee"].user
    admin = principals["platform"].user
    async with client_factory(settings=deployment.settings) as client:
        tokens = await actor.link(client)
        for op in (item for item in operations() if item.ticket == "392"):
            path = op.path.format(user_id=worker.id)
            params = {"user_id": worker.id} if "{user_id}" in op.path else {}
            query = {"q": worker.name} if op.action == "lookup_users" else {}
            web = await client.get("/api/v1" + path, headers=actor.headers, params=query)
            assert web.status_code in {200, 403, 404}, (op.key, web.status_code)
            for surface in ("chatgpt", "codex"):
                result = await read(client, actor, tokens, op.key, {**params, **query}, surface=surface)
                if web.status_code != 200:
                    assert result["isError"] and "structuredContent" not in result, op.key
                    continue
                assert not result["isError"], op.key
                baseline = web.json()
                data = result["structuredContent"]["evidence"]
                if op.action == "get_shell_summary":
                    baseline.pop("generated_at")
                    data.pop("generated_at")
                assert data == baseline, op.key
                if role != "platform" and op.module == "access":
                    assert admin.email not in str(data)
        if role != "platform":
            for key in ("access.list_access_users", "access.list_department_access_users", "access.list_access_roles"):
                result = await read(client, actor, tokens, key)
                assert admin.email not in str(result) and admin.role.display_name not in str(result)
            denied = await read(client, actor, tokens, "users.get_user", {"user_id": admin.id})
            web = await client.get(f"/api/v1/users/{admin.id}", headers=actor.headers)
            assert denied["isError"] == (web.status_code != 200)


async def test_role_changes_show_permission_scope_and_require_confirmation_and_fresh_grants(
    client_factory, deployment, principals, db_session
):
    cro = principals["cro"]
    employee = principals["employee"]
    first = await db_session.scalar(
        select(Permission).where(Permission.resource == "risks", Permission.action == "read")
    )
    second = await db_session.scalar(
        select(Permission).where(Permission.resource == "vendors", Permission.action == "read")
    )
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        values = {"name": "synthetic_reader", "display_name": "Synthetic Reader", "permission_ids": [first.id]}
        preview, _ = await apply_once(client, cro, tokens, action("riskhub.create_role", values))
        assert "risks:read" in str(preview)
        role = await db_session.scalar(select(Role).where(Role.name == values["name"]))
        assert role and role.is_active
        duplicate = action("riskhub.create_role", values)
        assert (await prepare(client, cro, tokens, duplicate))["state"] == "blocked"
        edited = action("riskhub.update_role", {"permission_ids": [second.id]}, id=role.id)
        review, _ = await apply_once(client, cro, tokens, edited)
        assert review["changes"]["permissions"] == {"before": ["risks:read"], "after": ["vendors:read"]}
        for verb in ("delete", "restore"):
            await apply_once(client, cro, tokens, action(f"riskhub.{verb}_role", id=role.id))
            await db_session.refresh(role)
            assert role.is_active == (verb == "restore")
        for blocked in (
            action("riskhub.update_role", {"permission_ids": [first.id, second.id]}, id=cro.user.role_id),
            action("access.update_access_user", {"role_id": role.id}, user_id=cro.user.id),
            action(
                "access.update_access_user", {"role_id": principals["platform"].user.role_id}, user_id=employee.user.id
            ),
        ):
            assert (await prepare(client, cro, tokens, blocked))["state"] == "blocked"


async def test_cro_and_platform_actions_are_indivisible_and_cannot_widen_own_access(
    client_factory, deployment, principals, db_session, test_user_risk_manager
):
    from tests.backend.pytest.mcp_support import invoke

    cro, admin, employee = (principals[k] for k in ("cro", "platform", "employee"))
    uid, new_role = employee.user.id, test_user_risk_manager.role_id
    original = employee.user.role_id
    async with client_factory(settings=deployment.settings) as client:
        manager = await cro.link(client)
        platform = await admin.link(client)
        personal = await employee.link(client)
        mixed = action("access.update_access_user", {"role_id": new_role, "is_active": False}, user_id=uid)
        for actor, tokens in ((cro, manager), (admin, platform), (employee, personal)):
            assert (await prepare(client, actor, tokens, mixed))["state"] == "blocked"
            self_grant = action("access.update_access_user", {"access_scope": "global"}, user_id=actor.user.id)
            assert (await prepare(client, actor, tokens, self_grant))["state"] == "blocked"
        unchanged = await db_session.get(User, uid, populate_existing=True)
        assert unchanged.is_active and unchanged.role_id == original
        authorized = action("access.update_access_user", {"role_id": new_role}, user_id=uid)
        preview, _ = await apply_once(client, cro, manager, authorized)
        assert test_user_risk_manager.role.display_name in str(preview)
        identity = (await invoke(client, employee, personal)).json()["result"]["structuredContent"]
        assert identity["reauthenticate"]
        suspension = action(
            "access.update_access_user", {"is_active": False, "reason": "Temporary suspension"}, user_id=uid
        )
        await apply_once(client, admin, platform, suspension)
        assert (await invoke(client, employee, personal)).status_code == 401
        active = action("access.update_access_user", {"is_active": True, "reason": "Return to work"}, user_id=uid)
        await apply_once(client, admin, platform, active)
        assert (await invoke(client, employee, personal)).status_code == 401
        current = await db_session.get(User, uid, populate_existing=True)
        assert current.is_active and current.role_id == new_role


async def test_platform_session_revocation_ends_both_connections_and_old_browser(
    client_factory, deployment, principals, db_session
):
    from app.models import ActivityLog, PluginConnection
    from tests.backend.pytest.mcp_support import invoke
    from tests.backend.pytest.test_admin_sessions import _active_refresh_row

    admin, worker = principals["platform"], principals["employee"]
    uid = worker.user.id
    row = _active_refresh_row(user_id=uid, jti="test-revoke-linked")
    db_session.add(row)
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        links = [await worker.link(client), await worker.link(client)]
        op = "admin.revoke_user_session"
        step = action(op, user_id=uid)
        assert (await prepare(client, admin, tokens, action(op, user_id=admin.user.id)))["state"] == "blocked"
        assert (await prepare(client, worker, links[0], step))["state"] == "blocked"
        before = await read(client, admin, tokens, "admin.get_active_sessions")
        assert any(item["user_id"] == uid for item in before["structuredContent"]["evidence"])
        preview, _ = await apply_once(client, admin, tokens, step)
        assert preview["changes"]["active_sessions"] == {"before": 1, "after": 0}
        assert preview["changes"]["connected_applications"] == {"before": 2, "after": 0}
        for linked in links:
            assert (await invoke(client, worker, linked)).status_code == 401
        assert (await client.get("/api/v1/auth/me", headers=worker.headers)).status_code == 401
        active = select(PluginConnection).where(PluginConnection.user_id == uid, PluginConnection.revoked_at.is_(None))
        assert not await db_session.scalar(active)
        from app.models.activity_log import ActivityAction, ActivityEntityType

        # User log descriptions are intentionally redacted. Assert the canonical
        # action and identities, and verify that the refresh row was closed.
        audit = select(ActivityLog).where(
            ActivityLog.entity_id == uid,
            ActivityLog.actor_id == admin.user.id,
            ActivityLog.entity_type == ActivityEntityType.USER,
            ActivityLog.action == ActivityAction.UPDATE,
        )
        assert len(list(await db_session.scalars(audit))) == 1
        await db_session.refresh(row)
        assert row.revoked_at is not None


@pytest.mark.parametrize("kind", ["department", "risk_type"])
async def test_business_settings_lifecycle_and_current_version(
    client_factory, deployment, principals, db_session, kind
):
    from app.models import Department, RiskTypeConfig
    from tests.backend.pytest.test_mcp_plans import execute

    cro, tech = principals["cro"], principals["platform"]
    model = Department if kind == "department" else RiskTypeConfig
    label = "name" if kind == "department" else "display_name"
    code = "TST" if kind == "department" else "synthetic_risk"
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        other = await tech.link(client)
        create = action(f"riskhub.create_{kind}", {label: "Synthetic record", "code": code})
        assert (await prepare(client, tech, other, create))["state"] == "blocked"
        await apply_once(client, cro, tokens, create)
        record = await db_session.scalar(select(model).where(model.code == code))
        assert record
        uid = record.id
        step = action(f"riskhub.update_{kind}", {label: "Updated record"}, id=uid)
        before = await prepare(client, cro, tokens, step)
        assert before["state"] == "waiting"
        setattr(record, label, "Someone changed the label")
        await db_session.commit()
        failed = await execute(client, cro, tokens, before, confirmed=True)
        assert failed["structuredContent"]["state"] == "stale"
        preview, _ = await apply_once(client, cro, tokens, step)
        assert preview["changes"][label] == {"before": "Someone changed the label", "after": "Updated record"}
        for verb in ("delete", "restore"):
            await apply_once(client, cro, tokens, action(f"riskhub.{verb}_{kind}", id=uid))
            await db_session.refresh(record)
            assert record.is_active == (verb == "restore")


async def test_sensitive_inputs_absent_and_rejected_without_mutating_identity(
    client_factory, deployment, principals, db_session
):
    from tests.backend.pytest.test_mcp_plans import call

    admin, worker = principals["platform"], principals["employee"]
    uid = worker.user.id
    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        schema = (await call(client, admin, tokens, "describe", {"operation": "users.update_user"}))[
            "structuredContent"
        ]
        assert "password" not in str(schema).lower()
        for sensitive in ("password", "recent_auth_proof", "recovery_codes", "authority_version"):
            edit = action("users.update_user", {"name": "Must not save", sensitive: "invalid"}, user_id=uid)
            assert (await prepare(client, admin, tokens, edit))["state"] == "blocked"
        await db_session.refresh(worker.user)
        assert worker.user.name != "Must not save"
        edit = action("users.update_user", {"name": "Changed display name"}, user_id=uid)
        await apply_once(client, admin, tokens, edit)
        assert await db_session.scalar(select(User.name).where(User.id == uid)) == "Changed display name"
        await db_session.refresh(worker.user)
        current = await client.get(f"/api/v1/users/{uid}", headers=admin.headers)
        assert current.json()["name"] == "Changed display name"


async def test_policy_change_affects_new_submissions_and_blocks_self_grant(
    client_factory, deployment, principals, db_session, test_user_risk_manager
):
    from app.models import ApprovalRequest, ApprovalScenario, GlobalConfig

    cro, employee = principals["cro"], principals["employee"]
    config = GlobalConfig(
        key="review_window",
        value="3",
        value_type="int",
        category="business",
        display_name="Review window",
        is_editable=True,
        min_value=1,
        max_value=10,
    )
    policy = ApprovalScenario(
        key="protected_process_edit",
        display_name="Change a critical process",
        description="Test review",
        requires_approval=False,
        approver_roles=["risk_manager"],
    )
    db_session.add_all([config, policy])
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        personal = await employee.link(client)
        setting = action("riskhub.update_config", {"value": "5"}, key=config.key)
        assert (await prepare(client, employee, personal, setting))["state"] == "blocked"
        assert (await prepare(client, cro, tokens, action("riskhub.update_config", {"value": "55"}, key=config.key)))[
            "state"
        ] == "blocked"
        await apply_once(client, cro, tokens, setting)
        assert (await db_session.get(GlobalConfig, config.id, populate_existing=True)).value == "5"
        denied = action("riskhub.update_approval_scenario", {"approver_roles": ["risk_manager", "cro"]}, key=policy.key)
        assert (await prepare(client, cro, tokens, denied))["state"] == "blocked"
        change = action("riskhub.update_approval_scenario", {"requires_approval": True}, key=policy.key)
        await apply_once(client, cro, tokens, change)
        from tests.backend.pytest.test_mcp_registers import body

        values = body("process", cro.user, cif_override="yes", request_reason="Effect of approved policy")
        await apply_once(client, cro, tokens, action("processes.create_process", values), outcome="pending")
        submitted = await db_session.scalar(select(ApprovalRequest))
        assert submitted.scenario_key == policy.key
        for fields in ({"approver_roles": []}, {"approver_roles": ["risk_owner"]}, {"requires_approval": False}):
            attempt = action("riskhub.update_approval_scenario", fields, key=policy.key)
            assert (await prepare(client, cro, tokens, attempt))["state"] == "blocked"
        await db_session.refresh(policy)
        assert policy.requires_approval and policy.approver_roles == ["risk_manager"]
        previous = list(submitted.scenario_approver_roles)
        web = await client.patch(
            f"/api/v1/riskhub/approval-scenarios/{policy.key}", json={"approver_roles": ["cro"]}, headers=cro.headers
        )
        assert web.status_code == 200
        await db_session.refresh(submitted)
        assert submitted.scenario_approver_roles == previous


async def test_personal_reports_preserve_cross_department_and_inactive_but_conceal_admin(
    client_factory, deployment, principals, db_session, test_user_department_head, test_user_risk_manager
):
    from app.models import Department

    head = Authorization(deployment, await enrolled(db_session, test_user_department_head))
    cro, employee, platform = (principals[key] for key in ("cro", "employee", "platform"))
    separate = Department(name="Other division", code="OTH")
    db_session.add(separate)
    await db_session.flush()
    employee.user.manager_id = head.user.id
    test_user_risk_manager.manager_id = head.user.id
    test_user_risk_manager.department_id = separate.id
    test_user_risk_manager.is_active = False
    platform.user.manager_id = head.user.id
    await db_session.commit()
    for person in (employee.user, test_user_risk_manager, platform.user):
        await db_session.refresh(person)
    async with client_factory(settings=deployment.settings) as client:
        tokens = await head.link(client)
        manager = await cro.link(client)
        for surface in ("chatgpt", "codex"):
            personal = await read(
                client, head, tokens, "users.get_user_subordinates", {"user_id": head.user.id}, surface=surface
            )
            evidence = personal["structuredContent"]["evidence"]
            assert {u["email"] for u in evidence} == {employee.user.email, test_user_risk_manager.email}
            web = await client.get(f"/api/v1/users/{head.user.id}/subordinates", headers=head.headers)
            assert evidence == web.json()
            scoped = await read(client, head, tokens, "access.list_department_access_users", surface=surface)
            roster = scoped["structuredContent"]["evidence"]
            assert employee.user.email in str(roster)
            assert platform.user.email not in str(roster) and test_user_risk_manager.email not in str(roster)
            assert (
                await read(
                    client,
                    head,
                    tokens,
                    "access.list_department_access_users",
                    {"department_id": separate.id},
                    surface=surface,
                )
            )["isError"]
            hidden, missing = platform.user.id, 10000000
            denied = []
            for uid in (hidden, missing):
                web = await client.get(f"/api/v1/users/{uid}/subordinates", headers=cro.headers)
                assert web.status_code == 404
                denied.append(
                    await read(client, cro, manager, "users.get_user_subordinates", {"user_id": uid}, surface=surface)
                )
            assert denied[0] == denied[1] and denied[0]["isError"]


async def test_role_reductions_apply_at_commit_and_refresh_cannot_recover_a_removed_grant(
    client_factory, deployment, principals, db_session, monkeypatch
):
    from datetime import timedelta

    from app.core.datetime_utils import utc_now
    from tests.backend.pytest.mcp_support import invoke

    cro, worker = principals["cro"], principals["employee"]
    first = await db_session.scalar(
        select(Permission).where(Permission.resource == "risks", Permission.action == "read")
    )
    other = await db_session.scalar(
        select(Permission).where(Permission.resource == "vendors", Permission.action == "read")
    )
    async with client_factory(settings=deployment.settings) as client:
        admin = await cro.link(client)
        values = {"name": "dual_reader", "display_name": "Two registers", "permission_ids": [first.id, other.id]}
        await apply_once(client, cro, admin, action("riskhub.create_role", values))
        role = await db_session.scalar(select(Role).where(Role.name == "dual_reader"))
        await apply_once(
            client, cro, admin, action("access.update_access_user", {"role_id": role.id}, user_id=worker.user.id)
        )
        await db_session.refresh(worker.user)
        current = Authorization(deployment, worker.user)
        tokens = await current.link(client)
        assert not (await read(client, current, tokens, "vendors.list_vendors"))["isError"]
        from tests.backend.pytest.test_mcp_plans import execute

        # Removing and re-adding a right in the same second leaves the
        # effective permission set unchanged during the second preview.
        # A later confirmation must not manufacture a different effect.
        when = utc_now()
        monkeypatch.setattr("app.services.plugin_access.utc_now", lambda: when)

        def edit(ids):
            return action("riskhub.update_role", {"permission_ids": ids}, id=role.id)

        await apply_once(client, cro, admin, edit([first.id]))
        assert not (await read(client, current, tokens))["isError"]
        assert (await read(client, current, tokens, "vendors.list_vendors"))["isError"]
        restore = await prepare(client, cro, admin, edit([first.id, other.id]))
        assert restore["state"] == "waiting"
        when += timedelta(seconds=1)
        result = await execute(client, cro, admin, restore, confirmed=True)
        assert result["structuredContent"]["state"] == "complete"
        assert not (await read(client, current, tokens))["isError"]
        assert (await read(client, current, tokens, "vendors.list_vendors"))["isError"]
        rolled = await current.token(client, refresh=tokens["refresh_token"])
        assert rolled.status_code == 200
        renewed = rolled.json()
        assert (await read(client, current, renewed, "vendors.list_vendors"))["isError"]
        assert not (await read(client, current, renewed))["isError"]
        identity = (await invoke(client, current, renewed)).json()["result"]["structuredContent"]
        assert identity["reauthenticate"]
        # Sign-in claims carry seconds. A proof in the same second as a
        # role change is deliberately too old. Exercise a later sign-in.
        later = utc_now() + timedelta(seconds=5)
        monkeypatch.setattr("app.core.local_session.utc_now", lambda: later)
        monkeypatch.setattr("app.integrations.mcp.authority.utc_now", lambda: later)
        fresh = Authorization(deployment, worker.user)
        assert not (await read(client, fresh, await fresh.link(client), "vendors.list_vendors"))["isError"]


async def test_mixed_fields_combined_business_edits_and_protection_across_aliases(
    client_factory, deployment, principals, db_session, test_user_risk_manager
):
    from app.models import Department
    from app.models.plugin import PluginPolicy

    admin, cro, employee = (principals[k] for k in ("platform", "cro", "employee"))
    dept = Department(code="OTH", name="Other division")
    db_session.add(dept)
    await db_session.commit()
    uid = employee.user.id
    async with client_factory(settings=deployment.settings) as client:
        technical, business = await admin.link(client), await cro.link(client)
        for key in ("access.update_access_user", "users.update_user"):
            mixed = action(key, {"name": "Must not save", "department_id": dept.id}, user_id=uid)
            assert (await prepare(client, admin, technical, mixed))["state"] == "blocked"
            assert (await prepare(client, cro, business, mixed))["state"] == "blocked"
        assert await db_session.scalar(select(User.name).where(User.id == uid)) == employee.user.name
        values = {"access_scope": "global", "department_id": dept.id, "manager_id": test_user_risk_manager.id}
        step = action("access.update_access_user", values, user_id=uid)
        assert (await prepare(client, admin, technical, step))["state"] == "blocked"
        result, _ = await apply_once(client, cro, business, step)
        assert result["changes"]["manager_id"]["after"] == test_user_risk_manager.name
        assert result["changes"]["department_id"]["after"] == dept.name
        assert result["changes"]["access_scope"]["after"] == "global"
        assert employee.user.email in result["target"]
        assert (
            await prepare(
                client, cro, business, action("access.update_access_user", {"manager_id": cro.user.id}, user_id=uid)
            )
        )["state"] == "blocked"
        policy = await db_session.get(PluginPolicy, 1, populate_existing=True)
        changed = await client.post(
            "/api/v1/admin/ai-integration/limits",
            headers=admin.headers,
            json={"revision": policy.revision, "blocked": ["users.update_user"]},
        )
        assert changed.status_code == 200
        for key in ("access.update_access_user", "users.update_user"):
            edit = action(key, {"name": "Denied alias"}, user_id=uid)
            assert (await prepare(client, admin, technical, edit))["state"] == "blocked"
        assert await db_session.scalar(select(User.name).where(User.id == uid)) == employee.user.name


async def test_hidden_admin_as_manager_is_not_exposed_through_another_account(
    client_factory, deployment, principals, db_session, test_user_risk_manager
):
    admin, cro, employee = (principals[k] for k in ("platform", "cro", "employee"))
    employee.user.manager_id = admin.user.id
    await db_session.commit()
    await db_session.refresh(employee.user)
    async with client_factory(settings=deployment.settings) as client:
        technical, business = await admin.link(client), await cro.link(client)
        for actor, token in ((admin, technical), (cro, business)):
            visible = actor is admin
            for key in ("access.list_access_users", "access.list_department_access_users"):
                result = await read(client, actor, token, key)
                row = next(x for x in result["structuredContent"]["evidence"] if x["id"] == employee.user.id)
                assert row["manager_id"] == (admin.user.id if visible else None)
                assert row["manager_name"] == (admin.user.name if visible else None)
        for manager in (admin.user.id, 10000000):
            change = action("access.update_access_user", {"manager_id": manager}, user_id=test_user_risk_manager.id)
            assert (await prepare(client, cro, business, change))["state"] == "blocked"
            result = await client.patch(
                f"/api/v1/access/users/{test_user_risk_manager.id}", json={"manager_id": manager}, headers=cro.headers
            )
            assert result.status_code == 400 and result.json()["detail"] == "Invalid manager"
        assert not await db_session.scalar(select(User.manager_id).where(User.id == test_user_risk_manager.id))
