"""Orphan capability flags advertise the same per-type requirements that resolution enforces.

The orphan list tells clients which fields a resolution needs (`requires_owner`,
`requires_risk`, `requires_department`). One per-type definition must drive both
that projection and the resolution plan, and the advertised flags must match what
a resolution request is actually refused or accepted for.
"""

import pytest
import pytest_asyncio

from app.models import OrphanedItem
from app.services._orphaned_items import OrphanResolutionRequest, build_resolution_plan
from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk

REQUIREMENT_FLAGS = ("requires_owner", "requires_risk", "requires_department")


@pytest_asyncio.fixture
async def pending_orphans(db_session, test_department, test_user_cro):
    risk = await create_test_risk(db_session, department_id=test_department.id, owner_id=None, risk_id_code="R-ORP-1")
    target_risk = await create_test_risk(
        db_session, department_id=test_department.id, owner_id=test_user_cro.id, risk_id_code="R-ORP-TARGET"
    )
    control = await create_test_control(db_session, department_id=test_department.id, owner_id=None)
    kri = await create_test_kri(db_session, risk_id=risk.id)
    orphans = {
        item_type: OrphanedItem(
            item_type=item_type, item_id=item_id, previous_owner_id=test_user_cro.id, status="pending"
        )
        for item_type, item_id in (("risk", risk.id), ("control", control.id), ("kri", kri.id))
    }
    db_session.add_all(orphans.values())
    await db_session.commit()
    return {"orphans": orphans, "target_risk": target_risk}


async def _advertised_requirements(client_factory, cro) -> dict[str, dict[str, bool]]:
    async with client_factory(user=cro) as client:
        response = await client.get("/api/v1/orphaned-items/")
    assert response.status_code == 200, response.text
    return {
        item["item_type"]: {flag: item["capabilities"][flag] for flag in REQUIREMENT_FLAGS} for item in response.json()
    }


async def _dry_run_repair(client_factory, admin, resolution: dict) -> int:
    async with client_factory(user=admin) as client:
        response = await client.post("/api/v1/admin/fix-orphans", json={"dry_run": True, "resolutions": [resolution]})
    assert response.status_code in {200, 400}, response.text
    return response.status_code


@pytest.mark.asyncio
async def test_orphan_list_advertises_the_resolution_plan_requirements(
    client_factory, db_session, test_user_cro, pending_orphans
):
    advertised = await _advertised_requirements(client_factory, test_user_cro)
    # A request each item type accepts; the plan built for it carries the
    # requirements that resolution enforces, read through the declared surface.
    valid_requests = {
        "risk": {"new_owner_id": test_user_cro.id},
        "control": {"new_owner_id": test_user_cro.id},
        "kri": {"target_risk_id": pending_orphans["target_risk"].id},
    }

    assert set(advertised) == {"risk", "control", "kri"}
    for item_type, flags in advertised.items():
        orphan = pending_orphans["orphans"][item_type]
        plan = await build_resolution_plan(
            db_session, OrphanResolutionRequest(orphan_id=orphan.id, **valid_requests[item_type])
        )
        assert plan.item_type == item_type
        assert flags == plan.requirements, item_type


@pytest.mark.asyncio
async def test_advertised_orphan_requirements_match_what_resolution_enforces(
    client_factory, test_user_cro, test_user_platform_admin, test_department, pending_orphans
):
    advertised = await _advertised_requirements(client_factory, test_user_cro)
    supplied = {
        "requires_owner": {"new_owner_id": test_user_cro.id},
        "requires_risk": {"target_risk_id": pending_orphans["target_risk"].id},
        "requires_department": {"department_id": test_department.id},
    }

    for item_type, orphan in pending_orphans["orphans"].items():
        flags = advertised[item_type]
        required = {field: value for flag, fields in supplied.items() if flags[flag] for field, value in fields.items()}
        accepted = await _dry_run_repair(client_factory, test_user_platform_admin, {"orphan_id": orphan.id, **required})
        assert accepted == 200, (item_type, required)

        # An advertised owner or risk requirement is enforced. A department is
        # derived from the new owner or target risk when omitted, so it is not
        # probed by omission.
        for flag in ("requires_owner", "requires_risk"):
            if not flags[flag]:
                continue
            omitted = {field: value for field, value in required.items() if field not in supplied[flag]}
            refused = await _dry_run_repair(
                client_factory, test_user_platform_admin, {"orphan_id": orphan.id, **omitted}
            )
            assert refused == 400, (item_type, flag)
