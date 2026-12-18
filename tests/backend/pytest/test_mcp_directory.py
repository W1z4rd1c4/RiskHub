"""Simulated installed Entra provider, real SSO and MCP HTTP paths."""

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.models import User
from app.schemas.directory import DirectoryUserRead
from app.services.directory_provider_service import DirectoryProviderService, DirectoryUserNotFoundError
from tests.backend.pytest import mcp_support
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import execute, prepare
from tests.backend.pytest.test_mcp_reads import read

pytestmark = pytest.mark.asyncio
deployment = mcp_support.deployment


@pytest_asyncio.fixture
async def directory(monkeypatch, db_session, deployment, test_user_platform_admin):
    admin = await mcp_support.setup_entra(deployment, db_session, test_user_platform_admin)
    uid = admin.user.external_id
    target = str(uuid4())
    people = {
        uid: DirectoryUserRead(
            external_id=uid, display_name=admin.user.name, email=admin.user.email, account_enabled=True, source="graph"
        ),
        target: DirectoryUserRead(
            external_id=target,
            display_name="Example employee",
            email="staff@example.com",
            account_enabled=True,
            source="graph",
        ),
    }

    async def get_user(self, external_id):
        if external_id not in people:
            raise DirectoryUserNotFoundError("Synthetic")
        return people[external_id]

    async def search(self, *, query, limit, skip):
        return [p for p in people.values() if query in p.display_name][skip : skip + limit]

    monkeypatch.setattr(DirectoryProviderService, "get_user", get_user)
    monkeypatch.setattr(DirectoryProviderService, "search_users", search)
    return admin, target, people


async def test_directory_import_rechecks_identity_without_duplicate_or_provider_override(
    directory, client_factory, db_session, monkeypatch, test_user_employee
):
    admin, target, people = directory
    async with client_factory(settings=admin.deployment.settings) as client:
        await mcp_support.sign_in_entra(client, admin, monkeypatch)
        tokens = await admin.link(client)
        result = await read(client, admin, tokens, "directory.search_directory_users", {"q": "Example"})
        assert result["structuredContent"]["evidence"] == [people[target].model_dump()]
        detail = await read(client, admin, tokens, "directory.get_directory_user", {"oid": target})
        assert detail["structuredContent"]["evidence"] == people[target].model_dump()
        assert (await read(client, admin, tokens, "directory.get_directory_user", {"oid": str(uuid4())}))["isError"]
        step = action("directory.import_directory_user", {"role_id": test_user_employee.role_id}, oid=target)
        preview = await prepare(client, admin, tokens, step)
        assert preview["state"] == "waiting"
        people[target].display_name = "Renamed employee"
        outcome = await execute(client, admin, tokens, preview, confirmed=True)
        assert outcome["structuredContent"]["state"] == "stale"
        assert not await db_session.scalar(select(User).where(User.external_id == target))
        added, _ = await apply_once(client, admin, tokens, step)
        assert added["changes"]["directory_import"]["after"] == "created"
        assert added["target"] == "Renamed employee"
        user = await db_session.scalar(select(User).where(User.external_id == target))
        assert user and user.email == people[target].email
        refreshed, _ = await apply_once(
            client, admin, tokens, action("directory.import_directory_user", {}, oid=target)
        )
        assert refreshed["changes"]["directory_import"]["after"] == "updated"
        assert await db_session.scalar(select(func.count()).select_from(User).where(User.external_id == target)) == 1
        for refused in (
            action("directory.import_directory_user", {"role_id": admin.user.role_id}, oid=target),
            action("directory.import_directory_user", {}, oid=admin.user.external_id),
            action("users.update_user", {"email": "wrong@example.com"}, user_id=user.id),
            action("users.invite", {"name": "Legacy account", "email": "fake@example.com"}),
        ):
            assert (await prepare(client, admin, tokens, refused))["state"] == "blocked"


async def test_directory_status_preview_and_emergency_handoff(
    directory, client_factory, db_session, monkeypatch, test_user_employee
):
    admin, target, people = directory
    worker = test_user_employee
    worker.external_id = target
    worker.name = people[target].display_name
    worker.email = people[target].email
    await db_session.commit()
    async with client_factory(settings=admin.deployment.settings) as client:
        await mcp_support.sign_in_entra(client, admin, monkeypatch)
        tokens = await admin.link(client)
        for task, destination in (("directory_exception", "RiskHub"), ("reset", "organization_identity_provider")):
            reply = await mcp_support.invoke(
                client, admin, tokens, name="riskhub_trusted_screen", arguments={"task": task}
            )
            guide = reply.json()["result"]["structuredContent"]
            assert guide["destination"] == destination and not guide["verified"]
            if task == "reset":
                assert "url" not in guide
        checked, _ = await apply_once(client, admin, tokens, action("admin.check_all_directory_users"))
        assert len(checked["changes"]["directory_check"]["after"]) == 2
        people[target].account_enabled = False
        step = action("admin.check_directory_user_status", user_id=worker.id)
        assert (await prepare(client, admin, tokens, step))["state"] == "waiting"
        assert await db_session.scalar(select(User.is_active).where(User.id == worker.id))
        single, _ = await apply_once(client, admin, tokens, step)
        assert single["changes"]["directory_check"]["after"][0]["status"] == "deprovisioned"
        assert not await db_session.scalar(select(User.is_active).where(User.id == worker.id))
