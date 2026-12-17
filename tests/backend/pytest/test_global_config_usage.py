"""
Tests for global_config usage in critical paths.

Validates that configuration values from global_config affect:
- Risk severity thresholds (is_high_risk_for_approval)
- KRI notification timing (deadline service)
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar

import pytest
from httpx import AsyncClient, Response
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import event, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.activity_logger import log_activity as real_log_activity
from app.core.permissions import (
    is_high_risk_for_approval,
    is_high_risk_for_approval_async,
)
from app.models import ActivityLog, Department, Risk, User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.global_config import (
    ConfigDefaults,
    GlobalConfig,
    build_risk_level_ranges,
    clear_config_cache,
    get_config_float,
    get_config_int,
    get_config_value,
)
from app.schemas.risk import RiskBriefForLink, RiskRead, RiskStatusEnum, RiskSummary
from app.services._kri_history.constants import REPORTING_GRACE_DAYS

RISK_THRESHOLD_ERROR = {
    "detail": [
        {
            "loc": ["body", "value"],
            "msg": "Risk thresholds must satisfy 1 <= medium < high < critical <= 25",
            "type": "value_error",
        }
    ]
}
POSTGRES_APPLICATION_NAME: ContextVar[str] = ContextVar(
    "postgres_application_name",
    default="issue125-observer-or-read",
)


def _independent_postgres_db_override(
    async_engine: AsyncEngine,
) -> Callable[[], AsyncIterator[AsyncSession]]:
    session_maker = async_sessionmaker(
        async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async def independent_db_session() -> AsyncIterator[AsyncSession]:
        async with session_maker() as session:
            application_name = POSTGRES_APPLICATION_NAME.get()
            await session.execute(
                text("SELECT set_config('application_name', :name, true)"),
                {"name": application_name},
            )
            await session.execute(text("SET LOCAL lock_timeout = '3s'"))
            try:
                yield session
            except BaseException:
                await session.rollback()
                raise

    return independent_db_session


async def _patch_with_application_name(
    client: AsyncClient,
    *,
    application_name: str,
    key: str,
    value: int,
) -> Response:
    token = POSTGRES_APPLICATION_NAME.set(application_name)
    try:
        return await client.patch(
            f"/api/v1/riskhub/config/{key}",
            json={"value": str(value)},
        )
    finally:
        POSTGRES_APPLICATION_NAME.reset(token)


async def _wait_for_second_threshold_request(
    observer: AsyncSession,
    *,
    second_application_name: str,
    second_audit_reached: asyncio.Event,
    timeout_seconds: float = 5,
) -> tuple[str, str | None]:
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    while asyncio.get_running_loop().time() < deadline:
        if second_audit_reached.is_set():
            return "both_audit", None
        await observer.execute(text("SELECT pg_stat_clear_snapshot()"))
        row = (
            (
                await observer.execute(
                    text(
                        "SELECT query, wait_event_type "
                        "FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND application_name = :application_name "
                        "AND state = 'active'"
                    ),
                    {"application_name": second_application_name},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is not None and row["wait_event_type"] == "Lock":
            return "lock_wait", str(row["query"])
        await asyncio.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {second_application_name} to reach audit or a PostgreSQL lock wait")


@pytest.fixture(autouse=True)
def clear_cache():
    """Clear config cache before each test."""
    clear_config_cache()
    yield
    clear_config_cache()


# ============================================================================
# Config Helper Tests
# ============================================================================


@pytest.mark.asyncio
async def test_get_config_value_returns_default_when_missing(
    db_session: AsyncSession,
):
    """Test that missing config key returns provided default."""
    result = await get_config_value(db_session, "nonexistent_key", "default_value")
    assert result == "default_value"


@pytest.mark.asyncio
async def test_get_config_value_returns_typed_value(
    db_session: AsyncSession,
):
    """Test that config value is returned with correct type."""
    # Insert a config value
    config = GlobalConfig(
        key="test_int_value",
        value="42",
        value_type="int",
        category="test",
        display_name="Test Int",
    )
    db_session.add(config)
    await db_session.commit()

    result = await get_config_value(db_session, "test_int_value", 0)
    assert result == 42
    assert isinstance(result, int)


@pytest.mark.asyncio
async def test_get_config_int_validates_type(
    db_session: AsyncSession,
):
    """Test that get_config_int returns int even if stored as string."""
    config = GlobalConfig(
        key="test_threshold",
        value="25",
        value_type="int",
        category="risk_thresholds",
        display_name="Test Threshold",
    )
    db_session.add(config)
    await db_session.commit()

    result = await get_config_int(db_session, "test_threshold", 15)
    assert result == 25
    assert isinstance(result, int)


@pytest.mark.asyncio
async def test_get_config_float_validates_type(
    db_session: AsyncSession,
):
    """Test that get_config_float returns float."""
    config = GlobalConfig(
        key="test_percentage",
        value="0.75",
        value_type="string",  # Even as string, should convert
        category="test",
        display_name="Test Percentage",
    )
    db_session.add(config)
    await db_session.commit()

    result = await get_config_float(db_session, "test_percentage", 0.80)
    assert result == 0.75
    assert isinstance(result, float)


# ============================================================================
# Risk Threshold Config Tests
# ============================================================================


async def _upsert_threshold_config(
    db_session: AsyncSession,
    *,
    key: str,
    value: int,
    display_name: str,
) -> GlobalConfig:
    result = await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == key))
    config = result.scalar_one_or_none()
    if config is None:
        config = GlobalConfig(
            key=key,
            value=str(value),
            value_type="int",
            category="risk_thresholds",
            display_name=display_name,
            min_value=1,
            max_value=25,
            is_editable=True,
        )
        db_session.add(config)
    else:
        config.value = str(value)
        config.value_type = "int"
        config.category = "risk_thresholds"
        config.display_name = display_name
        config.min_value = 1
        config.max_value = 25
        config.is_editable = True
    await db_session.commit()
    await db_session.refresh(config)
    return config


async def _seed_risk_threshold_configs(
    db_session: AsyncSession,
    *,
    medium: int = 5,
    high: int = 10,
    critical: int = 16,
) -> None:
    await _upsert_threshold_config(
        db_session,
        key="medium_risk_min_net_score",
        value=medium,
        display_name="Medium Risk Minimum Net Score",
    )
    await _upsert_threshold_config(
        db_session,
        key="high_risk_min_net_score",
        value=high,
        display_name="High Risk Minimum Net Score",
    )
    await _upsert_threshold_config(
        db_session,
        key="critical_risk_min_net_score",
        value=critical,
        display_name="Critical Risk Minimum Net Score",
    )
    clear_config_cache()


def test_ConfigDefaults_thresholds_match_seed_defaults():
    assert ConfigDefaults.MEDIUM_RISK_MIN_NET_SCORE == 5
    assert ConfigDefaults.HIGH_RISK_MIN_NET_SCORE == 10
    assert ConfigDefaults.CRITICAL_RISK_MIN_NET_SCORE == 16
    assert ConfigDefaults.MAX_NET_SCORE == 25


def test_risk_response_schemas_bound_computed_scores_to_max_net_score():
    from datetime import UTC, datetime

    now = datetime(2026, 5, 9, tzinfo=UTC)

    with pytest.raises(PydanticValidationError):
        RiskRead(
            risk_id_code="R-BOUNDS-READ",
            name="Bounds Read",
            process="Bounds",
            risk_type="operational",
            description="Bounds",
            gross_probability=5,
            gross_impact=5,
            net_probability=5,
            net_impact=5,
            gross_score=26,
            net_score=25,
            status=RiskStatusEnum.active,
            is_priority=False,
            id=1,
            created_at=now,
            updated_at=now,
        )

    with pytest.raises(PydanticValidationError):
        RiskSummary(
            id=1,
            risk_id_code="R-BOUNDS-SUMMARY",
            name="Bounds Summary",
            process="Bounds",
            risk_type="operational",
            description="Bounds",
            gross_score=25,
            gross_probability=5,
            gross_impact=5,
            net_score=26,
            status=RiskStatusEnum.active,
            is_priority=False,
        )

    with pytest.raises(PydanticValidationError):
        RiskBriefForLink(
            id=1,
            risk_id_code="R-BOUNDS-LINK",
            name="Bounds Link",
            process="Bounds",
            description="Bounds",
            gross_score=26,
            net_score=25,
            is_archived=False,
        )


@pytest.mark.asyncio
async def test_global_config_update_rejects_non_increasing_risk_thresholds(
    client_cro: AsyncClient,
    db_session: AsyncSession,
):
    await _seed_risk_threshold_configs(db_session, medium=5, high=10, critical=16)

    response = await client_cro.patch("/api/v1/riskhub/config/medium_risk_min_net_score", json={"value": "10"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "value"]


@pytest.mark.asyncio
async def test_threshold_update_uses_one_ordered_locked_tuple_query(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
):
    await _seed_risk_threshold_configs(db_session, medium=5, high=10, critical=16)
    executed_sql: list[str] = []

    def capture_statement(_conn, clauseelement, _multiparams, _params, _execution_options):
        executed_sql.append(str(clauseelement.compile(dialect=postgresql.dialect())))

    event.listen(async_engine.sync_engine, "before_execute", capture_statement)
    try:
        response = await client_cro.patch(
            "/api/v1/riskhub/config/high_risk_min_net_score",
            json={"value": "12"},
        )
    finally:
        event.remove(async_engine.sync_engine, "before_execute", capture_statement)

    assert response.status_code == 200, response.text
    locked_config_queries = [
        statement for statement in executed_sql if "FROM global_config" in statement and "FOR UPDATE" in statement
    ]
    assert len(locked_config_queries) == 1
    locked_tuple_query = locked_config_queries[0]
    assert "global_config.key IN (" in locked_tuple_query
    assert "ORDER BY global_config.key" in locked_tuple_query
    assert "global_config.key = " not in locked_tuple_query


@pytest.mark.asyncio
async def test_threshold_update_uses_defaults_without_creating_missing_peer_rows(
    client_cro: AsyncClient,
    db_session: AsyncSession,
):
    await _upsert_threshold_config(
        db_session,
        key="high_risk_min_net_score",
        value=10,
        display_name="High Risk Minimum Net Score",
    )

    response = await client_cro.patch(
        "/api/v1/riskhub/config/high_risk_min_net_score",
        json={"value": "12"},
    )
    category_response = await client_cro.get("/api/v1/riskhub/config/risk_thresholds")

    assert response.status_code == 200, response.text
    assert response.json()["value"] == "12"
    assert category_response.status_code == 200, category_response.text
    threshold_keys = {
        item["key"]
        for item in category_response.json()
        if item["key"]
        in {
            "medium_risk_min_net_score",
            "high_risk_min_net_score",
            "critical_risk_min_net_score",
        }
    }
    assert threshold_keys == {"high_risk_min_net_score"}


@pytest.mark.asyncio
async def test_non_threshold_update_keeps_single_row_lock_path(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
):
    config = GlobalConfig(
        key="non_threshold_single_row",
        value="3",
        value_type="int",
        category="test",
        display_name="Non-threshold Single Row",
        is_editable=True,
        min_value=1,
        max_value=10,
    )
    db_session.add(config)
    await db_session.commit()
    executed_sql: list[str] = []

    def capture_statement(_conn, clauseelement, _multiparams, _params, _execution_options):
        executed_sql.append(str(clauseelement.compile(dialect=postgresql.dialect())))

    event.listen(async_engine.sync_engine, "before_execute", capture_statement)
    try:
        response = await client_cro.patch(
            "/api/v1/riskhub/config/non_threshold_single_row",
            json={"value": "7"},
        )
    finally:
        event.remove(async_engine.sync_engine, "before_execute", capture_statement)

    assert response.status_code == 200, response.text
    locked_config_queries = [
        statement for statement in executed_sql if "FROM global_config" in statement and "FOR UPDATE" in statement
    ]
    assert len(locked_config_queries) == 1
    assert "global_config.key = " in locked_config_queries[0]
    assert "global_config.key IN (" not in locked_config_queries[0]


@pytest.mark.postgres
@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "first_key",
        "first_value",
        "second_key",
        "second_value",
        "expected_tuple",
        "loser_baseline",
    ),
    [
        pytest.param(
            "high_risk_min_net_score",
            15,
            "critical_risk_min_net_score",
            12,
            (5, 15, 16),
            16,
            id="high-acquires-first",
        ),
        pytest.param(
            "critical_risk_min_net_score",
            12,
            "high_risk_min_net_score",
            15,
            (5, 10, 12),
            10,
            id="critical-acquires-first",
        ),
    ],
)
async def test_concurrent_threshold_updates_serialize_the_complete_tuple(
    client_factory,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
    first_key: str,
    first_value: int,
    second_key: str,
    second_value: int,
    expected_tuple: tuple[int, int, int],
    loser_baseline: int,
):
    if async_engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locking is required for the threshold concurrency regression")

    await _seed_risk_threshold_configs(db_session, medium=5, high=10, critical=16)
    first_application_name = f"issue125-{first_key}-first"
    second_application_name = f"issue125-{second_key}-second"
    audit_reached = {
        first_application_name: asyncio.Event(),
        second_application_name: asyncio.Event(),
    }
    request_lock_timeouts: dict[str, str] = {}
    release_audit = asyncio.Event()

    async def pause_after_real_audit(*args, **kwargs):
        result = await real_log_activity(*args, **kwargs)
        session = kwargs["db"]
        application_name = await session.scalar(text("SELECT current_setting('application_name')"))
        request_lock_timeouts[str(application_name)] = str(
            await session.scalar(text("SHOW lock_timeout"))
        )
        audit_reached[str(application_name)].set()
        await asyncio.wait_for(release_audit.wait(), timeout=10)
        return result

    monkeypatch.setattr(
        "app.api.v1.endpoints.riskhub.global_config.log_activity",
        pause_after_real_audit,
    )
    independent_db_override = _independent_postgres_db_override(async_engine)
    session_maker = async_sessionmaker(
        async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    request_tasks: list[asyncio.Task[Response]] = []

    async with (
        session_maker() as observer,
        client_factory(user=test_user_cro, db_override=independent_db_override) as first_client,
        client_factory(user=test_user_cro, db_override=independent_db_override) as second_client,
    ):
        try:
            first_task = asyncio.create_task(
                _patch_with_application_name(
                    first_client,
                    application_name=first_application_name,
                    key=first_key,
                    value=first_value,
                ),
                name=first_application_name,
            )
            request_tasks.append(first_task)
            await asyncio.wait_for(audit_reached[first_application_name].wait(), timeout=5)

            second_task = asyncio.create_task(
                _patch_with_application_name(
                    second_client,
                    application_name=second_application_name,
                    key=second_key,
                    value=second_value,
                ),
                name=second_application_name,
            )
            request_tasks.append(second_task)
            interleaving, waiting_query = await _wait_for_second_threshold_request(
                observer,
                second_application_name=second_application_name,
                second_audit_reached=audit_reached[second_application_name],
            )
            release_audit.set()
            first_response, second_response = await asyncio.wait_for(
                asyncio.gather(first_task, second_task),
                timeout=10,
            )

            public_audit_response = await first_client.get(
                "/api/v1/activity-log",
                params={
                    "entity_type": "config",
                    "actor_id": test_user_cro.id,
                    "action": "update",
                },
            )
        finally:
            release_audit.set()
            unfinished_tasks = [task for task in request_tasks if not task.done()]
            for task in unfinished_tasks:
                task.cancel()
            if unfinished_tasks:
                cleanup = asyncio.gather(*unfinished_tasks, return_exceptions=True)
                try:
                    await asyncio.wait_for(asyncio.shield(cleanup), timeout=5)
                except TimeoutError:
                    cleanup.cancel()

    assert interleaving == "lock_wait"
    assert waiting_query is not None
    assert "FROM global_config" in waiting_query
    assert "ORDER BY global_config.key" in waiting_query
    assert "FOR UPDATE" in waiting_query
    assert sorted([first_response.status_code, second_response.status_code]) == [
        200,
        422,
    ]
    assert first_response.status_code == 200, first_response.text
    assert first_response.json()["value"] == str(first_value)
    assert second_response.status_code == 422, second_response.text
    assert second_response.json() == RISK_THRESHOLD_ERROR
    assert request_lock_timeouts[first_application_name] == "3s"
    assert public_audit_response.status_code == 200, public_audit_response.text

    async with session_maker() as fresh_session:
        persisted_configs = (
            (
                await fresh_session.execute(
                    select(GlobalConfig).where(
                        GlobalConfig.key.in_(
                            [
                                "medium_risk_min_net_score",
                                "high_risk_min_net_score",
                                "critical_risk_min_net_score",
                            ]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        persisted_by_key = {config.key: config for config in persisted_configs}
        fresh_audits = (
            (
                await fresh_session.execute(
                    select(ActivityLog).where(
                        ActivityLog.entity_type == ActivityEntityType.CONFIG.value,
                        ActivityLog.action == ActivityAction.UPDATE.value,
                        ActivityLog.actor_id == test_user_cro.id,
                    )
                )
            )
            .scalars()
            .all()
        )

    final_tuple = (
        int(persisted_by_key["medium_risk_min_net_score"].value),
        int(persisted_by_key["high_risk_min_net_score"].value),
        int(persisted_by_key["critical_risk_min_net_score"].value),
    )
    assert final_tuple == expected_tuple
    assert 1 <= final_tuple[0] < final_tuple[1] < final_tuple[2] <= ConfigDefaults.MAX_NET_SCORE
    assert int(persisted_by_key[second_key].value) == loser_baseline

    public_audits = public_audit_response.json()["items"]
    assert len(public_audits) == 1
    assert len(fresh_audits) == 1
    winning_config = persisted_by_key[first_key]
    assert public_audits[0]["entity_id"] == winning_config.id
    assert public_audits[0]["action"] == ActivityAction.UPDATE.value
    assert fresh_audits[0].entity_id == winning_config.id
    assert fresh_audits[0].changes == public_audits[0]["changes"]


def test_build_risk_level_ranges_rejects_non_increasing_thresholds():
    with pytest.raises(ValueError, match="non-increasing thresholds"):
        build_risk_level_ranges(5, 5, 16)


@pytest.mark.asyncio
async def test_global_config_update_clears_threshold_cache_after_commit(
    client_cro: AsyncClient,
    db_session: AsyncSession,
):
    await _seed_risk_threshold_configs(db_session, medium=5, high=10, critical=16)

    assert (
        await get_config_int(
            db_session,
            "high_risk_min_net_score",
            ConfigDefaults.HIGH_RISK_MIN_NET_SCORE,
        )
        == 10
    )

    response = await client_cro.patch("/api/v1/riskhub/config/high_risk_min_net_score", json={"value": "12"})

    assert response.status_code == 200
    assert (
        await get_config_int(
            db_session,
            "high_risk_min_net_score",
            ConfigDefaults.HIGH_RISK_MIN_NET_SCORE,
        )
        == 12
    )


@pytest.mark.asyncio
async def test_is_high_risk_for_approval_uses_default_threshold(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    """Test is_high_risk_for_approval uses ConfigDefaults when no DB config exists."""
    # Create a risk with net_score at boundary (default threshold is 10)
    risk = Risk(
        risk_id_code="CRIT-001",
        name="Critical Threshold Risk",
        process="Threshold Test",
        description="Test risk at boundary",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=4,
        gross_impact=4,
        gross_score=16,
        net_probability=2,
        net_impact=5,
        net_score=10,  # Explicitly set - at threshold
        status="active",
        is_priority=False,
    )
    db_session.add(risk)
    await db_session.commit()
    await db_session.refresh(risk)

    # Default threshold is 10, score is 10 -> high risk for approval
    assert is_high_risk_for_approval(risk) is True

    # Create risk below threshold
    risk2 = Risk(
        risk_id_code="LOW-001",
        name="Low Threshold Risk",
        process="Low Risk Test",
        description="Test risk below threshold",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=3,
        gross_impact=3,
        gross_score=9,
        net_probability=2,
        net_impact=3,
        net_score=9,  # Explicitly set - below threshold
        status="active",
        is_priority=False,
    )
    db_session.add(risk2)
    await db_session.commit()
    await db_session.refresh(risk2)

    assert is_high_risk_for_approval(risk2) is False


@pytest.mark.asyncio
async def test_is_high_risk_for_approval_async_uses_db_config(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    """Test is_high_risk_for_approval_async respects DB-configured threshold."""
    # Set a custom threshold in global_config
    config = GlobalConfig(
        key="high_risk_min_net_score",
        value="20",
        value_type="int",
        category="risk_thresholds",
        display_name="High Risk Minimum Net Score",
    )
    db_session.add(config)
    await db_session.commit()

    # Create a risk with net_score = 12 (above default 10, below DB-configured 20)
    risk = Risk(
        risk_id_code="MED-001",
        name="Medium Threshold Risk",
        process="Medium Risk Test",
        description="Test with custom threshold",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=3,
        gross_impact=4,
        gross_score=12,
        net_probability=3,
        net_impact=4,
        net_score=12,  # Explicitly set
        status="active",
        is_priority=False,
    )
    db_session.add(risk)
    await db_session.commit()
    await db_session.refresh(risk)

    # Sync version uses default (10), so high risk
    assert is_high_risk_for_approval(risk) is True

    # Async version uses DB config (20), so not high risk
    assert await is_high_risk_for_approval_async(risk, db_session) is False


@pytest.mark.asyncio
async def test_is_priority_overrides_threshold(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    """Test that is_priority=True makes risk high-risk regardless of score."""
    risk = Risk(
        risk_id_code="PRIO-001",
        name="Priority Risk",
        process="Priority Test",
        description="Low score but priority",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        gross_score=4,
        net_probability=1,
        net_impact=1,
        net_score=1,  # Explicitly set
        status="active",
        is_priority=True,
    )
    db_session.add(risk)
    await db_session.commit()
    await db_session.refresh(risk)

    assert is_high_risk_for_approval(risk) is True
    assert await is_high_risk_for_approval_async(risk, db_session) is True


# ============================================================================
# KRI Notification Timing Config Tests
# ============================================================================


@pytest.mark.asyncio
async def test_kri_deadline_service_loads_config(
    db_session: AsyncSession,
):
    """Test that KRIDeadlineService._load_config reads from global_config."""
    from app.services.kri_deadline_service import KRIDeadlineService

    # Insert custom config values
    configs = [
        GlobalConfig(
            key="advance_reminder_days",
            value="10",
            value_type="int",
            category="notifications",
            display_name="Advance Reminder Days",
        ),
        GlobalConfig(
            key="overdue_reminder_weeks",
            value="2",
            value_type="int",
            category="notifications",
            display_name="Overdue Reminder Weeks",
        ),
        GlobalConfig(
            key="near_breach_threshold",
            value="0.90",
            value_type="string",
            category="notifications",
            display_name="Near Breach Threshold",
        ),
    ]
    for c in configs:
        db_session.add(c)
    await db_session.commit()

    # Load config
    config = await KRIDeadlineService._load_config(db_session)

    assert config["advance_reminder_days"] == 10
    assert config["overdue_reminder_weeks"] == 2
    assert config["near_breach_threshold"] == 0.90
    # Defaults for missing keys
    assert config["duplicate_lookback_days"] == ConfigDefaults.DUPLICATE_LOOKBACK_DAYS
    assert config["reporting_grace_days"] == REPORTING_GRACE_DAYS


@pytest.mark.asyncio
async def test_kri_deadline_service_uses_defaults_when_no_config(
    db_session: AsyncSession,
):
    """Test that KRIDeadlineService uses ConfigDefaults when no DB values."""
    from app.services.kri_deadline_service import KRIDeadlineService

    config = await KRIDeadlineService._load_config(db_session)

    assert config["near_breach_threshold"] == ConfigDefaults.NEAR_BREACH_THRESHOLD
    assert config["duplicate_lookback_days"] == ConfigDefaults.DUPLICATE_LOOKBACK_DAYS
    assert config["reporting_grace_days"] == REPORTING_GRACE_DAYS
    assert config["advance_reminder_days"] == ConfigDefaults.ADVANCE_REMINDER_DAYS
    assert config["overdue_reminder_weeks"] == ConfigDefaults.OVERDUE_REMINDER_WEEKS


# ============================================================================
# Config Cache Tests
# ============================================================================


@pytest.mark.asyncio
async def test_config_cache_prevents_repeated_queries(
    db_session: AsyncSession,
):
    """Test that config cache reduces DB queries."""
    # First call - should hit DB
    await get_config_value(db_session, "cached_key", "cached_default")

    # Second call - should use cache (even if we modify DB)
    config = GlobalConfig(
        key="cached_key",
        value="db_value",
        value_type="string",
        category="test",
        display_name="Cached Test",
    )
    db_session.add(config)
    await db_session.commit()

    # Still returns cached default (not DB value)
    result2 = await get_config_value(db_session, "cached_key", "cached_default")
    assert result2 == "cached_default"  # Cache still has default

    # Clear cache and now DB value is returned
    clear_config_cache()
    result3 = await get_config_value(db_session, "cached_key", "cached_default")
    assert result3 == "db_value"


@pytest.mark.asyncio
async def test_get_config_values_batches_multiple_keys_in_one_query(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
):
    from app.services._config.lookup import get_config_values, get_risk_thresholds

    await _seed_risk_threshold_configs(db_session, medium=6, high=11, critical=18)
    executed_sql: list[str] = []

    def _capture(_conn, clauseelement, _multiparams, _params, _execution_options):
        executed_sql.append(str(clauseelement))

    event.listen(async_engine.sync_engine, "before_execute", _capture)
    try:
        thresholds = await get_risk_thresholds(db_session)
        cold_queries = [stmt for stmt in executed_sql if "global_config" in stmt]
        executed_sql.clear()
        batched = await get_config_values(
            db_session,
            {
                "medium_risk_min_net_score": 5,
                "high_risk_min_net_score": 10,
                "missing_batch_key": 99,
            },
        )
        warm_plus_missing_queries = [stmt for stmt in executed_sql if "global_config" in stmt]
    finally:
        event.remove(async_engine.sync_engine, "before_execute", _capture)

    assert thresholds == (6, 11, 18)
    assert len(cold_queries) == 1
    assert batched == {
        "medium_risk_min_net_score": 6,
        "high_risk_min_net_score": 11,
        "missing_batch_key": 99,
    }
    assert len(warm_plus_missing_queries) == 1


@pytest.mark.asyncio
async def test_config_cache_invalidates_across_workers_via_redis_epoch(
    db_session: AsyncSession,
):
    import fakeredis.aioredis

    from app.services._config import lookup

    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    lookup.configure_config_cache_redis(redis)
    try:
        config = GlobalConfig(
            key="epoch_test_key",
            value="10",
            value_type="int",
            category="test",
            display_name="Epoch Test",
        )
        db_session.add(config)
        await db_session.commit()

        assert await get_config_value(db_session, "epoch_test_key", 0) == 10

        # Mutate DB directly and simulate another worker bumping the shared Redis epoch.
        config.value = "25"
        await db_session.commit()
        await redis.incr(lookup._REDIS_EPOCH_KEY)

        assert await get_config_value(db_session, "epoch_test_key", 0) == 25

        # Calling invalidate_config_cache bumps epoch and clears local cache cleanly.
        config.value = "40"
        await db_session.commit()
        await lookup.invalidate_config_cache(redis)
        assert await get_config_value(db_session, "epoch_test_key", 0) == 40
    finally:
        lookup.configure_config_cache_redis(None)
        await redis.aclose()


def test_ttl_cache_set_uses_single_deepcopy_and_isolates_cached_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from copy import deepcopy as real_deepcopy

    from app.core import ttl_cache as ttl_cache_module

    copy_calls = 0

    def _counting_deepcopy(value, memo=None):
        nonlocal copy_calls
        copy_calls += 1
        return real_deepcopy(value, memo)

    monkeypatch.setattr(ttl_cache_module, "deepcopy", _counting_deepcopy)
    cache = ttl_cache_module.TTLCache[dict[str, list[int]]](ttl_seconds=60, max_entries=10)
    payload = {"items": [1, 2]}

    returned = cache.set("k", payload)
    assert copy_calls == 1
    returned["items"].append(3)
    assert cache.get("k") == {"items": [1, 2]}
    assert copy_calls == 2


@pytest.mark.asyncio
async def test_config_cache_missing_sentinel_does_not_poison_different_defaults(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
):
    """Absent keys cache a private sentinel so callers with different defaults get their own default with 0 DB hits."""
    from app.services._config.lookup import get_config_values

    executed_sql: list[str] = []

    def _capture(_conn, clauseelement, _multiparams, _params, _execution_options):
        executed_sql.append(str(clauseelement))

    event.listen(async_engine.sync_engine, "before_execute", _capture)
    try:
        first = await get_config_value(db_session, "absent_sentinel_key", "default_a")
        cold_queries = [stmt for stmt in executed_sql if "global_config" in stmt]
        executed_sql.clear()
        second = await get_config_value(db_session, "absent_sentinel_key", "default_b")
        third = await get_config_values(db_session, {"absent_sentinel_key": 999})
        warm_queries = [stmt for stmt in executed_sql if "global_config" in stmt]
    finally:
        event.remove(async_engine.sync_engine, "before_execute", _capture)

    assert first == "default_a"
    assert second == "default_b"
    assert third == {"absent_sentinel_key": 999}
    assert len(cold_queries) == 1
    assert warm_queries == []


@pytest.mark.asyncio
async def test_config_cache_generation_prevents_stale_writeback_across_invalidation(
    db_session: AsyncSession,
):
    """A read whose DB query overlaps an invalidation must not repopulate the cache with stale data."""
    from app.services._config import lookup

    config = GlobalConfig(
        key="race_config_key",
        value="10",
        value_type="int",
        category="test",
        display_name="Race Config",
    )
    db_session.add(config)
    await db_session.commit()

    class _StaleScalarResult:
        def __init__(self, row: GlobalConfig) -> None:
            self._row = row

        def scalar_one_or_none(self) -> GlobalConfig:
            return self._row

        def scalars(self) -> "_StaleScalarResult":
            return self

        def all(self) -> list[GlobalConfig]:
            return [self._row]

    class _OverlappingInvalidationSession:
        def __init__(self, inner: AsyncSession, *, next_value: str) -> None:
            self._inner = inner
            self._next_value = next_value

        async def execute(self, statement):
            stale_snapshot = GlobalConfig(
                key=config.key,
                value=config.value,
                value_type=config.value_type,
                category=config.category,
                display_name=config.display_name,
            )
            await self._inner.execute(statement)
            # Simulate concurrent commit + invalidation finishing while this read was in flight.
            config.value = self._next_value
            await self._inner.commit()
            await lookup.invalidate_config_cache()
            return _StaleScalarResult(stale_snapshot)

    # 1. get_config_value
    clear_config_cache()
    stale_val = await lookup.get_config_value(
        _OverlappingInvalidationSession(db_session, next_value="20"),
        "race_config_key",
        0,
    )
    assert stale_val == 10
    assert "race_config_key" not in lookup._config_cache
    assert "race_config_key" not in lookup._config_entry_cache
    assert await lookup.get_config_value(db_session, "race_config_key", 0) == 20

    # 2. get_config_values
    clear_config_cache()
    stale_batch = await lookup.get_config_values(
        _OverlappingInvalidationSession(db_session, next_value="30"),
        {"race_config_key": 0},
    )
    assert stale_batch == {"race_config_key": 20}
    assert "race_config_key" not in lookup._config_cache
    assert "race_config_key" not in lookup._config_entry_cache
    assert await lookup.get_config_values(db_session, {"race_config_key": 0}) == {"race_config_key": 30}

    # 3. get_config_entry
    clear_config_cache()
    stale_entry = await lookup.get_config_entry(
        _OverlappingInvalidationSession(db_session, next_value="40"),
        "race_config_key",
    )
    assert stale_entry == (30, "int")
    assert "race_config_key" not in lookup._config_entry_cache
    assert "race_config_key" not in lookup._config_cache
    assert await lookup.get_config_entry(db_session, "race_config_key") == (40, "int")


@pytest.mark.asyncio
async def test_bootstrap_runtime_services_wires_config_cache_redis(monkeypatch: pytest.MonkeyPatch):
    """bootstrap_runtime_services attaches app.state.redis to config cache invalidation."""
    import fakeredis.aioredis
    from fastapi import FastAPI

    from app import main
    from app.core.config import Settings
    from app.services._config import lookup

    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def _noop_scheduler() -> None:
        return None

    monkeypatch.setattr("app.core.redis_client.create_redis_client", lambda _settings: fake_redis)
    monkeypatch.setattr(main, "start_scheduler_async", _noop_scheduler)

    runtime_app = FastAPI()
    runtime_app.state.settings = Settings(
        _env_file=None,
        debug=False,
        secret_key="test-secret-key-32-chars-minimum-value",
        redis_url="redis://localhost:6379/0",
    )
    try:
        await main.bootstrap_runtime_services(runtime_app)
        assert runtime_app.state.redis is fake_redis
        assert lookup._configured_redis is fake_redis
    finally:
        lookup.configure_config_cache_redis(None)
        await fake_redis.aclose()


@pytest.mark.asyncio
async def test_configure_config_cache_redis_clears_local_caches(db_session: AsyncSession):
    """Attaching a Redis client evicts pre-existing local entries even when the remote epoch key is unset."""
    import fakeredis.aioredis

    from app.services._config import lookup

    config = GlobalConfig(
        key="configure_clear_key",
        value="10",
        value_type="int",
        category="test",
        display_name="Configure Clear Key",
    )
    db_session.add(config)
    await db_session.commit()

    fresh_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    try:
        lookup.configure_config_cache_redis(None)
        assert await lookup.get_config_value(db_session, "configure_clear_key", 0) == 10
        assert "configure_clear_key" in lookup._config_cache
        assert "configure_clear_key" in lookup._config_entry_cache

        config.value = "25"
        await db_session.commit()

        # Remote Redis has no epoch key yet (get -> None), matching _observed_redis_epoch=None.
        # configure_config_cache_redis must clear local dicts immediately so stale values are not served.
        lookup.configure_config_cache_redis(fresh_redis)
        assert lookup._config_cache == {}
        assert lookup._config_entry_cache == {}
        assert await lookup.get_config_value(db_session, "configure_clear_key", 0) == 25
    finally:
        lookup.configure_config_cache_redis(None)
        await fresh_redis.aclose()


@pytest.mark.asyncio
async def test_bump_redis_epoch_clears_concurrent_fills_and_blocks_in_flight_reads(
    db_session: AsyncSession,
):
    """_bump_redis_epoch evicts fills that landed during await incr and invalidates in-flight DB reads."""
    from app.services._config import lookup

    config = GlobalConfig(
        key="epoch_race_key",
        value="10",
        value_type="int",
        category="test",
        display_name="Epoch Race Key",
    )
    db_session.add(config)
    await db_session.commit()

    incr_entered = asyncio.Event()
    allow_incr_return = asyncio.Event()

    class _RacingRedis:
        def __init__(self) -> None:
            self.epoch = 1

        async def get(self, _key: str) -> str:
            return str(self.epoch)

        async def incr(self, _key: str) -> int:
            incr_entered.set()
            await allow_incr_return.wait()
            # Simulate both a concurrent fill landing before incr completes and a cross-worker jump.
            lookup._config_cache["epoch_race_key"] = (10, 9_999_999_999.0)
            lookup._config_entry_cache["epoch_race_key"] = ((10, "int"), 9_999_999_999.0)
            self.epoch += 2
            return self.epoch

    class _StaleResult:
        def __init__(self, row: GlobalConfig) -> None:
            self._row = row

        def scalar_one_or_none(self) -> GlobalConfig:
            return self._row

    in_flight_db_started = asyncio.Event()
    allow_db_finish = asyncio.Event()

    class _SlowReadSession:
        async def execute(self, _statement):
            stale_row = GlobalConfig(
                key="epoch_race_key",
                value="10",
                value_type="int",
                category="test",
                display_name="Epoch Race Key",
            )
            in_flight_db_started.set()
            await allow_db_finish.wait()
            return _StaleResult(stale_row)

    racing_redis = _RacingRedis()
    try:
        lookup.configure_config_cache_redis(racing_redis)
        assert await lookup.get_config_value(db_session, "epoch_race_key", 0) == 10

        # Mutate DB to new value and start invalidation; pause inside await incr(...).
        config.value = "99"
        await db_session.commit()
        invalidation_task = asyncio.create_task(lookup.invalidate_config_cache(racing_redis))
        await incr_entered.wait()

        # Start an in-flight DB read while incr(...) is suspended so it captures the pre-return generation.
        stale_read_task = asyncio.create_task(
            lookup.get_config_value(_SlowReadSession(), "epoch_race_key", 0, redis=racing_redis)
        )
        await in_flight_db_started.wait()

        # Finish incr(...): _bump_redis_epoch must evict the concurrent fill AND bump _cache_generation.
        allow_incr_return.set()
        await invalidation_task
        assert "epoch_race_key" not in lookup._config_cache
        assert "epoch_race_key" not in lookup._config_entry_cache
        assert lookup._observed_redis_epoch == "3"

        # Now let the slow stale DB read complete; bumped _cache_generation must prevent stale writeback.
        allow_db_finish.set()
        assert await stale_read_task == 10
        assert "epoch_race_key" not in lookup._config_cache
        assert "epoch_race_key" not in lookup._config_entry_cache

        assert await lookup.get_config_value(db_session, "epoch_race_key", 0) == 99
    finally:
        lookup.configure_config_cache_redis(None)

