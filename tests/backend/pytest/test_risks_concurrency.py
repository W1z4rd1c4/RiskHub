"""Concurrency tests for Risk ID generation."""

import asyncio
import os

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Department, User

_USING_POSTGRES = os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql")


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_concurrent_risk_creation_no_duplicates(
    async_engine,
    client_factory,
    test_user: User,
    test_department: Department,
    seed_risk_types,
):
    """
    Verify that 12 truly concurrent same-prefix risk creations all succeed with unique IDs.

    Exercises PostgreSQL transaction-scoped advisory locking per prefix without client throttling.
    """
    if not _USING_POSTGRES:
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL for true concurrent writes")

    session_maker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def independent_db():
        async with session_maker() as session:
            yield session

    burst_size = 12
    async with client_factory(current_user=test_user, db_override=independent_db) as ac:

        async def create_risk(i: int):
            return await ac.post(
                "/api/v1/risks",
                json={
                    "name": f"Concurrent Risk {i}",
                    "process": "CONCURRENCY",  # Same process = same prefix
                    "risk_type": "operational",
                    "description": f"Test risk {i} for concurrency",
                    "department_id": test_department.id,
                    "gross_probability": 3,
                    "gross_impact": 3,
                    "net_probability": 2,
                    "net_impact": 2,
                    "status": "active",
                },
            )

        # Fire all requests truly concurrently across independent DB sessions
        results = await asyncio.gather(*[create_risk(i) for i in range(burst_size)])

    # All should succeed (201 Created) with 0 HTTP 503 retries exhausted
    assert all(r.status_code != 503 for r in results), f"Unexpected 503s: {[r.status_code for r in results]}"
    for i, response in enumerate(results):
        assert response.status_code == 201, f"Request {i} failed: {response.text}"

    # All IDs should be unique
    risk_ids = [r.json()["risk_id_code"] for r in results]
    assert len(set(risk_ids)) == burst_size, f"Duplicate IDs found: {risk_ids}"

    # All should follow pattern CONC-RNN
    for rid in risk_ids:
        assert rid.startswith("CONC-R"), f"Unexpected ID format: {rid}"


@pytest.mark.asyncio
async def test_user_provided_id_collision_returns_409(
    auth_client: AsyncClient,
    test_user: User,
    test_department: Department,
    seed_risk_types,
):
    """Verify that user-provided duplicate IDs return 409, not retry."""
    # Create first risk with explicit ID
    response1 = await auth_client.post(
        "/api/v1/risks",
        json={
            "name": "First Custom ID Risk",
            "process": "TEST",
            "risk_type": "operational",
            "risk_id_code": "CUSTOM-R01",  # User-provided ID
            "description": "First risk",
            "department_id": test_department.id,
            "gross_probability": 3,
            "gross_impact": 3,
            "net_probability": 2,
            "net_impact": 2,
            "status": "active",
        },
    )
    assert response1.status_code == 201

    # Try to create second risk with same ID
    response2 = await auth_client.post(
        "/api/v1/risks",
        json={
            "name": "Duplicate Custom ID Risk",
            "process": "TEST",
            "risk_type": "operational",
            "risk_id_code": "CUSTOM-R01",  # Same ID - should fail
            "description": "Duplicate risk",
            "department_id": test_department.id,
            "gross_probability": 2,
            "gross_impact": 2,
            "net_probability": 1,
            "net_impact": 1,
            "status": "active",
        },
    )
    assert response2.status_code == 409
    assert "already exists" in response2.json()["detail"]
