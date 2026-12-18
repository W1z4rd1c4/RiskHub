import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.global_config import GlobalConfig, clear_config_cache


@pytest.fixture(autouse=True)
def _isolate_public_config_cache():
    clear_config_cache()
    yield
    clear_config_cache()


@pytest.mark.asyncio
async def test_public_config_allowlisted_key(
    client_cro: AsyncClient,
    client_employee: AsyncClient,
    db_session: AsyncSession,
):
    """Test that allowlisted keys are accessible to any authenticated user."""
    # First, ensure the config exists (create if not)
    existing = await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == "kri_reminder_days_before"))
    config = existing.scalar_one_or_none()

    if not config:
        config = GlobalConfig(
            key="kri_reminder_days_before",
            value="3",
            value_type="int",
            category="kri",
            display_name="KRI Reminder Days Before",
            is_editable=True,
        )
        db_session.add(config)
        await db_session.commit()

    # Employee should be able to read allowlisted key
    response = await client_employee.get("/api/v1/riskhub/public-config/kri_reminder_days_before")
    assert response.status_code == 200
    assert response.json()["key"] == "kri_reminder_days_before"


@pytest.mark.asyncio
async def test_public_config_non_allowlisted_key_blocked(
    client_employee: AsyncClient,
    db_session: AsyncSession,
):
    """Test that non-allowlisted keys are blocked for non-CRO users."""
    # Create a non-allowlisted config key
    existing = await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == "internal_secret_key"))
    config = existing.scalar_one_or_none()

    if not config:
        config = GlobalConfig(
            key="internal_secret_key",
            value="secret_value",
            value_type="string",
            category="system",
            display_name="Internal Secret",
            is_editable=False,
        )
        db_session.add(config)
        await db_session.commit()

    # Employee should NOT be able to read non-allowlisted key
    response = await client_employee.get("/api/v1/riskhub/public-config/internal_secret_key")
    assert response.status_code == 403
    assert "not publicly accessible" in response.json()["detail"]


@pytest.mark.asyncio
async def test_public_config_cro_can_access_any_key(
    client_cro: AsyncClient,
    db_session: AsyncSession,
):
    """Test that CRO users can access any config key."""
    # Create a non-allowlisted config key
    existing = await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == "cro_secret_key"))
    config = existing.scalar_one_or_none()

    if not config:
        config = GlobalConfig(
            key="cro_secret_key",
            value="cro_secret_value",
            value_type="string",
            category="system",
            display_name="CRO Secret",
            is_editable=False,
        )
        db_session.add(config)
        await db_session.commit()

    # CRO should be able to read any key
    response = await client_cro.get("/api/v1/riskhub/public-config/cro_secret_key")
    assert response.status_code == 200
    assert response.json()["key"] == "cro_secret_key"


@pytest.mark.asyncio
async def test_public_config_nonexistent_key(
    client_cro: AsyncClient,
):
    """Test that nonexistent keys return 404."""
    response = await client_cro.get("/api/v1/riskhub/public-config/nonexistent_key_12345")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


@pytest.mark.asyncio
async def test_public_config_threshold_keys_accessible(
    client_employee: AsyncClient,
    db_session: AsyncSession,
):
    """Test that threshold keys are accessible to non-CRO users."""
    threshold_keys = [
        ("medium_risk_min_net_score", "5"),
        ("high_risk_min_net_score", "10"),
        ("critical_risk_min_net_score", "16"),
    ]

    # Create threshold configs if they don't exist
    for key, value in threshold_keys:
        existing = await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == key))
        if not existing.scalar_one_or_none():
            config = GlobalConfig(
                key=key,
                value=value,
                value_type="int",
                category="risk_thresholds",
                display_name=key.replace("_", " ").title(),
                is_editable=True,
            )
            db_session.add(config)
    await db_session.commit()

    # Verify employee can read all threshold keys
    for key, expected_value in threshold_keys:
        response = await client_employee.get(f"/api/v1/riskhub/public-config/{key}")
        assert response.status_code == 200, f"Failed to read {key}"
        data = response.json()
        assert data["key"] == key
        assert data["value"] == int(expected_value)  # Typed value conversion


@pytest.mark.asyncio
async def test_public_config_uses_shared_config_cache(
    client_employee: AsyncClient,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
):
    """Warm public-config reads hit the shared TTL cache with 0 global_config SQL queries."""
    config = GlobalConfig(
        key="kri_reminder_days_before",
        value="4",
        value_type="int",
        category="kri",
        display_name="KRI Reminder Days Before",
        is_editable=True,
    )
    db_session.add(config)
    await db_session.commit()

    sql_statements: list[str] = []

    def _capture(_conn, clauseelement, _multiparams, _params, _execution_options):
        sql_statements.append(str(clauseelement))

    event.listen(async_engine.sync_engine, "before_execute", _capture)
    try:
        first = await client_employee.get("/api/v1/riskhub/public-config/kri_reminder_days_before")
        first_queries = [stmt for stmt in sql_statements if "global_config" in stmt]
        sql_statements.clear()
        second = await client_employee.get("/api/v1/riskhub/public-config/kri_reminder_days_before")
        second_queries = [stmt for stmt in sql_statements if "global_config" in stmt]
    finally:
        event.remove(async_engine.sync_engine, "before_execute", _capture)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == {"key": "kri_reminder_days_before", "value": 4, "value_type": "int"}
    assert second.json() == first.json()
    assert len(first_queries) == 1
    assert second_queries == []


@pytest.mark.asyncio
async def test_public_config_total_assets_value_does_not_cache_uncommitted_row(
    client_employee: AsyncClient,
    db_session: AsyncSession,
):
    """Missing total_assets_value returns the canonical default without inserting or caching a phantom row."""
    from sqlalchemy import delete

    from app.services._config import lookup

    await db_session.execute(delete(GlobalConfig).where(GlobalConfig.key == "total_assets_value"))
    await db_session.commit()
    clear_config_cache()

    default_resp = await client_employee.get("/api/v1/riskhub/public-config/total_assets_value")
    assert default_resp.status_code == 200
    assert default_resp.json() == {
        "key": "total_assets_value",
        "value": 10_000_000_000,
        "value_type": "int",
    }
    assert "total_assets_value" not in lookup._config_entry_cache
    assert "total_assets_value" not in lookup._config_cache
    persisted = (
        await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == "total_assets_value"))
    ).scalar_one_or_none()
    assert persisted is None

    db_session.add(
        GlobalConfig(
            key="total_assets_value",
            value="25000000000",
            value_type="int",
            category="risk_thresholds",
            display_name="Total Assets Value",
            is_editable=True,
        )
    )
    await db_session.commit()

    # Without manually clearing cache, the newly persisted value must be read cleanly.
    live_resp = await client_employee.get("/api/v1/riskhub/public-config/total_assets_value")
    assert live_resp.status_code == 200
    assert live_resp.json() == {
        "key": "total_assets_value",
        "value": 25_000_000_000,
        "value_type": "int",
    }
