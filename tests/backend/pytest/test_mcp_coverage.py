"""Public web baseline and the minimum comparison contract for issue 355."""

from dataclasses import replace

import pytest

from app.integrations.mcp.catalog import operations
from app.models import Department
from scripts.mcp_coverage import SURFACES, evidence_errors, inventory_errors, journeys, required_cases
from tests.backend.pytest.factories import create_test_risk


def test_every_web_operation_and_journey_is_classified():
    catalog, stories = operations(), journeys()
    assert inventory_errors(catalog, stories) == []
    assert inventory_errors(catalog[1:], stories)
    assert inventory_errors((*catalog, catalog[0]), stories)
    assert inventory_errors([replace(catalog[0], mode="unknown"), *catalog[1:]], stories)
    assert inventory_errors(catalog, [replace(stories[0], boundary=""), *stories[1:]])
    assert inventory_errors(catalog, stories[1:])
    assert inventory_errors([replace(catalog[0], action="different"), *catalog[1:]], stories)
    assert inventory_errors(
        [replace(op, mode="change") if op.action == "mock_login" else op for op in catalog], stories
    )
    cases = required_cases(catalog, stories)
    assert {"access.update_access_user/boundary", "story-56/boundary", "story-64/expected"} <= cases
    assert not any("mock_login" in case for case in cases)


def observation(surface, **kwargs):
    return {
        "case": "access.update_access_user/boundary",
        "surface": surface,
        "actor": "CRO",
        "profile": "native-required",
        "revision": "a" * 40,
        "environment": "postgres-release",
        "state": "no-delegation",
        "difference": "none",
        "version": "test-version",
        "status": "verified",
        "result": "refused",
        "effects": "unchanged",
        "evidence": f"test-run/{surface}",
        **kwargs,
    }


def test_comparison_requires_every_surface_and_current_evidence():
    rows = [observation(surface) for surface in SURFACES]
    cases = {rows[0]["case"]}
    revision = rows[0]["revision"]
    assert evidence_errors(cases, revision, rows) == []
    assert evidence_errors(cases, revision, rows[:1])
    assert evidence_errors(cases, revision, [*rows, rows[1]])
    assert evidence_errors(cases, revision, [*rows[:2], observation("codex", status="skipped")])
    assert evidence_errors(cases, revision, [*rows[:2], observation("codex", evidence=" ")])
    assert evidence_errors(cases, "b" * 40, rows)
    assert evidence_errors(cases | {"story-64/boundary"}, revision, rows)


@pytest.mark.parametrize(
    "change",
    [
        {"profile": "entra"},
        {"actor": "admin"},
        {"environment": "sqlite"},
        {"difference": "extra-identity-check"},
        {"state": "elevated"},
        {"effects": "committed"},
        {"result": "success"},
        {"evidence": "test-run/web"},
        {"version": None},
    ],
)
def test_independent_comparable_evidence(change):
    rows = [observation(surface) for surface in SURFACES]
    rows[2].update(change)
    assert evidence_errors({rows[0]["case"]}, rows[0]["revision"], rows)


def test_each_additional_variant_needs_its_own_complete_comparison():
    baseline = [observation(surface) for surface in SURFACES]
    variant = [
        observation(surface, variant="entra", profile="entra", evidence=f"other/{surface}") for surface in SURFACES
    ]
    cases = {baseline[0]["case"]}
    revision = baseline[0]["revision"]
    assert evidence_errors(cases, revision, baseline + variant) == []
    assert evidence_errors(cases, revision, variant)
    assert evidence_errors(cases, revision, baseline + variant[:1])


@pytest.mark.asyncio
async def test_scoped_web_risk_baseline(client_factory, db_session, test_user_employee, test_user, seed_risk_types):
    department = Department(name="Separate reporting unit", code="SEP")
    db_session.add(department)
    await db_session.flush()
    visible = await create_test_risk(
        db_session,
        department_id=test_user_employee.department_id,
        owner_id=test_user_employee.id,
        risk_id_code="R-PAR-A",
        name="Fixture visible",
    )
    hidden = await create_test_risk(
        db_session,
        department_id=department.id,
        owner_id=test_user.id,
        risk_id_code="R-PAR-B",
        name="Fixture restricted",
        overrides={"description": "Hidden field value"},
    )
    async with client_factory(current_user=test_user_employee) as client:
        records = await client.get("/api/v1/risks", params={"search": "Fixture", "limit": 1})
        assert records.status_code == 200
        assert records.json()["total"] == 1
        assert [x["risk_id_code"] for x in records.json()["items"]] == [visible.risk_id_code]
        assert hidden.name not in records.text
        assert department.name not in records.text
        detail = await client.get(f"/api/v1/risks/{visible.id}")
        assert detail.status_code == 200
        assert detail.json()["description"] == visible.description
        assert detail.json()["capabilities"]["can_read"] is True
        assert set(detail.json()["owner"]) == {"id", "name", "email"}
        assert "hashed_password" not in detail.text
        assert "entra_business_role" not in detail.text
        absent = await client.get("/api/v1/risks", params={"search": hidden.name})
        assert absent.json()["total"] == 0
        denied = await client.get(f"/api/v1/risks/{hidden.id}")
        missing = await client.get(f"/api/v1/risks/{hidden.id + 100}")
        assert denied.status_code == missing.status_code == 404
        assert hidden.description not in denied.text and hidden.name not in denied.text
        assert denied.json()["detail"] == missing.json()["detail"]
    async with client_factory(current_user=test_user) as client:
        records = await client.get("/api/v1/risks", params={"search": "Fixture"})
        assert records.json()["total"] == 2
        detail = await client.get(f"/api/v1/risks/{hidden.id}")
        assert detail.status_code == 200
        assert detail.json()["description"] == hidden.description
