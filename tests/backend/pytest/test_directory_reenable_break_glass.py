"""A directory-deprovisioned user is re-enabled only under an active break-glass grant.

Both user-update adapters (the legacy users PATCH and the access-management PATCH)
must refuse reactivation of a directory-linked user that the directory sync
deprovisioned, and must allow it while a break-glass grant is active.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.models import User
from app.services.ad_deprovision_service import ADDeprovisionService

DIRECTORY_REENABLE_REFUSAL = "Directory-deprovisioned users require break-glass enable before reactivation."
UPSTREAM_ELIGIBILITY_REFUSAL = "Account cannot resume until upstream eligibility and enrollment are satisfied"
# Which rule refuses is part of the contract: the users PATCH applies the directory
# lifecycle rule; the access PATCH checks upstream eligibility first. Asserting the
# exact refusal keeps each rule observable, so neither can silently stop honouring
# the break-glass expiry while the other still returns 403.
EXPECTED_REFUSAL = {
    "/api/v1/users": DIRECTORY_REENABLE_REFUSAL,
    "/api/v1/access/users": UPSTREAM_ELIGIBILITY_REFUSAL,
}


@pytest.fixture(params=["hybrid_dev", "microsoft_sso", "native"])
def identity_settings(request):
    native = request.param == "native"
    return Settings(
        _env_file=None,
        debug=True,
        mock_auth_enabled=False,
        auth_mode="password" if native else request.param,
        directory_provider="none" if native else "graph",
    )


@pytest.fixture(params=["/api/v1/users", "/api/v1/access/users"])
def user_update_path(request):
    return request.param


@pytest_asyncio.fixture
async def directory_deprovisioned_user(db_session, test_user_employee):
    test_user_employee.external_id = "oid-directory-deprovisioned"
    test_user_employee.is_active = False
    test_user_employee.directory_sync_status = "directory_disabled"
    test_user_employee.deprovision_reason = ADDeprovisionService.DEPROVISION_REASON_DIRECTORY_DISABLED
    test_user_employee.break_glass_expires_at = None
    db_session.add(test_user_employee)
    await db_session.commit()
    return test_user_employee


async def _stored_active(async_engine, user_id: int) -> bool:
    # A separate session sees only what the request committed.
    async with async_sessionmaker(async_engine, expire_on_commit=False)() as session:
        user = await session.get(User, user_id)
        return bool(user.is_active)


async def _reenable(client_factory, *, actor, settings, path, target):
    async with client_factory(current_user=actor, settings=settings) as client:
        return await client.patch(f"{path}/{target.id}", json={"is_active": True})


@pytest.mark.asyncio
async def test_directory_deprovisioned_user_cannot_be_reenabled_without_break_glass(
    client_factory,
    async_engine,
    identity_settings,
    user_update_path,
    test_user_platform_admin,
    directory_deprovisioned_user,
):
    response = await _reenable(
        client_factory,
        actor=test_user_platform_admin,
        settings=identity_settings,
        path=user_update_path,
        target=directory_deprovisioned_user,
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == EXPECTED_REFUSAL[user_update_path]
    assert await _stored_active(async_engine, directory_deprovisioned_user.id) is False


@pytest.mark.asyncio
async def test_directory_deprovisioned_user_can_be_reenabled_under_active_break_glass(
    client_factory,
    async_engine,
    db_session,
    identity_settings,
    user_update_path,
    test_user_platform_admin,
    directory_deprovisioned_user,
):
    directory_deprovisioned_user.break_glass_expires_at = utc_now() + timedelta(hours=1)
    db_session.add(directory_deprovisioned_user)
    await db_session.commit()

    response = await _reenable(
        client_factory,
        actor=test_user_platform_admin,
        settings=identity_settings,
        path=user_update_path,
        target=directory_deprovisioned_user,
    )

    assert response.status_code == 200, response.text
    assert await _stored_active(async_engine, directory_deprovisioned_user.id) is True


@pytest.mark.asyncio
async def test_expired_break_glass_does_not_reenable_directory_deprovisioned_user(
    client_factory,
    async_engine,
    db_session,
    identity_settings,
    user_update_path,
    test_user_platform_admin,
    directory_deprovisioned_user,
):
    directory_deprovisioned_user.break_glass_expires_at = utc_now() - timedelta(minutes=1)
    db_session.add(directory_deprovisioned_user)
    await db_session.commit()

    response = await _reenable(
        client_factory,
        actor=test_user_platform_admin,
        settings=identity_settings,
        path=user_update_path,
        target=directory_deprovisioned_user,
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == EXPECTED_REFUSAL[user_update_path]
    assert await _stored_active(async_engine, directory_deprovisioned_user.id) is False
