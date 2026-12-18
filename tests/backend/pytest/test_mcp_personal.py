"""The caller's preferences, personal inbox and separately authorized reminder trigger."""

import pytest
from sqlalchemy import select

from app.models import Notification
from app.models.notification import NotificationType
from tests.backend.pytest import mcp_support, test_mcp_reads
from tests.backend.pytest.factories import create_test_kri, create_test_risk
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import execute, prepare
from tests.backend.pytest.test_mcp_reads import read

deployment = mcp_support.deployment
two_units = test_mcp_reads.two_units
pytestmark = pytest.mark.asyncio


def notification(user, label, risk=None):
    return Notification(
        user_id=user.id,
        title=label,
        message="A synthetic note",
        type=NotificationType.APPROVAL_PENDING,
        resource_type="risk" if risk else None,
        resource_id=risk.id if risk else None,
    )


async def routine(client, auth, tokens, step):
    plan = await prepare(client, auth, tokens, step)
    assert plan["state"] == "waiting" and not plan["confirmation_required"], plan
    assert (await execute(client, auth, tokens, plan))["isError"]
    applied = await execute(client, auth, tokens, plan, presented=True)
    assert applied["structuredContent"]["state"] == "complete", applied
    assert applied == await execute(client, auth, tokens, plan)


async def test_personal_preferences_do_not_change_any_other_account(
    client_factory, deployment, two_units, db_session, test_user
):
    auth, _, _ = two_units
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        settings = action("preferences.update_preferences", {"theme": "dark", "language": "cs"})
        await routine(client, auth, tokens, settings)
        await apply_once(
            client,
            auth,
            tokens,
            action("notifications.put_notification_preferences", {"approval_pending": False, "kri_due_soon": False}),
        )
        for key, path in [
            ("preferences.get_preferences", "/preferences"),
            ("notifications.get_notification_preferences", "/notifications/preferences"),
        ]:
            direct = await client.get("/api/v1" + path, headers=auth.headers)
            assert direct.status_code == 200
            for surface in ("chatgpt", "codex"):
                result = await read(client, auth, tokens, key, surface=surface)
                assert result["structuredContent"]["evidence"] == direct.json()
            assert (await read(client, auth, tokens, key, {"user_id": test_user.id}))["isError"]
        await db_session.refresh(auth.user)
        await db_session.refresh(test_user)
        assert auth.user.preferred_language == "cs" and auth.user.preferred_theme == "dark"
        assert not auth.user.notification_preferences["approval_pending"]
        assert test_user.preferred_language == "en" and not test_user.notification_preferences


async def test_inbox_rechecks_exact_visible_set_and_ownership(
    client_factory, deployment, two_units, db_session, test_user
):
    auth, risk, hidden = two_units
    only = notification(auth.user, "Visible", risk)
    restricted = notification(auth.user, "Hidden target", hidden)
    other = notification(test_user, "Other person")
    db_session.add_all([only, restricted, other])
    await db_session.commit()
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        payload = (await read(client, auth, tokens, "notifications.list_notifications"))["structuredContent"][
            "evidence"
        ]
        assert payload["total"] == payload["unread_count"] == 1 and payload["items"][0]["title"] == only.title
        for row in (other, restricted):
            denied = await prepare(client, auth, tokens, action("notifications.mark_as_read", notification_id=row.id))
            assert denied["state"] == "blocked" and row.title not in str(denied)
        denied = await prepare(client, auth, tokens, action("notifications.trigger_kri_deadline_check"))
        assert denied["state"] == "blocked"
        for state in ("read", "unread"):
            await routine(client, auth, tokens, action(f"notifications.mark_as_{state}", notification_id=only.id))
            status = await read(client, auth, tokens, "notifications.get_unread_count")
            assert status["structuredContent"]["evidence"]["count"] == (0 if state == "read" else 1)
        mark = action("notifications.mark_all_as_read")
        earlier = await prepare(client, auth, tokens, mark)
        assert earlier["confirmation_required"]
        only.is_read = True
        newer = notification(auth.user, "New task")
        db_session.add(newer)
        await db_session.commit()
        result = await execute(client, auth, tokens, earlier, confirmed=True)
        assert result["structuredContent"]["state"] == "stale"
        await db_session.refresh(newer)
        assert not newer.is_read
        preview, _ = await apply_once(client, auth, tokens, mark)
        assert preview["changes"]["mark_as_read"]["after"] == [newer.title]
        for row in (other, restricted, newer):
            await db_session.refresh(row)
            assert row.is_read == (row is newer)


async def test_manual_kri_check_creates_the_reviewed_reminders_once(
    client_factory, deployment, db_session, test_user_cro, seed_risk_types
):
    await deployment.approve(db_session)
    auth = mcp_support.Authorization(deployment, await mcp_support.enrolled(db_session, test_user_cro))
    risk = await create_test_risk(db_session, owner_id=auth.user.id, department_id=auth.user.department_id)
    indicator = await create_test_kri(
        db_session, risk_id=risk.id, overrides={"current_value": 120, "lower_limit": 0, "upper_limit": 100}
    )
    async with client_factory(settings=deployment.settings) as client:
        tokens = await auth.link(client)
        step = action("notifications.trigger_kri_deadline_check")
        preview = await prepare(client, auth, tokens, step)
        assert preview["state"] == "waiting"
        assert not await db_session.scalar(select(Notification))
        effects, _ = await apply_once(client, auth, tokens, step)
        assert auth.user.name in effects["recipients"]
        saved = list(await db_session.scalars(select(Notification).where(Notification.resource_id == indicator.id)))
        assert len(saved) == effects["changes"]["deadline_check"]["after"]["notifications_created"] > 0
        assert all(row.user_id == auth.user.id for row in saved)
        repeat, _ = await apply_once(client, auth, tokens, step)
        assert repeat["changes"]["deadline_check"]["after"]["notifications_created"] == 0
        assert len(list(await db_session.scalars(select(Notification)))) == len(saved)
