"""Private administration uses the native delivery service and shared limiters."""

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.models import User
from app.models.local_auth import LocalAuthDelivery, LocalAuthGrant
from tests.backend.pytest import mcp_support
from tests.backend.pytest.mcp_support import Authorization, enrolled
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import prepare
from tests.backend.pytest.test_mcp_reads import read

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def native(tmp_path, native_context, db_session, monkeypatch):
    monkeypatch.setattr("app.integrations.mcp.qualification.installed_revision", lambda: mcp_support.TEST_REVISION)
    from app.models import InstallationIdentity

    installed = await db_session.scalar(select(InstallationIdentity))
    setup = mcp_support.Deployment(tmp_path / "personal.json", installed)
    setup.settings = setup.settings.model_copy(
        update={
            "local_auth_keyring_file": native_context.local_auth_keyring_file,
            "local_smtp_host": native_context.local_smtp_host,
            "local_smtp_sender": native_context.local_smtp_sender,
        }
    )
    await setup.approve(db_session)
    return setup


async def test_invitation_review_never_spends_delivery_budget_or_exposes_enrollment_material(
    client_factory, db_session, native, test_user_platform_admin, test_user_employee
):
    from app.main import app

    admin = Authorization(native, await enrolled(db_session, test_user_platform_admin))
    person = Authorization(native, await enrolled(db_session, test_user_employee))
    recipient = "invitee@example.com"
    async with client_factory(settings=native.settings) as client:
        tokens = await admin.link(client)
        worker = await person.link(client)
        step = action("users.invite", {"name": "Synthetic invitee", "email": recipient, "role_id": person.user.role_id})
        assert (await prepare(client, person, worker, step))["state"] == "blocked"
        for _ in range(3):
            preview = await prepare(client, admin, tokens, step)
            assert preview["state"] == "waiting"
            assert preview["steps"][0]["recipients"] == [recipient]
            assert "ciphertext" not in str(preview)
        assert not await db_session.scalar(select(User).where(User.email == recipient))
        assert not await db_session.scalar(select(LocalAuthDelivery))
        assert not await app.state.redis.keys("*invite-target*")
        sent, status = await apply_once(client, admin, tokens, step)
        assert sent["changes"]["delivery_status"]["after"] == "pending"
        created = await db_session.scalar(select(User).where(User.email == recipient))
        assert created and not created.is_active and not created.hashed_password
        assert created.local_enrollment_state == "invited"
        assert await db_session.scalar(select(func.count()).select_from(LocalAuthDelivery)) == 1
        for verb, expected in (("resend", "pending"), ("cancel", "cancelled")):
            step = action("users." + verb, {"reason": "Account administration"}, user_id=created.id)
            item, _ = await apply_once(client, admin, tokens, step)
            assert item["changes"]["delivery_status"]["after"] == expected
            identity = await read(client, admin, tokens, "users.status", {"user_id": created.id})
            evidence = identity["structuredContent"]["evidence"]
            assert evidence["delivery_status"] == expected and "authority_version" not in evidence
            assert "grant" not in str(evidence) and "ciphertext" not in str(evidence)
        assert await db_session.scalar(select(func.count()).select_from(LocalAuthDelivery)) == 2
        assert not await db_session.scalar(select(LocalAuthGrant).where(LocalAuthGrant.revoked_at.is_(None)))


async def test_reset_request_only_queues_one_message_and_keeps_current_link(
    client_factory, native, db_session, test_user_platform_admin, test_user_employee
):
    from tests.backend.pytest.mcp_support import invoke

    admin = Authorization(native, await enrolled(db_session, test_user_platform_admin))
    worker = Authorization(native, await enrolled(db_session, test_user_employee))
    async with client_factory(settings=native.settings) as client:
        tokens = await admin.link(client)
        personal = await worker.link(client)
        step = action("users.request_reset", {"reason": "Requested help"}, user_id=worker.user.id)
        assert (await prepare(client, worker, personal, step))["state"] == "blocked"
        preview, _ = await apply_once(client, admin, tokens, step)
        assert preview["recipients"] == [worker.user.email]
        assert await db_session.scalar(select(func.count()).select_from(LocalAuthDelivery)) == 1
        assert (await invoke(client, worker, personal)).status_code == 200
        details = await read(client, worker, personal, "auth.account_security")
        assert "mfa_enabled" in details["structuredContent"]["evidence"]


@pytest.mark.parametrize("surface", ["chatgpt", "codex"])
async def test_account_guidance_cannot_accept_or_prove_account_changes(
    client_factory, native, db_session, test_user_employee, test_user_platform_admin, surface
):
    from tests.backend.pytest.mcp_support import invoke

    user = Authorization(native, await enrolled(db_session, test_user_employee))
    admin = Authorization(native, await enrolled(db_session, test_user_platform_admin))
    async with client_factory(settings=native.settings) as client:
        ordinary, privileged = await user.link(client), await admin.link(client)

        async def open_screen(task, *, administrator=False, **extra):
            who, tokens = (admin, privileged) if administrator else (user, ordinary)
            res = await invoke(
                client, who, tokens, name="riskhub_trusted_screen", arguments={"task": task, **extra}, surface=surface
            )
            return res.json()["result"]

        for task in (
            "account",
            "password",
            "email",
            "enrollment",
            "multifactor",
            "replace_factor",
            "regenerate_codes",
            "reset",
            "recovery",
        ):
            result = (await open_screen(task))["structuredContent"]
            assert result["url"].startswith(user.origin + "/auth/local/")
            assert "?" not in result["url"] and "#" not in result["url"]
            assert not result["verified"] and result["state"] == "requires_person"
        for task in ("integration", "assisted_recovery"):
            assert (await open_screen(task))["isError"]
            guidance = (await open_screen(task, administrator=True))["structuredContent"]
            assert guidance["url"] == admin.origin + ("/users" if task == "assisted_recovery" else "/admin")
        assert (await open_screen("directory_exception", administrator=True))["isError"]
        assert (await open_screen("assisted_recovery", administrator=True, proof="invented"))["isError"]
        assert (await open_screen("password", url="https://invalid.example"))["isError"]
        assert not await db_session.scalar(select(LocalAuthGrant))
        assert not await db_session.scalar(select(LocalAuthDelivery))
        assert (await invoke(client, user, ordinary)).status_code == 200
