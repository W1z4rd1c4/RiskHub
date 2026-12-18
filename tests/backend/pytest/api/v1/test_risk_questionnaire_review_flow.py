"""
Tests for Phase 16 questionnaire review flow helpers:
- include_previous cycle lookup
- clarification request/response
"""

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models import Risk, User
from app.models.notification import Notification, NotificationType
from app.models.risk import RiskStatus
from app.services.outbox import dispatch_pending_outbox_events


async def _dispatch_outbox(async_engine: AsyncEngine) -> int:
    sessionmaker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
    return await dispatch_pending_outbox_events(sessionmaker, lock_owner="test")


@pytest_asyncio.fixture
async def risk_owned_by_employee(
    db_session: AsyncSession,
    test_department,
    test_user_employee: User,
) -> Risk:
    risk = Risk(
        risk_id_code="R-Q-REVIEW-001",
        name="Risk Questionnaire Review Flow Test",
        process="Test Process",
        description="desc",
        category="Test Category",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        status=RiskStatus.active.value,
        gross_probability=3,
        gross_impact=3,
        net_probability=2,
        net_impact=2,
    )
    db_session.add(risk)
    await db_session.commit()
    await db_session.refresh(risk)
    return risk


def _valid_v2_answers(*, mitigation: str = "none") -> dict[str, object]:
    return {
        "risk_assessment.q1_description_changed": False,
        "risk_assessment.q4_controls_effective": True,
        "risk_assessment.q8_outlook_trend": "stable",
        "risk_assessment.q9_mitigation_actions": mitigation,
        "risk_assessment.q11_likelihood_12m": 3,
        "risk_assessment.q12_worst_case_impact": 3,
    }


@pytest.mark.asyncio
async def test_get_questionnaire_include_previous_cycle_selection(
    client_cro: AsyncClient,
    client_employee: AsyncClient,
    risk_owned_by_employee: Risk,
):
    # First questionnaire submitted
    send1 = await client_cro.post(f"/api/v1/risks/{risk_owned_by_employee.id}/questionnaires/send")
    assert send1.status_code == 201
    q1_id = send1.json()["id"]

    submit1 = await client_employee.post(
        f"/api/v1/questionnaires/{q1_id}/submit",
        json={"answers": _valid_v2_answers(mitigation="cycle1")},
    )
    assert submit1.status_code == 200

    # Second questionnaire submitted; previous should be q1
    send2 = await client_cro.post(f"/api/v1/risks/{risk_owned_by_employee.id}/questionnaires/send")
    assert send2.status_code == 201
    q2_id = send2.json()["id"]

    submit2 = await client_employee.post(
        f"/api/v1/questionnaires/{q2_id}/submit",
        json={"answers": _valid_v2_answers(mitigation="cycle2")},
    )
    assert submit2.status_code == 200

    get2 = await client_cro.get(f"/api/v1/questionnaires/{q2_id}", params={"include_previous": "true"})
    assert get2.status_code == 200
    previous = get2.json().get("previous_submission")
    assert previous is not None
    assert previous["id"] == q1_id
    assert previous["submitted_at"] is not None
    assert isinstance(previous.get("answers"), dict)

    # Third questionnaire not yet submitted; previous should be latest submitted (q2)
    send3 = await client_cro.post(f"/api/v1/risks/{risk_owned_by_employee.id}/questionnaires/send")
    assert send3.status_code == 201
    q3_id = send3.json()["id"]

    get3 = await client_cro.get(f"/api/v1/questionnaires/{q3_id}", params={"include_previous": "true"})
    assert get3.status_code == 200
    previous3 = get3.json().get("previous_submission")
    assert previous3 is not None
    assert previous3["id"] == q2_id


@pytest.mark.asyncio
async def test_questionnaire_clarification_request_and_single_response(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_cro: AsyncClient,
    client_employee: AsyncClient,
    risk_owned_by_employee: Risk,
    test_user_employee: User,
):
    send = await client_cro.post(f"/api/v1/risks/{risk_owned_by_employee.id}/questionnaires/send")
    assert send.status_code == 201
    q_id = send.json()["id"]

    submit = await client_employee.post(
        f"/api/v1/questionnaires/{q_id}/submit",
        json={"answers": _valid_v2_answers()},
    )
    assert submit.status_code == 200

    create = await client_cro.post(
        f"/api/v1/questionnaires/{q_id}/clarifications",
        json={
            "section_key": "questionnaire.sections.outlook",
            "request_message": "Please clarify the outlook trend rationale.",
            "question_keys": ["risk_assessment.q8_outlook_trend"],
        },
    )
    assert create.status_code == 201
    clarification_id = create.json()["id"]
    await _dispatch_outbox(async_engine)

    # Notification created for Risk Owner
    res = await db_session.execute(
        select(Notification).where(
            Notification.user_id == test_user_employee.id,
            Notification.type == NotificationType.QUESTIONNAIRE_CLARIFICATION_REQUESTED,
        )
    )
    assert res.scalar_one_or_none() is not None

    listing = await client_employee.get(f"/api/v1/questionnaires/{q_id}/clarifications")
    assert listing.status_code == 200
    assert any(c["id"] == clarification_id for c in listing.json())

    respond = await client_employee.post(
        f"/api/v1/questionnaires/{q_id}/clarifications/{clarification_id}/respond",
        json={"response_message": "Trend is stable due to unchanged controls."},
    )
    assert respond.status_code == 200
    assert respond.json()["response_message"]
    assert respond.json()["responded_at"] is not None

    # Single reply enforced
    respond_again = await client_employee.post(
        f"/api/v1/questionnaires/{q_id}/clarifications/{clarification_id}/respond",
        json={"response_message": "Second response should fail"},
    )
    assert respond_again.status_code == 409


@pytest.mark.asyncio
async def test_owning_department_head_can_respond_to_questionnaire_clarification(
    client_cro: AsyncClient,
    client_employee: AsyncClient,
    client_department_head: AsyncClient,
    client_risk_manager: AsyncClient,
    risk_owned_by_employee: Risk,
    test_user_department_head: User,
):
    send = await client_cro.post(f"/api/v1/risks/{risk_owned_by_employee.id}/questionnaires/send")
    assert send.status_code == 201
    q_id = send.json()["id"]

    submit = await client_employee.post(
        f"/api/v1/questionnaires/{q_id}/submit",
        json={"answers": _valid_v2_answers()},
    )
    assert submit.status_code == 200

    create = await client_cro.post(
        f"/api/v1/questionnaires/{q_id}/clarifications",
        json={
            "section_key": "questionnaire.sections.outlook",
            "request_message": "Department head please confirm outlook rationale.",
            "question_keys": ["risk_assessment.q8_outlook_trend"],
        },
    )
    assert create.status_code == 201
    clarification_id = create.json()["id"]

    # Non-acting reviewer (Risk Manager) cannot respond and sees can_respond_to_clarifications=False
    rm_detail = await client_risk_manager.get(f"/api/v1/questionnaires/{q_id}")
    assert rm_detail.status_code == 200
    assert rm_detail.json()["capabilities"]["can_respond_to_clarifications"] is False

    rm_respond = await client_risk_manager.post(
        f"/api/v1/questionnaires/{q_id}/clarifications/{clarification_id}/respond",
        json={"response_message": "Risk manager should not be able to respond"},
    )
    assert rm_respond.status_code == 403

    # Owning Department Head sees can_respond_to_clarifications=True and can respond
    dept_head_detail = await client_department_head.get(f"/api/v1/questionnaires/{q_id}")
    assert dept_head_detail.status_code == 200
    assert dept_head_detail.json()["capabilities"]["can_respond_to_clarifications"] is True

    dept_head_respond = await client_department_head.post(
        f"/api/v1/questionnaires/{q_id}/clarifications/{clarification_id}/respond",
        json={"response_message": "Confirmed by owning department head."},
    )
    assert dept_head_respond.status_code == 200
    payload = dept_head_respond.json()
    assert payload["response_message"] == "Confirmed by owning department head."
    assert payload["responded_by_user_id"] == test_user_department_head.id
    assert payload["responded_at"] is not None
