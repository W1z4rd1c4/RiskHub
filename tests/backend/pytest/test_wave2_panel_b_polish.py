from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.risk_questionnaires._shared import _questionnaire_capabilities_for_known_read
from app.models import Department, Issue, Risk, RiskQuestionnaire, Role, User
from app.models.issue import IssueSeverity, IssueStatus
from app.models.risk import RiskStatus
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.models.role import RoleType
from app.services._dashboard_metrics import build_available_periods
from app.services._dashboard_metrics.periods import week_period_expr, year_period_expr
from app.services.risk_questionnaire_service import questionnaire_capabilities


class _NoQueryDb:
    async def execute(self, *_args, **_kwargs):
        raise AssertionError("Database query must not run when can_read is precomputed")


@pytest.mark.asyncio
async def test_year_period_expr_uses_utc_on_postgres_and_preserves_year_end_on_sqlite(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    fake_pg_db = SimpleNamespace(bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    pg_year_sql = str(
        year_period_expr(fake_pg_db, Risk.created_at).compile(  # type: ignore[arg-type]
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "AT TIME ZONE 'UTC'" in pg_year_sql
    assert "EXTRACT(year FROM" in pg_year_sql

    risk = Risk(
        risk_id_code="YR-UTC-2021",
        name="Year End Boundary Risk",
        process="Ops",
        category="Operational",
        description="Created at 23:59:59.999999 UTC on Dec 31",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
        status=RiskStatus.active.value,
        created_at=datetime(2021, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
    )
    db_session.add(risk)
    await db_session.commit()

    periods = await build_available_periods(db_session, test_user_cro)
    assert 2021 in periods["years"]


@pytest.mark.asyncio
async def test_week_period_expr_avoids_sqlite_sunday_microsecond_rounding(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
) -> None:
    samples = [
        ("Sunday 2025-W52", datetime(2025, 12, 28, 23, 59, 59, 999999, tzinfo=UTC), "2025-W52"),
        ("Sunday 2026-W01", datetime(2026, 1, 4, 23, 59, 59, 999999, tzinfo=UTC), "2026-W01"),
        ("Monday 2026-W02", datetime(2026, 1, 5, 0, 0, 0, 0, tzinfo=UTC), "2026-W02"),
    ]
    for title, opened_at, _expected in samples:
        db_session.add(
            Issue(
                title=f"Microsecond Week {title}",
                severity=IssueSeverity.medium,
                status=IssueStatus.open,
                source_type="manual",
                department_id=test_department.id,
                owner_user_id=test_user.id,
                created_by_id=test_user.id,
                opened_at=opened_at,
            )
        )
    await db_session.commit()

    rows = (
        await db_session.execute(
            select(Issue.title, week_period_expr(db_session, Issue.opened_at))
            .where(Issue.title.like("Microsecond Week %"))
            .order_by(Issue.id)
        )
    ).all()
    assert [week for _, week in rows] == [expected for _, _, expected in samples]


@pytest.mark.asyncio
async def test_questionnaire_capabilities_single_source_of_truth_with_known_read() -> None:
    no_query_db = _NoQueryDb()
    risk = Risk(
        id=10,
        risk_id_code="R-CAPS-1",
        name="Capabilities Risk",
        process="Ops",
        description="desc",
        category="Operational",
        department_id=42,
        risk_type="operational",
        gross_probability=2,
        gross_impact=2,
        net_probability=2,
        net_impact=2,
    )
    assignee = User(
        id=100,
        name="Assignee",
        email="assignee@example.com",
        department_id=42,
        role=Role(id=1, name=RoleType.EMPLOYEE.value, display_name="Employee", is_active=True),
    )
    dept_head = User(
        id=101,
        name="Dept Head",
        email="head@example.com",
        department_id=42,
        role=Role(id=2, name=RoleType.DEPARTMENT_HEAD.value, display_name="Department Head", is_active=True),
    )
    cro = User(
        id=102,
        name="CRO",
        email="cro@example.com",
        department_id=None,
        role=Role(id=3, name=RoleType.CRO.value, display_name="CRO", is_active=True),
    )

    for user, status, can_read, expected in [
        (
            assignee,
            RiskQuestionnaireStatus.sent,
            True,
            {
                "can_open": True,
                "can_save_draft": True,
                "can_submit": True,
                "can_request_clarification": False,
                "can_respond_to_clarifications": True,
            },
        ),
        (
            assignee,
            RiskQuestionnaireStatus.sent,
            False,
            {
                "can_open": False,
                "can_save_draft": False,
                "can_submit": False,
                "can_request_clarification": False,
                "can_respond_to_clarifications": False,
            },
        ),
        (
            dept_head,
            RiskQuestionnaireStatus.in_progress,
            True,
            {
                "can_open": False,
                "can_save_draft": True,
                "can_submit": True,
                "can_request_clarification": False,
                "can_respond_to_clarifications": False,
            },
        ),
        (
            cro,
            RiskQuestionnaireStatus.submitted,
            True,
            {
                "can_open": False,
                "can_save_draft": False,
                "can_submit": False,
                "can_request_clarification": True,
                "can_respond_to_clarifications": False,
            },
        ),
        (
            cro,
            RiskQuestionnaireStatus.submitted,
            False,
            {
                "can_open": False,
                "can_save_draft": False,
                "can_submit": False,
                "can_request_clarification": False,
                "can_respond_to_clarifications": False,
            },
        ),
    ]:
        questionnaire = RiskQuestionnaire(
            id=1,
            risk_id=risk.id,
            risk=risk,
            assigned_to_user_id=assignee.id,
            sent_by_user_id=cro.id,
            status=status,
            template_key="risk_owner_reassessment",
            template_version="v2",
        )
        policy_caps = await questionnaire_capabilities(
            no_query_db,  # type: ignore[arg-type]
            user,
            questionnaire,
            can_read=can_read,
        )
        adapter_caps = await _questionnaire_capabilities_for_known_read(
            no_query_db,  # type: ignore[arg-type]
            user,
            questionnaire,
            can_read=can_read,
        )
        assert policy_caps == expected
        assert adapter_caps.model_dump() == policy_caps
