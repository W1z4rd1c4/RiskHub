"""An approved delete archives the record through the archive plan, in the approval's unit of work.

Replaces the source-text lock that pinned `_approval_execution.delete_side_effects` to the
`archive_*_no_commit` helpers (#255): the decision is asserted over HTTP instead. Approval
records the archive metadata and exactly one ARCHIVE activity; when that audit fails, nothing
is committed, so the approval stays pending and the record stays live.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models import (
    ActivityAction,
    ActivityLog,
    ApprovalRequest,
    Control,
    Department,
    KeyRiskIndicator,
    Risk,
    User,
)
from tests.backend.pytest._app_targets import app_module
from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk

_MODELS = {"risk": Risk, "control": Control, "kri": KeyRiskIndicator}
# (audit module, archive audit function) per record kind.
_AUDIT_HOOKS = {
    "risk": ("app.core.audit.risk", "risk_archived"),
    "control": ("app.core.audit.control", "control_archived"),
    "kri": ("app.core.audit.kri", "kri_archived"),
}
_ROUTES = {"risk": "risks", "control": "controls", "kri": "kris"}


def _fail_archive_audit(monkeypatch: pytest.MonkeyPatch, kind: str, replacement) -> None:
    """Replace the archive audit wherever the entity lifecycle package binds it.

    The archive plan imports the audit function by name, so it must be patched where it
    is looked up; finding the binding by identity keeps this independent of which
    module inside the package holds the archive plan.
    """
    import pkgutil

    from app.services import _entity_mutation_lifecycle as package

    module_name, function_name = _AUDIT_HOOKS[kind]
    original = getattr(app_module(module_name), function_name)
    patched = []
    for info in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
        module = app_module(info.name)
        for local, value in list(vars(module).items()):
            if value is original:
                monkeypatch.setattr(module, local, replacement)
                patched.append(f"{info.name}.{local}")
    assert patched, f"no {package.__name__} module binds {module_name}.{function_name}"


async def _create_record(db: AsyncSession, kind: str, *, department: Department, owner: User) -> int:
    risk = await create_test_risk(
        db,
        department_id=department.id,
        owner_id=owner.id,
        risk_id_code=f"UOW-{kind.upper()}",
        name=f"Approved delete {kind}",
    )
    if kind == "risk":
        return risk.id
    if kind == "control":
        control = await create_test_control(
            db, department_id=department.id, owner_id=owner.id, name="Approved delete control"
        )
        return control.id
    kri = await create_test_kri(db, risk_id=risk.id, metric_name="Approved delete KRI")
    return kri.id


async def _observe(engine: AsyncEngine, kind: str, record_id: int, approval_id: int) -> dict:
    """A fresh session sees only what was committed."""
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        record = await session.get(_MODELS[kind], record_id)
        approval = await session.get(ApprovalRequest, approval_id)
        archive_rows = (
            await session.scalars(
                select(ActivityLog).where(
                    ActivityLog.entity_type == kind,
                    ActivityLog.entity_id == record_id,
                    ActivityLog.action == ActivityAction.ARCHIVE,
                )
            )
        ).all()
        assert record is not None and approval is not None
        return {
            "archived": (record.is_archived, record.archived_by_id, record.archived_at is not None),
            "approval": (approval.status.value, approval.resolved_by_id),
            "archive_activity": [(row.actor_id, row.changes) for row in archive_rows],
        }


async def _request_delete(client: AsyncClient, kind: str, record_id: int) -> int:
    response = await client.delete(f"/api/v1/{_ROUTES[kind]}/{record_id}", params={"reason": f"Delete {kind}"})
    assert response.status_code == 202, response.text
    return response.json()["approval_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["risk", "control", "kri"])
async def test_approved_delete_archives_once_with_audit(
    kind: str,
    async_engine: AsyncEngine,
    client_approval_requester: AsyncClient,
    client_risk_manager: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_risk_manager: User,
) -> None:
    record_id = await _create_record(db_session, kind, department=test_department, owner=test_user_cro)
    approval_id = await _request_delete(client_approval_requester, kind, record_id)
    approver_id = test_user_risk_manager.id
    assert (await _observe(async_engine, kind, record_id, approval_id))["archived"] == (False, None, False)

    response = await client_risk_manager.post(
        f"/api/v1/approvals/{approval_id}/approve", json={"resolution_notes": "Approve delete request"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    after = await _observe(async_engine, kind, record_id, approval_id)
    assert after["archived"] == (True, approver_id, True)
    assert after["approval"] == ("APPROVED", approver_id)
    assert after["archive_activity"] == [(approver_id, {"is_archived": {"old": False, "new": True}})]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["risk", "control", "kri"])
async def test_approved_delete_audit_failure_commits_nothing(
    kind: str,
    async_engine: AsyncEngine,
    client_approval_requester: AsyncClient,
    client_factory,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    test_department: Department,
    test_user_cro: User,
    test_user_risk_manager: User,
) -> None:
    record_id = await _create_record(db_session, kind, department=test_department, owner=test_user_cro)
    approval_id = await _request_delete(client_approval_requester, kind, record_id)
    before = await _observe(async_engine, kind, record_id, approval_id)
    approver_id = test_user_risk_manager.id

    async def failing_audit(*args, **kwargs) -> None:
        raise RuntimeError("archive audit unavailable")

    _fail_archive_audit(monkeypatch, kind, failing_audit)
    async with client_factory(
        headers={"X-Mock-User-Id": str(approver_id)}, raise_app_exceptions=False
    ) as client:
        response = await client.post(
            f"/api/v1/approvals/{approval_id}/approve", json={"resolution_notes": "Approve delete request"}
        )
    await db_session.rollback()

    assert response.status_code == 500
    after = await _observe(async_engine, kind, record_id, approval_id)
    assert after == before
    assert after["archived"] == (False, None, False)
    assert after["approval"][0].startswith("PENDING")
    assert after["archive_activity"] == []
