"""Regression tests for Wave 1 Track D audit findings (C-A5-06 through C-A5-19)."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.admin.structured_logs import _parse_log_entry, _read_log_file
from app.core.activity_logger import log_activity
from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.exceptions import ValidationError as DomainValidationError
from app.models import (
    ActivityLog,
    Control,
    Department,
    GlobalConfig,
    Issue,
    KeyRiskIndicator,
    OrphanedItem,
    QuarterlyMetricSnapshot,
    RefreshToken,
    Risk,
    RiskQuestionnaire,
    RiskTypeConfig,
    Role,
    User,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.issue import IssueSeverity, IssueStatus
from app.models.quarterly_metric_snapshot import SnapshotType
from app.models.risk import RiskStatus
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.schemas.access import AccessUserUpdate
from app.schemas.admin import OrphanFixRequest, OrphanFixResolution
from app.schemas.kri import KRICreate, KRIUpdate
from app.schemas.risk_questionnaire import RiskQuestionnaireDraftUpdate, RiskQuestionnaireSubmit
from app.schemas.riskhub import BatchSendRequest
from app.schemas.user import UserCreate, UserUpdate
from app.services._activity_log_query import build_activity_log_query_criteria, list_activity_log_entries
from app.services._auth_session_workflow import list_active_session_projections
from app.services._documentation_service import _load_documentation_entry_cached
from app.services._identity_access_lifecycle.profile_updates import create_user_profile, update_user_profile
from app.services._orphaned_items import OrphanResolutionConflict
from app.services._risk_questionnaires.validation import validate_submit_answers

# =============================================================================
# C-A5-06: Operational logs limit/action validation & structured log hardening
# =============================================================================


@pytest.mark.asyncio
async def test_operational_logs_limit_and_event_type_validation(
    client_platform_admin: AsyncClient,
    db_session: AsyncSession,
    test_user_platform_admin: User,
):
    await log_activity(
        db_session,
        entity_type=ActivityEntityType.USER,
        entity_id=test_user_platform_admin.id,
        entity_name=test_user_platform_admin.name,
        action=ActivityAction.FAILED_LOGIN,
        actor=test_user_platform_admin,
        description="Failed login test entry",
    )
    await db_session.commit()

    # Invalid limits must return 422 instead of DB 500
    for bad_limit in (-1, 0, 501):
        resp = await client_platform_admin.get("/api/v1/admin/logs", params={"limit": bad_limit})
        assert resp.status_code == 422, f"Expected 422 for limit={bad_limit}, got {resp.status_code}"

    # Invalid event_type must return 422 instead of SQLAlchemy LookupError 500
    bad_action_resp = await client_platform_admin.get("/api/v1/admin/logs", params={"event_type": "not_a_real_action"})
    assert bad_action_resp.status_code == 422

    # Case-insensitive valid enum values/names work cleanly
    for valid_action in ("failed_login", "FAILED_LOGIN"):
        resp = await client_platform_admin.get("/api/v1/admin/logs", params={"event_type": valid_action})
        assert resp.status_code == 200
        entries = resp.json()
        assert len(entries) >= 1
        assert entries[0]["event_type"] == "failed_login"
        assert entries[0]["level"] == "WARNING"

    # Empty / whitespace event_type is treated as unfiltered (200 OK)
    for blank_event_type in ("", "   "):
        blank_resp = await client_platform_admin.get("/api/v1/admin/logs", params={"event_type": blank_event_type})
        assert blank_resp.status_code == 200
        assert len(blank_resp.json()) >= 1


@pytest.mark.asyncio
async def test_activity_log_validates_action_and_entity_type_filters(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=777,
        entity_name="Validated Filter Risk",
        safe_entity_label="Validated Filter Risk",
        action=ActivityAction.CREATE,
        actor=test_user_cro,
        department_id=test_department.id,
    )
    await db_session.commit()

    # Invalid action or entity_type returns HTTP 422 instead of SQLAlchemy LookupError 500
    assert (await client_cro.get("/api/v1/activity-log", params={"action": "bogus_action"})).status_code == 422
    assert (await client_cro.get("/api/v1/activity-log", params={"entity_type": "bogus_entity"})).status_code == 422
    assert (
        await client_cro.get("/api/v1/activity-log", params=[("entity_type", "risk"), ("entity_type", "bogus")])
    ).status_code == 422

    # Case-insensitive enum values/names succeed
    for action_param, entity_param in (("create", "risk"), ("CREATE", "RISK")):
        resp = await client_cro.get(
            "/api/v1/activity-log",
            params={"action": action_param, "entity_type": entity_param},
        )
        assert resp.status_code == 200
        assert any(item["entity_id"] == 777 for item in resp.json()["items"])

    # Empty/whitespace action or entity_type behaves as unfiltered
    assert (await client_cro.get("/api/v1/activity-log", params={"action": "", "entity_type": "  "})).status_code == 200

    # Service-layer validation also fails closed with status_code=422
    bad_action_criteria = build_activity_log_query_criteria(
        skip=0,
        limit=10,
        entity_type=None,
        entity_id=None,
        actor_id=None,
        department_id=None,
        action="not_a_real_action",
        search=None,
        date_from=None,
        date_to=None,
    )
    with pytest.raises(DomainValidationError) as exc_action:
        await list_activity_log_entries(db=db_session, current_user=test_user_cro, criteria=bad_action_criteria)
    assert exc_action.value.status_code == 422

    bad_entity_criteria = build_activity_log_query_criteria(
        skip=0,
        limit=10,
        entity_type=["not_a_real_entity"],
        entity_id=None,
        actor_id=None,
        department_id=None,
        action=None,
        search=None,
        date_from=None,
        date_to=None,
    )
    with pytest.raises(DomainValidationError) as exc_entity:
        await list_activity_log_entries(db=db_session, current_user=test_user_cro, criteria=bad_entity_criteria)
    assert exc_entity.value.status_code == 422


def test_structured_logs_parse_guards_non_dict_and_null_level(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    assert _parse_log_entry("not-a-dict") is None
    assert _parse_log_entry([1, 2, 3]) is None
    assert _parse_log_entry(42) is None
    assert _parse_log_entry(None) is None

    null_level = _parse_log_entry({"level": None, "event": "null_level_event"})
    assert null_level is not None
    assert null_level.level == ""
    assert null_level.event == "null_level_event"

    int_level = _parse_log_entry({"level": 20, "event": "numeric_level_event"})
    assert int_level is not None
    assert int_level.level == "20"

    log_file = tmp_path / "app.json.log"
    log_file.write_text(
        "\n".join(
            [
                "null",
                "[1, 2, 3]",
                '"bare-string"',
                "123",
                json.dumps({"level": None, "event": "null_level"}),
                json.dumps({"level": 500, "event": "int_level"}),
                json.dumps({"level": "error", "event": "real_error"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("app.core.logging.get_log_directory", lambda: tmp_path)

    all_logs = _read_log_file("app.json.log", max_lines=50)
    assert [e.event for e in all_logs.entries] == ["null_level", "int_level", "real_error"]
    assert all_logs.file_path == "app.json.log"
    assert "/" not in all_logs.file_path and "\\" not in all_logs.file_path

    filtered_logs = _read_log_file("app.json.log", max_lines=50, filter_key="level", filter_value="ERROR")
    assert [e.event for e in filtered_logs.entries] == ["real_error"]


@pytest.mark.asyncio
async def test_structured_logs_endpoints_validate_lines_and_hide_absolute_path(
    client_platform_admin: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("app.core.logging.get_log_directory", lambda: tmp_path)

    assert (await client_platform_admin.get("/api/v1/admin/logs/recent", params={"lines": -1})).status_code == 422
    assert (await client_platform_admin.get("/api/v1/admin/logs/audit", params={"lines": 0})).status_code == 422

    recent = await client_platform_admin.get("/api/v1/admin/logs/recent")
    assert recent.status_code == 200
    assert recent.json()["file_path"] == "app.json.log"

    audit = await client_platform_admin.get("/api/v1/admin/logs/audit")
    assert audit.status_code == 200
    assert audit.json()["file_path"] == "audit.json.log"


# =============================================================================
# C-A5-07: Schema column-width bounds, password ValueError, risk_count updates
# =============================================================================


@pytest.mark.asyncio
async def test_schema_length_and_pattern_bounds(
    client_cro: AsyncClient,
    client_platform_admin: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    # RiskTypeCreate.code must match Risk.risk_type String(20)
    resp = await client_cro.post(
        "/api/v1/riskhub/risk-types",
        json={"code": "a" * 21, "display_name": "Too Long Code"},
    )
    assert resp.status_code == 422

    # RiskBase.risk_type max_length=20
    resp = await client_cro.post(
        "/api/v1/risks",
        json={
            "name": "Long Risk Type",
            "process": "Ops",
            "description": "desc",
            "risk_type": "a" * 21,
            "department_id": test_department.id,
        },
    )
    assert resp.status_code == 422

    # RiskTypeUpdate hex color regex and max_length constraints
    rt = RiskTypeConfig(code="custom_bound", display_name="Custom Bound", is_active=True, is_system=False)
    db_session.add(rt)
    await db_session.commit()
    await db_session.refresh(rt)

    assert (
        await client_cro.patch(f"/api/v1/riskhub/risk-types/{rt.id}", json={"color": "not-hex"})
    ).status_code == 422
    assert (
        await client_cro.patch(f"/api/v1/riskhub/risk-types/{rt.id}", json={"display_name": "x" * 101})
    ).status_code == 422
    assert (
        await client_cro.patch(f"/api/v1/riskhub/risk-types/{rt.id}", json={"icon": "i" * 51})
    ).status_code == 422

    # RoleHubCreate & RoleHubUpdate bounds
    assert (
        await client_cro.post(
            "/api/v1/riskhub/roles",
            json={"name": "long_desc_role", "display_name": "Long Desc", "description": "d" * 256},
        )
    ).status_code == 422
    role = Role(name="bound_role", display_name="Bound Role", is_active=True, is_system=False)
    db_session.add(role)
    await db_session.commit()
    await db_session.refresh(role)
    assert (
        await client_cro.patch(f"/api/v1/riskhub/roles/{role.id}", json={"display_name": "r" * 101})
    ).status_code == 422
    assert (
        await client_cro.patch(f"/api/v1/riskhub/roles/{role.id}", json={"description": "d" * 256})
    ).status_code == 422

    # DepartmentHubUpdate bounds
    assert (
        await client_cro.patch(f"/api/v1/riskhub/departments/{test_department.id}", json={"name": "n" * 101})
    ).status_code == 422
    assert (
        await client_cro.patch(f"/api/v1/riskhub/departments/{test_department.id}", json={"code": "c" * 51})
    ).status_code == 422

    # Snapshot notes max_length=500
    assert (
        await client_platform_admin.post("/api/v1/admin/snapshots/capture", params={"notes": "n" * 501})
    ).status_code == 422

    # User & Access schemas name/password bounds
    with pytest.raises(PydanticValidationError):
        UserCreate(email="bound@example.com", name="n" * 256, role_id=role.id, password="secret")
    with pytest.raises(PydanticValidationError):
        UserCreate(email="bound@example.com", name="Valid Name", role_id=role.id, password="p" * 129)
    with pytest.raises(PydanticValidationError):
        UserUpdate(name="n" * 256)
    with pytest.raises(PydanticValidationError):
        UserUpdate(password="p" * 129)
    with pytest.raises(PydanticValidationError):
        AccessUserUpdate(name="n" * 256)

    # Service-level ValueError -> DomainValidationError when password bypasses schema validation
    local_settings = Settings(mock_auth_enabled=True, debug=True, auth_mode="password")
    oversized_create = UserCreate.model_construct(
        email="oversized.create@example.com",
        name="Oversized Create",
        role_id=role.id,
        password="p" * 129,
        is_active=True,
        department_id=None,
        manager_id=None,
    )
    with pytest.raises(DomainValidationError, match="too long"):
        await create_user_profile(
            db=db_session,
            settings=local_settings,
            current_user=test_user_cro,
            user_data=oversized_create,
        )

    oversized_update = UserUpdate.model_construct(
        password="p" * 129,
        _fields_set={"password"},
    )
    with pytest.raises(DomainValidationError, match="too long"):
        await update_user_profile(
            db=db_session,
            settings=local_settings,
            current_user=test_user_cro,
            user_id=test_user_employee.id,
            user_data=oversized_update,
        )


@pytest.mark.asyncio
async def test_risk_type_update_and_restore_return_dynamic_active_risk_count(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    rt = RiskTypeConfig(
        code="dyn_type",
        display_name="Dynamic Type",
        color="#3b82f6",
        is_active=True,
        is_system=False,
        risk_count=0,
    )
    db_session.add(rt)
    await db_session.flush()

    db_session.add_all(
        [
            Risk(
                risk_id_code="DYN-R-01",
                name="Active 1",
                process="Ops",
                description="desc",
                department_id=test_department.id,
                owner_id=test_user_cro.id,
                risk_type="dyn_type",
                status=RiskStatus.active.value,
                is_archived=False,
            ),
            Risk(
                risk_id_code="DYN-R-02",
                name="Active 2",
                process="Ops",
                description="desc",
                department_id=test_department.id,
                owner_id=test_user_cro.id,
                risk_type="dyn_type",
                status=RiskStatus.active.value,
                is_archived=False,
            ),
            Risk(
                risk_id_code="DYN-R-03",
                name="Archived 1",
                process="Ops",
                description="desc",
                department_id=test_department.id,
                owner_id=test_user_cro.id,
                risk_type="dyn_type",
                status=RiskStatus.active.value,
                is_archived=True,
            ),
        ]
    )
    await db_session.commit()
    await db_session.refresh(rt)

    update_resp = await client_cro.patch(
        f"/api/v1/riskhub/risk-types/{rt.id}",
        json={"display_name": "Dynamic Type Renamed", "color": "#10b981"},
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["risk_count"] == 2

    delete_resp = await client_cro.delete(f"/api/v1/riskhub/risk-types/{rt.id}")
    assert delete_resp.status_code == 200
    assert delete_resp.json()["affected_risks"] == 2

    restore_resp = await client_cro.post(f"/api/v1/riskhub/risk-types/{rt.id}/restore")
    assert restore_resp.status_code == 200
    assert restore_resp.json()["risk_count"] == 2


# =============================================================================
# C-A5-09: Payload bounds on questionnaire answers and collection request lists
# =============================================================================


def test_schema_payload_and_list_bounds():
    # >200 keys
    too_many_keys = {f"k{i}": i for i in range(201)}
    for schema_cls in (RiskQuestionnaireDraftUpdate, RiskQuestionnaireSubmit):
        with pytest.raises(PydanticValidationError, match="at most 200 keys"):
            schema_cls(answers=too_many_keys)

    # Nesting depth >6 (root dict = 1, 6 nested dicts = depth 7)
    deep: dict[str, object] = {"leaf": 1}
    for _ in range(6):
        deep = {"nested": deep}
    for schema_cls in (RiskQuestionnaireDraftUpdate, RiskQuestionnaireSubmit):
        with pytest.raises(PydanticValidationError, match="nesting depth"):
            schema_cls(answers=deep)

    # Serialized JSON >256 KiB
    oversized_bytes = {"big": "x" * (256 * 1024 + 10)}
    for schema_cls in (RiskQuestionnaireDraftUpdate, RiskQuestionnaireSubmit):
        with pytest.raises(PydanticValidationError, match="bytes"):
            schema_cls(answers=oversized_bytes)

    # Non-finite float values (NaN / Inf / -Inf) rejected by allow_nan=False
    for non_finite in (float("nan"), float("inf"), float("-inf")):
        for schema_cls in (RiskQuestionnaireDraftUpdate, RiskQuestionnaireSubmit):
            with pytest.raises(PydanticValidationError, match="JSON-serializable"):
                schema_cls(answers={"score": non_finite})

    # Service-layer validation enforces the same bounds
    _missing, invalid = validate_submit_answers(template_version="v2", answers=too_many_keys)
    assert "_payload" in invalid
    _missing_nan, invalid_nan = validate_submit_answers(template_version="v2", answers={"score": float("nan")})
    assert "_payload" in invalid_nan

    # List max_length bounds
    with pytest.raises(PydanticValidationError):
        BatchSendRequest(select_all=False, risk_ids=list(range(1, 502)))
    with pytest.raises(PydanticValidationError):
        OrphanFixRequest(
            dry_run=True,
            resolutions=[OrphanFixResolution(orphan_id=i) for i in range(1, 502)],
        )
    with pytest.raises(PydanticValidationError):
        KRICreate(
            risk_id=1,
            metric_name="Metric",
            description="desc",
            current_value=1.0,
            lower_limit=0.0,
            upper_limit=10.0,
            linked_vendor_ids=list(range(1, 202)),
        )
    with pytest.raises(PydanticValidationError):
        KRICreate(
            risk_id=1,
            metric_name="Metric",
            description="desc",
            current_value=1.0,
            lower_limit=0.0,
            upper_limit=10.0,
            ensure_parent_risk_vendor_ids=list(range(1, 202)),
        )
    with pytest.raises(PydanticValidationError):
        KRIUpdate(linked_vendor_ids=list(range(1, 202)))


# =============================================================================
# C-A5-10: Audit logging for log config, snapshot, KRI trigger, clarifications
# =============================================================================


@pytest.mark.asyncio
async def test_audit_logging_for_admin_notification_and_questionnaire_actions(
    client_platform_admin: AsyncClient,
    client_cro: AsyncClient,
    client_employee: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_platform_admin: User,
    test_user_cro: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("app.api.v1.endpoints.admin.log_config.reconfigure_log_rotation", lambda **_kw: None)

    # 1. update_log_config emits before/after audit log
    log_cfg_resp = await client_platform_admin.post(
        "/api/v1/admin/logs/config",
        json={
            "app_log_rotation_size_mb": 25,
            "app_log_retention_count": 14,
            "audit_log_rotation_size_mb": 60,
            "audit_log_retention_count": 45,
        },
    )
    assert log_cfg_resp.status_code == 200

    log_cfg_audit = (
        await db_session.execute(
            select(ActivityLog)
            .where(
                ActivityLog.entity_type == ActivityEntityType.CONFIG,
                ActivityLog.action == ActivityAction.UPDATE,
                ActivityLog.actor_id == test_user_platform_admin.id,
            )
            .order_by(ActivityLog.id.desc())
        )
    ).scalars().first()
    assert log_cfg_audit is not None
    assert log_cfg_audit.changes is not None
    assert log_cfg_audit.changes["app_log_rotation_size_mb"] == {"old": 10, "new": 25}
    assert log_cfg_audit.changes["audit_log_retention_count"] == {"old": 30, "new": 45}

    # 2. capture_quarterly_snapshot emits audit log
    snap_resp = await client_platform_admin.post("/api/v1/admin/snapshots/capture", params={"notes": "Audit check"})
    assert snap_resp.status_code == 200

    snap_audit = (
        await db_session.execute(
            select(ActivityLog)
            .where(
                ActivityLog.entity_type == ActivityEntityType.CONFIG,
                ActivityLog.action == ActivityAction.CREATE,
                ActivityLog.actor_id == test_user_platform_admin.id,
            )
            .order_by(ActivityLog.id.desc())
        )
    ).scalars().first()
    assert snap_audit is not None
    assert snap_audit.changes == {"trigger_type": "manual"}

    # 3. trigger_kri_deadline_check emits audit log
    kri_trigger_resp = await client_cro.post("/api/v1/notifications/trigger-kri-check")
    assert kri_trigger_resp.status_code == 200

    kri_trigger_audit = (
        await db_session.execute(
            select(ActivityLog)
            .where(
                ActivityLog.entity_type == ActivityEntityType.KRI,
                ActivityLog.action == ActivityAction.UPDATE,
                ActivityLog.actor_id == test_user_cro.id,
            )
            .order_by(ActivityLog.id.desc())
        )
    ).scalars().first()
    assert kri_trigger_audit is not None
    assert kri_trigger_audit.changes == {"trigger_type": "manual"}

    # 4 & 5. Questionnaire clarification request and response emit audit logs + section_key bound
    risk = Risk(
        risk_id_code="R-AUDIT-Q-1",
        name="Audit Questionnaire Risk",
        process="Audit Process",
        description="desc",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_type="operational",
        status=RiskStatus.active.value,
    )
    db_session.add(risk)
    await db_session.flush()
    now = utc_now()
    questionnaire = RiskQuestionnaire(
        risk_id=risk.id,
        assigned_to_user_id=test_user_employee.id,
        sent_by_user_id=test_user_cro.id,
        status=RiskQuestionnaireStatus.submitted,
        template_key="risk_owner_reassessment",
        template_version="v2",
        answers={"risk_assessment.q8_outlook_trend": "stable"},
        sent_at=now - timedelta(days=2),
        due_at=now + timedelta(days=10),
        submitted_at=now - timedelta(days=1),
        submitted_by_user_id=test_user_employee.id,
    )
    db_session.add(questionnaire)
    await db_session.commit()
    await db_session.refresh(questionnaire)

    bad_section = await client_cro.post(
        f"/api/v1/questionnaires/{questionnaire.id}/clarifications",
        json={"section_key": "s" * 201, "request_message": "Too long section key"},
    )
    assert bad_section.status_code == 422

    req_resp = await client_cro.post(
        f"/api/v1/questionnaires/{questionnaire.id}/clarifications",
        json={"section_key": "questionnaire.sections.outlook", "request_message": "Clarify please"},
    )
    assert req_resp.status_code == 201
    clarification_id = req_resp.json()["id"]

    respond_resp = await client_employee.post(
        f"/api/v1/questionnaires/{questionnaire.id}/clarifications/{clarification_id}/respond",
        json={"response_message": "Clarified."},
    )
    assert respond_resp.status_code == 200

    clarification_audits = (
        await db_session.execute(
            select(ActivityLog)
            .where(
                ActivityLog.entity_type == ActivityEntityType.RISK_QUESTIONNAIRE,
                ActivityLog.entity_id == questionnaire.id,
                ActivityLog.action == ActivityAction.UPDATE,
            )
            .order_by(ActivityLog.id.asc())
        )
    ).scalars().all()
    assert len(clarification_audits) == 2
    assert clarification_audits[0].actor_id == test_user_cro.id
    assert clarification_audits[0].changes == {
        "event_type": "clarification_requested",
        "resource_id": clarification_id,
    }
    assert clarification_audits[1].actor_id == test_user_employee.id
    assert clarification_audits[1].changes == {
        "event_type": "clarification_responded",
        "resource_id": clarification_id,
    }


# =============================================================================
# C-A5-13 & C-A5-19: Search LIKE escaping, max_length=200, and sort_order 422
# =============================================================================


@pytest.mark.asyncio
async def test_search_like_wildcard_escaping_and_max_length_across_registers(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    risk_percent = Risk(
        risk_id_code="R-ESC-1",
        name="Loss 100% Threshold",
        process="Finance",
        description="literal percent",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        status=RiskStatus.active.value,
    )
    risk_plain = Risk(
        risk_id_code="R-ESC-2",
        name="Loss 1000 Threshold",
        process="Finance",
        description="no percent",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_type="operational",
        status=RiskStatus.active.value,
    )
    db_session.add_all([risk_percent, risk_plain])
    await db_session.flush()

    ctrl_underscore = Control(
        name="Check A_B Control",
        description="underscore literal",
        department_id=test_department.id,
        control_owner_id=test_user_cro.id,
        frequency="monthly",
        status="active",
    )
    ctrl_plain = Control(
        name="Check AXB Control",
        description="no underscore",
        department_id=test_department.id,
        control_owner_id=test_user_cro.id,
        frequency="monthly",
        status="active",
    )
    db_session.add_all([ctrl_underscore, ctrl_plain])

    kri_percent = KeyRiskIndicator(
        risk_id=risk_percent.id,
        metric_name="Uptime 99% Metric",
        description="literal percent",
        current_value=99.0,
        lower_limit=95.0,
        upper_limit=100.0,
        frequency="quarterly",
    )
    kri_plain = KeyRiskIndicator(
        risk_id=risk_percent.id,
        metric_name="Uptime 999 Metric",
        description="no percent",
        current_value=99.0,
        lower_limit=95.0,
        upper_limit=100.0,
        frequency="quarterly",
    )
    db_session.add_all([kri_percent, kri_plain])

    issue_underscore = Issue(
        title="Gap 25_pct Issue",
        description="literal underscore",
        severity=IssueSeverity.medium.value,
        status=IssueStatus.open.value,
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
    )
    issue_plain = Issue(
        title="Gap 25Xpct Issue",
        description="no underscore",
        severity=IssueSeverity.medium.value,
        status=IssueStatus.open.value,
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
    )
    db_session.add_all([issue_underscore, issue_plain])

    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=risk_percent.id,
        entity_name="100% Risk Label",
        safe_entity_label="100% Risk Label",
        action=ActivityAction.CREATE,
        actor=test_user_cro,
        department_id=test_department.id,
    )
    await log_activity(
        db_session,
        entity_type=ActivityEntityType.RISK,
        entity_id=risk_plain.id,
        entity_name="1000 Risk Label",
        safe_entity_label="1000 Risk Label",
        action=ActivityAction.CREATE,
        actor=test_user_cro,
        department_id=test_department.id,
    )
    await db_session.commit()

    # Escaped literal wildcard matching on all 5 surfaces
    risks_resp = await client_cro.get("/api/v1/risks", params={"search": "100%"})
    assert risks_resp.status_code == 200
    assert [item["id"] for item in risks_resp.json()["items"]] == [risk_percent.id]

    controls_resp = await client_cro.get("/api/v1/controls", params={"search": "A_B"})
    assert controls_resp.status_code == 200
    assert [item["id"] for item in controls_resp.json()["items"]] == [ctrl_underscore.id]

    kris_resp = await client_cro.get("/api/v1/kris", params={"search": "99%"})
    assert kris_resp.status_code == 200
    assert [item["id"] for item in kris_resp.json()["items"]] == [kri_percent.id]

    issues_resp = await client_cro.get("/api/v1/issues", params={"search": "25_pct"})
    assert issues_resp.status_code == 200
    assert [item["id"] for item in issues_resp.json()["items"]] == [issue_underscore.id]

    act_resp = await client_cro.get("/api/v1/activity-log", params={"search": "100%"})
    assert act_resp.status_code == 200
    assert [item["entity_id"] for item in act_resp.json()["items"]] == [risk_percent.id]

    # Search >200 chars rejected with 422 on all list, lookup, and unified export endpoints
    overlong = "a" * 201
    for path, param, extra_params in (
        ("/api/v1/risks", "search", {}),
        ("/api/v1/controls", "search", {}),
        ("/api/v1/kris", "search", {}),
        ("/api/v1/issues", "search", {}),
        ("/api/v1/assets", "search", {}),
        ("/api/v1/assets/lookups/departments", "search", {}),
        ("/api/v1/processes", "search", {}),
        ("/api/v1/processes/lookups/departments", "search", {}),
        ("/api/v1/threats", "search", {}),
        ("/api/v1/threats/lookups/risks", "search", {}),
        ("/api/v1/vendors/lookups/departments", "search", {}),
        ("/api/v1/reports/risks/export", "search", {"format": "csv"}),
        ("/api/v1/reports/controls/export", "search", {"format": "csv"}),
        ("/api/v1/reports/kris/export", "search", {"format": "csv"}),
        ("/api/v1/reports/vendors/export", "search", {"format": "csv"}),
        ("/api/v1/activity-log", "search", {}),
        ("/api/v1/activity-log/actors", "q", {}),
    ):
        resp = await client_cro.get(path, params={**extra_params, param: overlong})
        assert resp.status_code == 422, f"Expected 422 for {path}?{param}=<201>, got {resp.status_code}"

    # C-A5-19: Invalid sort_order on GET /risks must return 422
    assert (await client_cro.get("/api/v1/risks", params={"sort_order": "sideways"})).status_code == 422
    assert (await client_cro.get("/api/v1/risks", params={"sort_order": "asc"})).status_code == 200
    assert (await client_cro.get("/api/v1/risks", params={"sort_order": "desc"})).status_code == 200


# =============================================================================
# C-A5-15: Batch questionnaire error sanitization
# =============================================================================


@pytest.mark.asyncio
async def test_batch_send_questionnaires_hides_unexpected_exception_details(
    client_cro: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_send(*, db, risk_id: int, current_user):
        if risk_id == 101:
            raise RuntimeError("postgresql://secret:pass@internal-db/riskhub")
        raise DomainValidationError("Explicit domain validation message")

    monkeypatch.setattr("app.api.v1.endpoints.riskhub_questionnaires.send_questionnaire_for_risk", fake_send)

    resp = await client_cro.post(
        "/api/v1/riskhub/questionnaires/batch-send",
        json={"select_all": False, "risk_ids": [101, 102]},
    )
    assert resp.status_code == 200
    errors = resp.json()["errors"]
    assert errors == [
        "risk_id=101: Failed to send questionnaire",
        "risk_id=102: Explicit domain validation message",
    ]
    assert all("secret:pass" not in entry for entry in errors)


# =============================================================================
# C-A5-16: Atomic orphan batch rollback & read-only total_assets_value GETs
# =============================================================================


@pytest.mark.asyncio
async def test_fix_orphans_rolls_back_entire_batch_when_later_item_fails(
    client_platform_admin: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
):
    employee_id = test_user_employee.id
    risk1 = Risk(
        risk_id_code="R-ATOM-1",
        name="Atomic Orphan Risk 1",
        process="Ops",
        description="desc",
        department_id=test_department.id,
        owner_id=employee_id,
        risk_type="operational",
    )
    risk2 = Risk(
        risk_id_code="R-ATOM-2",
        name="Atomic Orphan Risk 2",
        process="Ops",
        description="desc",
        department_id=test_department.id,
        owner_id=employee_id,
        risk_type="operational",
    )
    db_session.add_all([risk1, risk2])
    await db_session.flush()

    orphan1 = OrphanedItem(
        item_type="risk",
        item_id=risk1.id,
        previous_owner_id=test_user_employee.id,
        status="pending",
    )
    orphan2 = OrphanedItem(
        item_type="risk",
        item_id=risk2.id,
        previous_owner_id=test_user_employee.id,
        status="pending",
    )
    db_session.add_all([orphan1, orphan2])
    await db_session.commit()

    from app.api.v1.endpoints.admin import orphans as orphans_module

    real_resolve = orphans_module.resolve_orphan_record
    call_count = 0

    async def fail_on_second(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise OrphanResolutionConflict("Simulated conflict on second batch item")
        return await real_resolve(*args, **kwargs)

    monkeypatch.setattr(orphans_module, "resolve_orphan_record", fail_on_second)

    resp = await client_platform_admin.post(
        "/api/v1/admin/fix-orphans",
        json={
            "dry_run": False,
            "resolutions": [
                {
                    "orphan_id": orphan1.id,
                    "new_owner_id": test_user_cro.id,
                    "department_id": test_department.id,
                },
                {
                    "orphan_id": orphan2.id,
                    "new_owner_id": test_user_cro.id,
                    "department_id": test_department.id,
                },
            ],
        },
    )
    assert resp.status_code == 409

    db_session.expire_all()
    await db_session.refresh(orphan1)
    await db_session.refresh(risk1)
    assert orphan1.status == "pending"
    assert risk1.owner_id == employee_id


@pytest.mark.asyncio
async def test_total_assets_value_gets_are_read_only_and_patch_upserts(
    client_cro: AsyncClient,
    client_employee: AsyncClient,
    db_session: AsyncSession,
):
    await db_session.execute(delete(GlobalConfig).where(GlobalConfig.key == "total_assets_value"))
    await db_session.commit()

    # All 3 GET endpoints return default projection without inserting into DB
    pub = await client_employee.get("/api/v1/riskhub/public-config/total_assets_value")
    assert pub.status_code == 200
    assert pub.json() == {"key": "total_assets_value", "value": 10000000000, "value_type": "int"}

    all_cfg = await client_cro.get("/api/v1/riskhub/config")
    assert all_cfg.status_code == 200
    thresholds = all_cfg.json().get("risk_thresholds", [])
    assert any(item["key"] == "total_assets_value" and item["value"] == "10000000000" for item in thresholds)

    cat_cfg = await client_cro.get("/api/v1/riskhub/config/risk_thresholds")
    assert cat_cfg.status_code == 200
    assert any(item["key"] == "total_assets_value" and item["value"] == "10000000000" for item in cat_cfg.json())

    persisted_after_gets = (
        await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == "total_assets_value"))
    ).scalar_one_or_none()
    assert persisted_after_gets is None

    # PATCH cleanly creates and updates the row inside its write transaction
    patch_resp = await client_cro.patch(
        "/api/v1/riskhub/config/total_assets_value",
        json={"value": "25000000000"},
    )
    assert patch_resp.status_code == 200
    patch_data = patch_resp.json()
    assert patch_data["id"] > 0
    assert patch_data["value"] == "25000000000"

    persisted_after_patch = (
        await db_session.execute(select(GlobalConfig).where(GlobalConfig.key == "total_assets_value"))
    ).scalar_one_or_none()
    assert persisted_after_patch is not None
    assert persisted_after_patch.value == "25000000000"


# =============================================================================
# C-A5-18: Pagination and non-blocking / cached file I/O
# =============================================================================


@pytest.mark.asyncio
async def test_access_sessions_and_snapshots_pagination(
    client_platform_admin: AsyncClient,
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_user_employee: User,
    test_user_cro: User,
):
    # Access users pagination
    full_access = await client_platform_admin.get("/api/v1/access/users")
    assert full_access.status_code == 200
    assert len(full_access.json()) >= 2

    paged_access = await client_platform_admin.get("/api/v1/access/users", params={"skip": 1, "limit": 1})
    assert paged_access.status_code == 200
    assert len(paged_access.json()) == 1
    assert paged_access.json()[0]["id"] == full_access.json()[1]["id"]
    assert (await client_platform_admin.get("/api/v1/access/users", params={"limit": 0})).status_code == 422

    # Department access users pagination
    dept_paged = await client_cro.get("/api/v1/access/users/my-department", params={"skip": 0, "limit": 1})
    assert dept_paged.status_code == 200
    assert len(dept_paged.json()) <= 1
    assert (await client_cro.get("/api/v1/access/users/my-department", params={"skip": -1})).status_code == 422

    # Active sessions pagination
    now = utc_now()
    db_session.add_all(
        [
            RefreshToken(
                user_id=test_user_employee.id,
                jti="jti-page-1",
                token_version=0,
                issued_at=now - timedelta(minutes=10),
                last_used_at=now - timedelta(minutes=2),
                expires_at=now + timedelta(days=1),
                created_ip="127.0.0.1",
                user_agent="pytest",
            ),
            RefreshToken(
                user_id=test_user_cro.id,
                jti="jti-page-2",
                token_version=0,
                issued_at=now - timedelta(minutes=8),
                last_used_at=now - timedelta(minutes=1),
                expires_at=now + timedelta(days=1),
                created_ip="127.0.0.1",
                user_agent="pytest",
            ),
        ]
    )
    # Snapshots pagination
    db_session.add_all(
        [
            QuarterlyMetricSnapshot(
                quarter="2025-Q1",
                year=2025,
                quarter_number=1,
                snapshot_type=SnapshotType.QUARTER_END,
                metrics={"active_risks": 1},
            ),
            QuarterlyMetricSnapshot(
                quarter="2025-Q2",
                year=2025,
                quarter_number=2,
                snapshot_type=SnapshotType.QUARTER_END,
                metrics={"active_risks": 2},
            ),
        ]
    )
    await db_session.commit()

    full_sessions = await client_platform_admin.get("/api/v1/admin/sessions")
    assert full_sessions.status_code == 200
    assert len(full_sessions.json()) >= 2

    paged_sessions = await client_platform_admin.get("/api/v1/admin/sessions", params={"skip": 1, "limit": 1})
    assert paged_sessions.status_code == 200
    assert len(paged_sessions.json()) == 1
    assert paged_sessions.json()[0]["user_id"] == full_sessions.json()[1]["user_id"]

    full_snaps = await client_platform_admin.get("/api/v1/admin/snapshots")
    assert full_snaps.status_code == 200
    assert len(full_snaps.json()) >= 2

    paged_snaps = await client_platform_admin.get("/api/v1/admin/snapshots", params={"skip": 1, "limit": 1})
    assert paged_snaps.status_code == 200
    assert len(paged_snaps.json()) == 1
    assert paged_snaps.json()[0]["quarter"] == full_snaps.json()[1]["quarter"]


@pytest.mark.asyncio
async def test_admin_sessions_pushes_sql_pagination_and_orders_ties_deterministically(
    client_platform_admin: AsyncClient,
    db_session: AsyncSession,
    test_user_employee: User,
    test_user_cro: User,
):
    # Verify SQL statement pushes OFFSET/LIMIT to DB rather than slicing in Python
    class _EmptyResult:
        def all(self) -> list[object]:
            return []

    mock_db = AsyncMock()
    mock_db.execute.return_value = _EmptyResult()
    await list_active_session_projections(mock_db, skip=2, limit=5)
    executed_stmt = mock_db.execute.await_args.args[0]
    assert executed_stmt._offset_clause is not None
    assert executed_stmt._offset_clause.value == 2
    assert executed_stmt._limit_clause is not None
    assert executed_stmt._limit_clause.value == 5

    # Verify deterministic secondary User.id.asc() tie-breaker across consecutive pages
    await db_session.execute(delete(RefreshToken))
    tied_ts = utc_now() - timedelta(minutes=3)
    db_session.add_all(
        [
            RefreshToken(
                user_id=test_user_employee.id,
                jti="jti-tie-emp",
                token_version=0,
                issued_at=tied_ts,
                last_used_at=tied_ts,
                expires_at=tied_ts + timedelta(days=1),
                created_ip="127.0.0.1",
                user_agent="pytest",
            ),
            RefreshToken(
                user_id=test_user_cro.id,
                jti="jti-tie-cro",
                token_version=0,
                issued_at=tied_ts,
                last_used_at=tied_ts,
                expires_at=tied_ts + timedelta(days=1),
                created_ip="127.0.0.1",
                user_agent="pytest",
            ),
        ]
    )
    await db_session.commit()

    expected_order = sorted([test_user_employee.id, test_user_cro.id])
    page1 = await client_platform_admin.get("/api/v1/admin/sessions", params={"skip": 0, "limit": 1})
    page2 = await client_platform_admin.get("/api/v1/admin/sessions", params={"skip": 1, "limit": 1})
    assert page1.status_code == 200
    assert page2.status_code == 200
    assert [page1.json()[0]["user_id"], page2.json()[0]["user_id"]] == expected_order


@pytest.mark.asyncio
async def test_structured_logs_and_docs_offload_io_and_cache_docs(
    client_platform_admin: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    to_thread_calls: list[str] = []
    real_to_thread = asyncio.to_thread

    async def spy_to_thread(func, /, *args, **kwargs):
        to_thread_calls.append(getattr(func, "__name__", str(func)))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr("app.api.v1.endpoints.admin.structured_logs.asyncio.to_thread", spy_to_thread)
    monkeypatch.setattr("app.services._documentation_service.asyncio.to_thread", spy_to_thread)
    monkeypatch.setattr("app.core.logging.get_log_directory", lambda: tmp_path)

    docs_dir = tmp_path / "docs" / "admin"
    docs_dir.mkdir(parents=True)
    doc_file = docs_dir / "getting-started.md"
    doc_file.write_text("---\ntitle: First Version\n---\nHello v1\n", encoding="utf-8")
    monkeypatch.setenv("RISKHUB_DOCS_BASE_DIR", str(tmp_path / "docs"))
    _load_documentation_entry_cached.cache_clear()

    logs_resp = await client_platform_admin.get("/api/v1/admin/logs/recent")
    assert logs_resp.status_code == 200
    assert "_read_log_file" in to_thread_calls

    docs_first = await client_platform_admin.get("/api/v1/admin/docs")
    assert docs_first.status_code == 200
    assert docs_first.json()["documents"][0]["title"] == "First Version"
    assert "_load_documentation_response" in to_thread_calls
    misses_after_first = _load_documentation_entry_cached.cache_info().misses

    docs_second = await client_platform_admin.get("/api/v1/admin/docs")
    assert docs_second.status_code == 200
    assert _load_documentation_entry_cached.cache_info().hits >= 1
    assert _load_documentation_entry_cached.cache_info().misses == misses_after_first

    # Updating the markdown file invalidates cache via mtime/size key
    doc_file.write_text("---\ntitle: Second Version Longer\n---\nHello v2 updated\n", encoding="utf-8")
    docs_third = await client_platform_admin.get("/api/v1/admin/docs")
    assert docs_third.status_code == 200
    assert docs_third.json()["documents"][0]["title"] == "Second Version Longer"
    assert _load_documentation_entry_cached.cache_info().misses == misses_after_first + 1
