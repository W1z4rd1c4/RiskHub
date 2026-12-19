"""Stress tests for concurrency fixes and production security guardrails.

Concurrency stress tests require PostgreSQL because SQLite in test mode uses a
single in-memory connection and does not support true concurrent writes.
"""

import asyncio
import os

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.main import validate_settings_for_runtime
from app.models import Department, User

_USING_POSTGRES = os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql")


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_50_concurrent_risk_creations(
    async_engine,
    client_factory,
    test_user: User,
    test_department: Department,
    seed_risk_types,
):
    """50 simultaneous risk creations across 10 contending prefixes all succeed with unique IDs."""
    if not _USING_POSTGRES:
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL for true concurrent writes")

    session_maker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def independent_db():
        async with session_maker() as session:
            yield session

    # 10 prefixes x 5 concurrent writers exercises max_retries=5 contention across 50 simultaneous requests.
    prefixes = [
        "ALPHA",
        "BRAVO",
        "CHARLIE",
        "DELTA",
        "ECHO",
        "FOXTROT",
        "GOLF",
        "HOTEL",
        "INDIA",
        "JULIET",
    ]

    async with client_factory(current_user=test_user, db_override=independent_db) as ac:

        async def create_risk(i: int):
            return await ac.post(
                "/api/v1/risks",
                json={
                    "name": f"Stress Risk {i}",
                    "process": prefixes[i % len(prefixes)],
                    "risk_type": "operational",
                    "description": f"Stress test {i}",
                    "department_id": test_department.id,
                    "gross_probability": 3,
                    "gross_impact": 3,
                    "net_probability": 2,
                    "net_impact": 2,
                    "status": "active",
                },
            )

        results = await asyncio.gather(*[create_risk(i) for i in range(50)])

    successes = [r for r in results if r.status_code == 201]
    failures = [(r.status_code, r.text) for r in results if r.status_code != 201]
    assert len(successes) == 50, f"Only {len(successes)}/50 succeeded; failures={failures[:5]}"

    ids = [r.json()["risk_id_code"] for r in successes]
    assert len(set(ids)) == 50, f"Duplicate IDs found: {ids}"


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_20_concurrent_same_prefix_risk_creations(
    async_engine,
    client_factory,
    test_user: User,
    test_department: Department,
    seed_risk_types,
):
    """20 simultaneous risk creations on one prefix succeed with 0 HTTP 503s and unique IDs."""
    if not _USING_POSTGRES:
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL for true concurrent writes")

    session_maker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def independent_db():
        async with session_maker() as session:
            yield session

    async with client_factory(current_user=test_user, db_override=independent_db) as ac:

        async def create_risk(i: int):
            return await ac.post(
                "/api/v1/risks",
                json={
                    "name": f"Same-Prefix Burst Risk {i}",
                    "process": "BURST",
                    "risk_type": "operational",
                    "description": f"Same-prefix burst test {i}",
                    "department_id": test_department.id,
                    "gross_probability": 3,
                    "gross_impact": 3,
                    "net_probability": 2,
                    "net_impact": 2,
                    "status": "active",
                },
            )

        results = await asyncio.gather(*[create_risk(i) for i in range(20)])

    assert all(r.status_code != 503 for r in results), f"Unexpected 503s: {[r.status_code for r in results]}"
    successes = [r for r in results if r.status_code == 201]
    failures = [(r.status_code, r.text) for r in results if r.status_code != 201]
    assert len(successes) == 20, f"Only {len(successes)}/20 succeeded; failures={failures[:5]}"

    ids = [r.json()["risk_id_code"] for r in successes]
    assert len(set(ids)) == 20, f"Duplicate IDs found: {ids}"
    assert all(code.startswith("BURS-R") for code in ids), f"Unexpected prefix in IDs: {ids}"


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_20_concurrent_approval_requests(
    async_engine,
    client_factory,
    test_user_approval_requester: User,
    test_department: Department,
    seed_risk_types,
):
    """20 concurrent delete requests by a non-privileged requester should result in only 1 pending approval."""
    if not _USING_POSTGRES:
        pytest.skip("Requires PostgreSQL TEST_DATABASE_URL for true concurrent writes")

    session_maker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def independent_db():
        async with session_maker() as session:
            yield session

    async with client_factory(user=test_user_approval_requester, db_override=independent_db) as ac:
        create_response = await ac.post(
            "/api/v1/risks",
            json={
                "name": "Risk for concurrent delete",
                "process": "CONCURRENT_DELETE",
                "risk_type": "operational",
                "description": "Test",
                "department_id": test_department.id,
                "gross_probability": 3,
                "gross_impact": 3,
                "net_probability": 2,
                "net_impact": 2,
                "status": "active",
            },
        )
        assert create_response.status_code == 201, create_response.text
        risk_id = create_response.json()["id"]

        async def delete_risk():
            return await ac.delete(
                f"/api/v1/risks/{risk_id}",
                params={"reason": "Concurrent test"},
            )

        results = await asyncio.gather(*[delete_risk() for _ in range(20)])

    successes = [r for r in results if r.status_code == 202]
    conflicts = [r for r in results if r.status_code in {400, 409}]
    statuses = [r.status_code for r in results]

    # Exactly one request creates the pending approval; all racing duplicates fail closed with 400/409.
    assert len(successes) == 1, f"Expected 1 success, got {len(successes)}: {statuses}"
    assert len(conflicts) == 19, f"Expected 19 conflicts/already-pending, got {len(conflicts)}: {statuses}"


class TestProductionGuards:
    """Test production security guardrails enforced by validate_settings_for_runtime."""

    def test_production_forbids_mock_auth(self) -> None:
        settings = Settings(
            debug=False,
            mock_auth_enabled=True,
            secret_key="a-strong-random-production-secret-key-32-plus-bytes",
            database_url="postgresql+asyncpg://riskhub:pass@db:5432/riskhub",
            allowed_hosts=["riskhub.example.com"],
            cors_origins=["https://riskhub.example.com"],
        )
        with pytest.raises(RuntimeError, match="MOCK_AUTH_ENABLED"):
            validate_settings_for_runtime(settings)

    def test_production_rejects_weak_secret_key(self) -> None:
        settings = Settings(
            debug=False,
            mock_auth_enabled=False,
            secret_key="dev-secret-key-not-for-production-use",
            database_url="postgresql+asyncpg://riskhub:pass@db:5432/riskhub",
            allowed_hosts=["riskhub.example.com"],
            cors_origins=["https://riskhub.example.com"],
        )
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            validate_settings_for_runtime(settings)

    def test_production_rejects_wildcard_cors_and_allowed_hosts(self) -> None:
        wildcard_cors = Settings(
            debug=False,
            mock_auth_enabled=False,
            secret_key="a-strong-random-production-secret-key-32-plus-bytes",
            database_url="postgresql+asyncpg://riskhub:pass@db:5432/riskhub",
            allowed_hosts=["riskhub.example.com"],
            cors_origins=["*"],
        )
        with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
            validate_settings_for_runtime(wildcard_cors)

        wildcard_hosts = Settings(
            debug=False,
            mock_auth_enabled=False,
            secret_key="a-strong-random-production-secret-key-32-plus-bytes",
            database_url="postgresql+asyncpg://riskhub:pass@db:5432/riskhub",
            allowed_hosts=["*.example.com"],
            cors_origins=["https://riskhub.example.com"],
        )
        with pytest.raises(RuntimeError, match="ALLOWED_HOSTS"):
            validate_settings_for_runtime(wildcard_hosts)
