"""An Issue workflow command commits once, with its audit entry and outbox event, or not at all.

Replaces source-text locks that pinned the commit, the outbox enqueue and the
update plan to particular modules (issue #255). The decision is observed through
the mounted HTTP routes and a fresh database session, so it holds however the
workflow is split across modules:

- when a transition's outbox event cannot be stored, nothing of the transition
  (Issue row, remediation plan, exception, audit entry, event) persists; this is
  checked for every route that stores an outbox event (assign, request-exception,
  approve-exception);
- when an Issue update's audit entry cannot be stored, the update does not persist.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models import Department, Issue, IssueException, IssueRemediationPlan, OutboxEvent, User
from app.models.activity_log import ActivityLog
from app.services.outbox import OutboxService


class OutboxUnavailable(RuntimeError):
    pass


class AuditUnavailable(RuntimeError):
    pass


async def _observe(engine: AsyncEngine, issue_id: int) -> dict[str, object]:
    """Committed state only: a separate session cannot see the request's open transaction."""
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        issue = await session.get(Issue, issue_id)
        assert issue is not None
        plans = (
            await session.scalars(select(IssueRemediationPlan).where(IssueRemediationPlan.issue_id == issue_id))
        ).all()
        exceptions = (await session.scalars(select(IssueException).where(IssueException.issue_id == issue_id))).all()
        audits = (await session.scalars(select(ActivityLog).order_by(ActivityLog.id))).all()
        events = (await session.scalars(select(OutboxEvent).order_by(OutboxEvent.id))).all()
        return {
            "issue": (issue.title, issue.status, issue.owner_user_id, issue.due_at),
            "plans": [(plan.status, plan.target_date) for plan in plans],
            "exceptions": [(row.status, row.reason) for row in exceptions],
            "audits": [(row.entity_type, row.entity_id, row.action) for row in audits],
            "events": [(row.event_type, row.idempotency_key) for row in events],
        }


def _as(actor_id: int) -> dict[str, str]:
    # Ids, not ORM objects: the rollback after a failed request expires loaded rows.
    return {"X-Mock-User-Id": str(actor_id)}


async def _create_issue(client_factory, actor_id: int, department_id: int) -> int:
    async with client_factory(headers=_as(actor_id)) as client:
        response = await client.post(
            "/api/v1/issues",
            json={
                "title": "Outbox atomicity issue",
                "severity": "high",
                "source_type": "manual",
                "department_id": department_id,
            },
        )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


WORKFLOW_ACTIONS = ["assign", "request-exception", "approve-exception"]


async def _requested_exception(
    client_factory, db_session: AsyncSession, actor_id: int, issue_id: int, requester_id: int
) -> int:
    """A committed exception request that `actor_id` may approve."""
    async with client_factory(headers=_as(actor_id)) as client:
        response = await client.post(
            f"/api/v1/issues/{issue_id}/request-exception", json={"reason": "Awaiting approval"}
        )
    assert response.status_code == 201, response.text
    exception_id = int(response.json()["id"])
    # The self-approval guard refuses an approver who requested the exception.
    exception = await db_session.get(IssueException, exception_id)
    assert exception is not None
    exception.requested_by_id = requester_id
    await db_session.commit()
    return exception_id


async def _workflow_request(
    action: str, *, client_factory, db_session: AsyncSession, actor_id: int, owner_user_id: int, issue_id: int
) -> tuple[str, dict[str, object], int, str]:
    """(path, body, success status, outbox event type) for one workflow route, with its preconditions stored."""
    due_at = (datetime.now(UTC) + timedelta(days=7)).replace(microsecond=0).isoformat()
    if action == "assign":
        return "assign", {"owner_user_id": owner_user_id, "due_at": due_at}, 200, "issue.assigned"
    if action == "request-exception":
        return "request-exception", {"reason": "Compensating control in place"}, 201, "issue.exception_requested"
    assert action == "approve-exception", action
    exception_id = await _requested_exception(client_factory, db_session, actor_id, issue_id, owner_user_id)
    return (
        "approve-exception",
        {"exception_id": exception_id, "expires_at": (datetime.now(UTC) + timedelta(days=30)).isoformat()},
        200,
        "issue.exception_approved",
    )


async def _request_with_unavailable_outbox(
    *,
    action: str,
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_factory,
    actor_id: int,
    owner_id: int,
    department_id: int,
    before_failure,
) -> tuple[int, dict[str, object], dict[str, object], int, tuple[str, dict[str, object], int, str]]:
    """Run one workflow request whose outbox event cannot be stored; report committed state."""
    issue_id = await _create_issue(client_factory, actor_id, department_id)
    path, body, success_status, event_type = await _workflow_request(
        action,
        client_factory=client_factory,
        db_session=db_session,
        actor_id=actor_id,
        owner_user_id=owner_id,
        issue_id=issue_id,
    )
    before = await _observe(async_engine, issue_id)
    attempted: list[str] = []

    async def unavailable_outbox(db, *, event_type, **kwargs):
        attempted.append(event_type)
        await before_failure(db)
        raise OutboxUnavailable(event_type)

    with monkeypatch.context() as patch:
        patch.setattr(OutboxService, "enqueue", unavailable_outbox)
        async with client_factory(headers=_as(actor_id), raise_app_exceptions=False) as client:
            failed = await client.post(f"/api/v1/issues/{issue_id}/{path}", json=body)
    await db_session.rollback()
    assert attempted == [event_type], "the request must reach the outbox for this oracle to mean anything"
    retry = (path, body, success_status, event_type)
    return issue_id, before, await _observe(async_engine, issue_id), failed.status_code, retry


async def _store_nothing(db: AsyncSession) -> None:
    return None


async def _commit_transition_early(db: AsyncSession) -> None:
    await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", WORKFLOW_ACTIONS)
async def test_issue_workflow_transition_is_rolled_back_when_its_outbox_event_fails(
    action: str,
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_factory,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    actor_id, owner_id = test_user_cro.id, test_user_employee.id
    issue_id, before, after_failure, status_code, retry = await _request_with_unavailable_outbox(
        action=action,
        monkeypatch=monkeypatch,
        db_session=db_session,
        async_engine=async_engine,
        client_factory=client_factory,
        actor_id=actor_id,
        owner_id=owner_id,
        department_id=test_department.id,
        before_failure=_store_nothing,
    )

    assert status_code == 500
    assert after_failure == before

    # The same request succeeds once the outbox accepts the event, and then the
    # transition and its event are committed together.
    path, body, success_status, event_type = retry
    async with client_factory(headers=_as(actor_id)) as client:
        succeeded = await client.post(f"/api/v1/issues/{issue_id}/{path}", json=body)
    await db_session.rollback()
    assert succeeded.status_code == success_status, succeeded.text
    after_success = await _observe(async_engine, issue_id)
    assert after_success["issue"] != before["issue"] or after_success["exceptions"] != before["exceptions"]
    assert [event for event in after_success["events"] if event[0] == event_type]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", WORKFLOW_ACTIONS)
async def test_seeded_early_transition_commit_is_caught(
    action: str,
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_factory,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    """Seeded violation: the transition is committed before its event is stored."""
    _, before, after_failure, status_code, _ = await _request_with_unavailable_outbox(
        action=action,
        monkeypatch=monkeypatch,
        db_session=db_session,
        async_engine=async_engine,
        client_factory=client_factory,
        actor_id=test_user_cro.id,
        owner_id=test_user_employee.id,
        department_id=test_department.id,
        before_failure=_commit_transition_early,
    )

    assert status_code == 500
    # The atomicity oracle above (`after_failure == before`) rejects this outcome.
    assert after_failure != before
    assert after_failure["events"] == before["events"]


async def _update_with_unavailable_audit(
    *,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_factory,
    actor_id: int,
    department_id: int,
    before_request=None,
) -> tuple[int, dict[str, object], dict[str, object], int, list[str]]:
    """PATCH an Issue while its update audit entry cannot be stored; report committed state."""
    issue_id = await _create_issue(client_factory, actor_id, department_id)
    before = await _observe(async_engine, issue_id)
    if before_request is not None:
        before_request()
    refused: list[str] = []

    def refuse_issue_update_audit(session, flush_context, instances) -> None:
        for row in session.new:
            if (
                isinstance(row, ActivityLog)
                and str(getattr(row.entity_type, "value", row.entity_type)) == "issue"
                and str(getattr(row.action, "value", row.action)) == "update"
            ):
                refused.append("issue.update")
                raise AuditUnavailable("issue update audit")

    event.listen(db_session.sync_session, "before_flush", refuse_issue_update_audit)
    try:
        async with client_factory(headers=_as(actor_id), raise_app_exceptions=False) as client:
            failed = await client.patch(f"/api/v1/issues/{issue_id}", json={"title": "Renamed without audit"})
    finally:
        event.remove(db_session.sync_session, "before_flush", refuse_issue_update_audit)
    await db_session.rollback()
    assert refused == ["issue.update"], "the update must reach its audit entry for this oracle to mean anything"
    after = await _observe(async_engine, issue_id)
    return issue_id, before, after, failed.status_code, refused


async def _issue_title(engine: AsyncEngine, issue_id: int) -> str:
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        issue = await session.get(Issue, issue_id)
        assert issue is not None
        return issue.title


@pytest.mark.asyncio
async def test_issue_update_is_rolled_back_when_its_audit_entry_fails(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_factory,
    test_department: Department,
    test_user_cro: User,
) -> None:
    actor_id = test_user_cro.id
    issue_id, before, after_failure, status_code, _ = await _update_with_unavailable_audit(
        db_session=db_session,
        async_engine=async_engine,
        client_factory=client_factory,
        actor_id=actor_id,
        department_id=test_department.id,
    )

    assert status_code == 500
    assert after_failure == before
    assert await _issue_title(async_engine, issue_id) == "Outbox atomicity issue"

    async with client_factory(headers=_as(actor_id)) as client:
        succeeded = await client.patch(f"/api/v1/issues/{issue_id}", json={"title": "Renamed with audit"})
    await db_session.rollback()
    assert succeeded.status_code == 200, succeeded.text
    assert await _issue_title(async_engine, issue_id) == "Renamed with audit"


@pytest.mark.asyncio
async def test_seeded_early_update_commit_is_caught(
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    client_factory,
    test_department: Department,
    test_user_cro: User,
) -> None:
    """Seeded violation: the applied update is committed before its audit entry is written."""
    actor_id, department_id = test_user_cro.id, test_department.id
    flush = db_session.flush
    committed_early: list[bool] = []

    async def flush_then_commit(*args, **kwargs):
        await flush(*args, **kwargs)
        if not committed_early:
            committed_early.append(True)
            await db_session.commit()

    _, before, after_failure, status_code, _ = await _update_with_unavailable_audit(
        db_session=db_session,
        async_engine=async_engine,
        client_factory=client_factory,
        actor_id=actor_id,
        department_id=department_id,
        before_request=lambda: monkeypatch.setattr(db_session, "flush", flush_then_commit),
    )

    assert committed_early == [True]
    assert status_code == 500
    # The atomicity oracle above (`after_failure == before`) rejects this outcome.
    assert after_failure != before
