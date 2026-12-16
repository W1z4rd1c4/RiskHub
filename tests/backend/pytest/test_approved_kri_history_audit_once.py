"""Approved KRI value submissions and history corrections are audited exactly once.

Replaces the source-text lock that banned audit calls from the `_approval_execution` KRI
modules (#255): the decision is asserted over HTTP instead. Applying an approval writes one
KRI-value activity (a CREATE for a submission, an UPDATE for a correction) and one KRI UPDATE
for the current-value change, whichever module emits them.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from inspect import getmodule

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import coerce_utc
from app.models import (
    ActivityAction,
    ActivityEntityType,
    ActivityLog,
    Department,
    KeyRiskIndicator,
    Permission,
    Risk,
    RolePermission,
    User,
)
from app.models.key_risk_indicator import KRIFrequency
from app.models.kri_history import KRIValueHistory
from app.models.risk import RiskStatus
from app.models.user import AccessScope

_SUBMISSION_DAY = date(2026, 5, 10)


async def _grant(db: AsyncSession, role_id: int, resource: str, action: str) -> None:
    permission = (
        await db.execute(select(Permission).where(Permission.resource == resource, Permission.action == action))
    ).scalar_one_or_none()
    if permission is None:
        permission = Permission(resource=resource, action=action, description=f"{resource}:{action}")
        db.add(permission)
        await db.flush()
    db.add(RolePermission(role_id=role_id, permission_id=permission.id))
    await db.commit()


async def _employee_kri(db: AsyncSession, role_id: int, *, code: str) -> tuple[User, KeyRiskIndicator]:
    department = Department(name=f"Audit once {code}", code=code)
    db.add(department)
    await db.commit()
    employee = User(
        name=f"Audit once {code}",
        email=f"audit-once-{code.lower()}@example.com",
        role_id=role_id,
        department_id=department.id,
        is_active=True,
        access_scope=AccessScope.DEPARTMENT,
    )
    db.add(employee)
    await db.commit()
    risk = Risk(
        risk_id_code=f"RISK-{code}",
        name=f"Audit once risk {code}",
        process="Process",
        description="Audit once risk",
        category="Test",
        department_id=department.id,
        owner_id=employee.id,
        risk_type="operational",
        gross_probability=2,
        gross_impact=3,
        net_probability=2,
        net_impact=3,
        status=RiskStatus.active.value,
    )
    db.add(risk)
    await db.commit()
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name=f"Audit once KRI {code}",
        description="Audit once KRI",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
    )
    db.add(kri)
    await db.commit()
    await db.refresh(employee)
    await db.refresh(kri)
    return employee, kri


async def _activity_since(db: AsyncSession, first_id: int) -> list[tuple[str, str, int]]:
    rows = (await db.execute(select(ActivityLog).where(ActivityLog.id > first_id).order_by(ActivityLog.id))).scalars()
    return [(row.entity_type, row.action, row.entity_id) for row in rows]


async def _last_activity_id(db: AsyncSession) -> int:
    return await db.scalar(select(func.coalesce(func.max(ActivityLog.id), 0))) or 0


async def _approve(client_factory, approver: User, approval_id: int) -> None:
    async with client_factory(user=approver) as client:
        response = await client.post(
            f"/api/v1/approvals/{approval_id}/approve", json={"resolution_notes": "Approve KRI change"}
        )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved", response.json()["resolution_notes"]


@pytest.mark.asyncio
async def test_approved_kri_value_submission_is_audited_once(
    client: AsyncClient,
    client_factory,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    test_role_employee,
    test_user_cro: User,
) -> None:
    from app.services._kri_history import approval_intake, clock, recording

    # Queue and approve inside April's reporting window, even when CI runs after the 15th.
    submitted_at = datetime.combine(_SUBMISSION_DAY, datetime.min.time(), tzinfo=UTC)
    for module in (clock, approval_intake, recording):
        monkeypatch.setattr(module, "utc_now", lambda: submitted_at)

    await _grant(db_session, test_role_employee.id, "kri", "submit")
    employee, kri = await _employee_kri(db_session, test_role_employee.id, code="SUBMIT1")

    queued = await client.post(
        f"/api/v1/kris/{kri.id}/values", headers={"X-Mock-User-Id": str(employee.id)}, json={"value": 75.0}
    )
    assert queued.status_code == 202, queued.text
    before = await _last_activity_id(db_session)

    await _approve(client_factory, test_user_cro, queued.json()["approval_id"])

    history = (await db_session.execute(select(KRIValueHistory).where(KRIValueHistory.kri_id == kri.id))).scalar_one()
    assert history.period_end == date(2026, 4, 30)
    assert coerce_utc(history.recorded_at) == submitted_at
    kri_rows = [
        (entity, action)
        for entity, action, entity_id in await _activity_since(db_session, before)
        if entity_id in {kri.id, history.id} and entity in {ActivityEntityType.KRI, ActivityEntityType.KRI_VALUE}
    ]
    assert sorted(kri_rows) == sorted(
        [
            (ActivityEntityType.KRI_VALUE.value, ActivityAction.CREATE.value),
            (ActivityEntityType.KRI.value, ActivityAction.UPDATE.value),
        ]
    )


@pytest.mark.asyncio
async def test_approved_kri_history_correction_is_audited_once(
    client: AsyncClient,
    client_factory,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    test_role_employee,
    test_user_cro: User,
) -> None:

    from app.services import _kri_history
    from app.services._kri_history import latest_closed_period_for_date

    # Patch the clock where the declared `today` lives, not at a pinned leaf path.
    monkeypatch.setattr(getmodule(_kri_history.today), "today", lambda: _SUBMISSION_DAY)
    assert _kri_history.today() == _SUBMISSION_DAY
    await _grant(db_session, test_role_employee.id, "risks", "write")
    employee, kri = await _employee_kri(db_session, test_role_employee.id, code="CORRECT1")
    period_start, period_end = latest_closed_period_for_date(_SUBMISSION_DAY, kri.frequency)
    entry = KRIValueHistory(
        kri_id=kri.id,
        period_start=period_start,
        period_end=period_end,
        recorded_at=datetime.combine(period_end, datetime.min.time(), tzinfo=UTC) + timedelta(days=1),
        recorded_by_id=test_user_cro.id,
        value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        breach_status="within",
    )
    db_session.add(entry)
    kri.last_period_end = period_end
    await db_session.commit()
    await db_session.refresh(entry)

    queued = await client.patch(
        f"/api/v1/kris/{kri.id}/history/{entry.id}",
        headers={"X-Mock-User-Id": str(employee.id)},
        json={"value": 60.0, "reason": "Correct misreported value"},
    )
    assert queued.status_code == 202, queued.text
    before = await _last_activity_id(db_session)

    await _approve(client_factory, test_user_cro, queued.json()["approval_id"])

    await db_session.refresh(entry)
    assert entry.value == 60.0
    kri_rows = [
        (entity, action)
        for entity, action, entity_id in await _activity_since(db_session, before)
        if entity_id in {kri.id, entry.id} and entity in {ActivityEntityType.KRI, ActivityEntityType.KRI_VALUE}
    ]
    assert sorted(kri_rows) == sorted(
        [
            (ActivityEntityType.KRI_VALUE.value, ActivityAction.UPDATE.value),
            (ActivityEntityType.KRI.value, ActivityAction.UPDATE.value),
        ]
    )
