"""Targeted regression tests for Wave 4D remediation fixes (HIGH-2..HIGH-11, MED-1..MED-5, CRIT-2, C6)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core._permissions.issues import get_issue_scope_clause
from app.core.datetime_utils import utc_now
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.core.owner_reference_validation import validate_active_owner_reference
from app.models import (
    ActivityLog,
    ApprovalActionType,
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalScenario,
    ApprovalStatus,
    Control,
    ControlRiskLink,
    Department,
    GlobalConfig,
    GovernedMutationImpactLock,
    GovernedMutationProposal,
    Issue,
    IssueException,
    IssueRemediationPlan,
    KeyRiskIndicator,
    Notification,
    NotificationType,
    OutboxEvent,
    Permission,
    Risk,
    RiskQuestionnaire,
    Role,
    RolePermission,
    User,
    Vendor,
    VendorContract,
    VendorKRILink,
    VendorSubOutsourcing,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.global_config import ConfigDefaults, clear_config_cache
from app.models.kri_history import KRIValueHistory
from app.models.risk import RiskStatus
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.models.user import AccessScope
from app.schemas.approval_request import ApprovalRequestCreate, ApprovalResourceTypeEnum
from app.schemas.kri import KRIHistoryEdit
from app.schemas.vendor_sub_outsourcing import VendorSubOutsourcingUpdate
from app.services._approval_execution.authorization import (
    assert_can_approve,
    assert_can_reject,
)
from app.services._approval_execution.kri_generic_edit import _apply_kri_generic_edit
from app.services._approval_execution.results import SideEffectOutcome
from app.services._approval_queue.delete_intake import build_delete_intake_plan
from app.services._authorization_capabilities.approvals import approval_capabilities
from app.services._control_execution.link_governance import (
    create_control_risk_link,
    delete_control_risk_link,
)
from app.services._control_execution.projection import redact_links_for_visible_risks
from app.services._deadline_execution.plans import has_recent_deadline_notification
from app.services._entity_mutation_lifecycle.archive_plans import (
    archive_risk_detail,
    assert_can_request_delete_control,
    assert_can_request_delete_kri,
    assert_can_request_delete_risk,
)
from app.services._entity_mutation_lifecycle.direct_apply import (
    apply_risk_update_directly,
)
from app.services._entity_mutation_lifecycle.lifecycle import restore_kri_detail
from app.services._entity_mutation_lifecycle.policy import prepare_kri_update
from app.services._ict_register_lifecycle.threat_links import require_risk_end_access
from app.services._kri_history.governance import correct_kri_history_governance
from app.services._kri_history.workflow import _has_history_correction_access
from app.services._monitoring_status.config import get_kri_monitoring_config
from app.services._monitoring_status.queries import (
    apply_kri_monitoring_status_filter,
    kri_monitoring_status_expression,
)
from app.services._monitoring_status.types import KRIMonitoringStatus
from app.services._risk_questionnaires.policy import can_act_on_questionnaire
from app.services._risk_questionnaires.repository import list_questionnaire_inbox
from app.services._risk_questionnaires.workflow import send_questionnaire_for_risk
from app.services._riskhub_config.global_config import validate_global_config_value
from app.services._vendor_governance.sub_outsourcing_lifecycle import (
    update_vendor_sub_outsourcing_detail,
)
from app.services._vendor_links.kri_bridge import assign_vendors_to_kri
from app.services._vendor_workflow.policy import apply_vendor_visibility_scope
from app.services.issue_deadline_service import IssueDeadlineService
from app.services.kri_deadline_service import KRIDeadlineService
from app.services.kri_deadline_support import load_kri_deadline_config
from app.services.questionnaire_deadline_service import QuestionnaireDeadlineService

pytestmark = pytest.mark.asyncio


async def _make_department(db: AsyncSession, code: str, name: str) -> Department:
    dept = Department(code=code, name=name, is_active=True)
    db.add(dept)
    await db.flush()
    return dept


async def _make_role_with_perms(db: AsyncSession, name: str, perms: list[tuple[str, str]]) -> Role:
    role = Role(name=name, display_name=name.replace("_", " ").title(), is_active=True)
    db.add(role)
    await db.flush()
    for resource, action in perms:
        perm = (
            await db.execute(select(Permission).where(Permission.resource == resource, Permission.action == action))
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(resource=resource, action=action, description=f"{resource}:{action}")
            db.add(perm)
            await db.flush()
        db.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db.flush()
    return role


async def _make_user(
    db: AsyncSession,
    *,
    email: str,
    name: str,
    role_id: int,
    department_id: int | None,
    is_active: bool = True,
    access_scope: AccessScope = AccessScope.DEPARTMENT,
) -> User:
    user = User(
        email=email,
        name=name,
        role_id=role_id,
        department_id=department_id,
        is_active=is_active,
        access_scope=access_scope,
    )
    db.add(user)
    await db.flush()
    return user


async def _reload_user(db: AsyncSession, user_id: int) -> User:
    from app.core.user_query_options import user_selectinload_options

    return (
        await db.execute(
            select(User)
            .options(*user_selectinload_options(include_permissions=True))
            .where(User.id == user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _make_risk(
    db: AsyncSession,
    *,
    code: str,
    department_id: int,
    owner_id: int | None,
    is_archived: bool = False,
) -> Risk:
    risk = Risk(
        risk_id_code=code,
        name=f"Risk {code}",
        process="Operations",
        description="desc",
        category="Operational",
        department_id=department_id,
        owner_id=owner_id,
        risk_type="operational",
        status=RiskStatus.active.value,
        gross_probability=3,
        gross_impact=3,
        net_probability=2,
        net_impact=2,
        is_archived=is_archived,
    )
    db.add(risk)
    await db.flush()
    return risk


async def _make_kri(
    db: AsyncSession,
    *,
    risk: Risk,
    name: str,
    current_value: float = 50.0,
    lower_limit: float = 0.0,
    upper_limit: float = 80.0,
    frequency: str = "quarterly",
    last_period_end: date | None = None,
    reporting_owner_id: int | None = None,
    is_archived: bool = False,
) -> KeyRiskIndicator:
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name=name,
        description="desc",
        current_value=current_value,
        lower_limit=lower_limit,
        upper_limit=upper_limit,
        unit="%",
        frequency=frequency,
        last_period_end=last_period_end,
        reporting_owner_id=reporting_owner_id,
        is_archived=is_archived,
    )
    db.add(kri)
    await db.flush()
    return kri


# ---------------------------------------------------------------------------
# 1. HIGH-2: Stale primary_approver_id bypass
# ---------------------------------------------------------------------------


async def test_high2_stale_primary_approver_blocked_when_reassigned_or_out_of_scope(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    test_user_employee: User,
):
    other_dept = await _make_department(db_session, "H2-OTHER", "High2 Other Dept")
    new_owner = await _make_user(
        db_session,
        email="h2-new-owner@test.com",
        name="New Risk Owner",
        role_id=test_role_employee.id,
        department_id=test_department.id,
    )
    risk = await _make_risk(db_session, code="R-H2-001", department_id=test_department.id, owner_id=new_owner.id)
    # Stale primary_approver_id still points to test_user_employee even though ownership moved to new_owner
    scenario_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk.id,
        resource_name=risk.name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        primary_approver_id=test_user_employee.id,
        reason="Test scenario approval",
        status=ApprovalStatus.PENDING,
        scenario_approver_roles=["risk_owner", "risk_manager", "cro"],
    )
    db_session.add(scenario_approval)
    await db_session.commit()

    from sqlalchemy.orm import selectinload

    scenario_approval = (
        await db_session.execute(
            select(ApprovalRequest)
            .options(selectinload(ApprovalRequest.governed_mutation_proposal))
            .where(ApprovalRequest.id == scenario_approval.id)
        )
    ).scalar_one()

    # Even within the same department, old owner no longer owns the risk -> blocked on approve & reject
    with pytest.raises(AuthorizationError, match="Access denied"):
        await assert_can_approve(db_session, scenario_approval, test_user_employee)
    with pytest.raises(AuthorizationError, match="Access denied"):
        await assert_can_reject(db_session, scenario_approval, test_user_employee)

    # Legacy approval (scenario_approver_roles=None): moving old primary approver out of department blocks approval
    outsider_risk = await _make_risk(
        db_session, code="R-H2-002", department_id=other_dept.id, owner_id=test_user_cro.id
    )
    legacy_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=outsider_risk.id,
        resource_name=outsider_risk.name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        primary_approver_id=test_user_employee.id,
        reason="Test legacy approval",
        status=ApprovalStatus.PENDING,
        scenario_approver_roles=None,
    )
    db_session.add(legacy_approval)
    await db_session.commit()
    legacy_approval = (
        await db_session.execute(
            select(ApprovalRequest)
            .options(selectinload(ApprovalRequest.governed_mutation_proposal))
            .where(ApprovalRequest.id == legacy_approval.id)
        )
    ).scalar_one()

    with pytest.raises(AuthorizationError, match="Access denied"):
        await assert_can_approve(db_session, legacy_approval, test_user_employee)

    # Capabilities respect has_resource_access=False
    caps = approval_capabilities(
        approval=legacy_approval,
        current_user=test_user_employee,
        has_resource_access=False,
    )
    assert caps.can_approve is False
    assert caps.is_primary_approver is False


# ---------------------------------------------------------------------------
# 2. HIGH-3: KRI monitoring status SQL filters during 15-day grace window
# ---------------------------------------------------------------------------


async def test_high3_kri_monitoring_status_sql_matches_grace_window_and_legacy_frequency(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    risk = await _make_risk(db_session, code="R-H3-001", department_id=test_department.id, owner_id=test_user_cro.id)
    # 2026-04-05 is inside the 15-day grace window after Q1 (2026-03-31); Q4 (2025-12-31) is NOT overdue.
    grace_day = date(2026, 4, 5)
    breach_kri = await _make_kri(
        db_session,
        risk=risk,
        name="H3 Grace Breach",
        current_value=95.0,
        lower_limit=0.0,
        upper_limit=80.0,
        frequency="quarterly",
        last_period_end=date(2025, 12, 31),
    )
    warning_kri = await _make_kri(
        db_session,
        risk=risk,
        name="H3 Grace Warning",
        current_value=75.0,
        lower_limit=0.0,
        upper_limit=80.0,
        frequency="quarterly",
        last_period_end=date(2025, 12, 31),
    )
    optimal_kri = await _make_kri(
        db_session,
        risk=risk,
        name="H3 Grace Optimal Legacy Freq",
        current_value=20.0,
        lower_limit=0.0,
        upper_limit=80.0,
        frequency="legacy_custom",
        last_period_end=date(2025, 12, 31),
    )
    await db_session.commit()

    kri_ids = [breach_kri.id, warning_kri.id, optimal_kri.id]

    for expected_status, expected_id in (
        (KRIMonitoringStatus.breach, breach_kri.id),
        (KRIMonitoringStatus.warning, warning_kri.id),
        (KRIMonitoringStatus.optimal, optimal_kri.id),
    ):
        stmt = apply_kri_monitoring_status_filter(
            select(KeyRiskIndicator.id).where(KeyRiskIndicator.id.in_(kri_ids)),
            monitoring_status=expected_status,
            today=grace_day,
            warning_upper_margin_ratio=0.1,
        )
        matched = list((await db_session.execute(stmt)).scalars().all())
        assert matched == [expected_id], f"Expected {expected_status} to match {expected_id}, got {matched}"

    expr = kri_monitoring_status_expression(today=grace_day, warning_upper_margin_ratio=0.1)
    rows = dict(
        (await db_session.execute(select(KeyRiskIndicator.id, expr).where(KeyRiskIndicator.id.in_(kri_ids)))).all()
    )
    assert rows == {
        breach_kri.id: "breach",
        warning_kri.id: "warning",
        optimal_kri.id: "optimal",
    }


# ---------------------------------------------------------------------------
# 3. HIGH-4: KRI<->Vendor Bridge (visibility leak, confused deputy, lock)
# ---------------------------------------------------------------------------


async def test_high4_kri_vendor_bridge_hides_unreadable_blocks_confused_deputy_and_enforces_lock(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = await _make_department(db_session, "H4-OTHER", "High4 Other Dept")
    role = await _make_role_with_perms(
        db_session,
        "h4_dept_editor",
        [("risks", "read"), ("risks", "write"), ("vendors", "read"), ("vendors", "write")],
    )
    dept_user = await _make_user(
        db_session,
        email="h4-editor@test.com",
        name="H4 Editor",
        role_id=role.id,
        department_id=test_department.id,
    )
    dept_user = await _reload_user(db_session, dept_user.id)

    risk = await _make_risk(db_session, code="R-H4-001", department_id=test_department.id, owner_id=dept_user.id)
    kri = await _make_kri(db_session, risk=risk, name="H4 Bridge KRI")
    visible_vendor = Vendor(
        name="H4 Visible Vendor",
        process="Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=dept_user.id,
    )
    hidden_vendor = Vendor(
        name="H4 Hidden Vendor",
        process="Operations",
        department_id=other_dept.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add_all([visible_vendor, hidden_vendor])
    await db_session.flush()
    db_session.add(VendorKRILink(vendor_id=hidden_vendor.id, kri_id=kri.id))
    await db_session.commit()

    # 1. prepare_kri_update hides unreadable vendor from current_vendor_ids and never unlinks it
    _, normalized_ids, current_ids = await prepare_kri_update(
        db_session,
        kri_id=kri.id,
        update_data={"linked_vendor_ids": [visible_vendor.id]},
        current_user=dept_user,
    )
    assert current_ids == []
    assert normalized_ids == [visible_vendor.id]

    await assign_vendors_to_kri(
        db_session,
        kri=kri,
        current_user=dept_user,
        linked_vendor_ids=[visible_vendor.id],
    )
    await db_session.commit()
    linked_ids = set(
        (await db_session.execute(select(VendorKRILink.vendor_id).where(VendorKRILink.kri_id == kri.id)))
        .scalars()
        .all()
    )
    assert linked_ids == {hidden_vendor.id, visible_vendor.id}

    # 2. Confused deputy: CRO approving edit queued by dept_user cannot link hidden_vendor
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=dept_user.id,
        reason="Confused deputy vendor edit",
        status=ApprovalStatus.PENDING,
        pending_changes={
            "linked_vendor_ids": {"old": [visible_vendor.id], "new": [visible_vendor.id, hidden_vendor.id]}
        },
    )
    db_session.add(approval)
    await db_session.commit()

    from sqlalchemy.orm import selectinload

    loaded_kri = (
        await db_session.execute(
            select(KeyRiskIndicator)
            .options(selectinload(KeyRiskIndicator.vendor_links).selectinload(VendorKRILink.vendor))
            .where(KeyRiskIndicator.id == kri.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    with pytest.raises(NotFoundError, match="Vendor not found"):
        await _apply_kri_generic_edit(
            db_session,
            approval,
            loaded_kri,
            approval.pending_changes,
            test_user_cro,
            approval.id,
        )

    # 3. Vendor locked by pending governed mutation cannot be mutated via KRI bridge
    lock_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.VENDOR,
        resource_id=visible_vendor.id,
        resource_name=visible_vendor.name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Pending promotion to protected",
        status=ApprovalStatus.PENDING,
    )
    db_session.add(lock_approval)
    await db_session.flush()
    proposal = GovernedMutationProposal(
        proposal_id="00000000-0000-0000-0000-000000000404",
        proposal_version=1,
        schema_version=1,
        approval_request_id=lock_approval.id,
        mutation_kind="vendor.edit",
        primary_resource_type="vendor",
        primary_resource_id=visible_vendor.id,
        primary_resource_name=visible_vendor.name,
        scenario_snapshot={},
        base_versions={"vendor": visible_vendor.governance_version},
        before_snapshot={},
        after_snapshot={},
        derived_impact_snapshot={},
        proposed_changes={},
        impacted_resources_snapshot=[],
        requested_by_id=test_user_cro.id,
    )
    db_session.add(proposal)
    await db_session.flush()
    db_session.add(
        GovernedMutationImpactLock(
            proposal_id=proposal.id,
            resource_type="vendor",
            resource_id=visible_vendor.id,
            base_governance_version=visible_vendor.governance_version,
        )
    )
    await db_session.commit()

    with pytest.raises(ConflictError):
        await prepare_kri_update(
            db_session,
            kri_id=kri.id,
            update_data={"linked_vendor_ids": []},
            current_user=dept_user,
        )


# ---------------------------------------------------------------------------
# 4. HIGH-5: Delete intake type confusion & re-archiving archived entities
# ---------------------------------------------------------------------------


async def test_high5_delete_intake_rejects_unsupported_types_and_already_archived(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    for unsupported in (
        ApprovalResourceTypeEnum.vendor,
        ApprovalResourceTypeEnum.asset,
        ApprovalResourceTypeEnum.process,
        ApprovalResourceTypeEnum.threat,
    ):
        with pytest.raises(ValidationError, match="Unsupported resource_type"):
            await build_delete_intake_plan(
                db=db_session,
                request_data=ApprovalRequestCreate(resource_type=unsupported, resource_id=1, reason="test"),
                current_user=test_user_cro,
            )

    archived_risk = await _make_risk(
        db_session, code="R-H5-ARCH", department_id=test_department.id, owner_id=test_user_cro.id, is_archived=True
    )
    archived_control = Control(
        name="H5 Archived Control",
        description="desc",
        department_id=test_department.id,
        control_owner_id=test_user_cro.id,
        is_archived=True,
    )
    live_risk = await _make_risk(
        db_session, code="R-H5-LIVE", department_id=test_department.id, owner_id=test_user_cro.id, is_archived=False
    )
    archived_kri = await _make_kri(db_session, risk=live_risk, name="H5 Archived KRI", is_archived=True)
    db_session.add(archived_control)
    await db_session.commit()

    with pytest.raises(ValidationError, match="already archived"):
        await assert_can_request_delete_risk(db_session, risk_id=archived_risk.id, current_user=test_user_cro)
    with pytest.raises(ValidationError, match="already archived"):
        await assert_can_request_delete_control(db_session, control_id=archived_control.id, current_user=test_user_cro)
    with pytest.raises(ValidationError, match="already archived"):
        await assert_can_request_delete_kri(db_session, kri_id=archived_kri.id, current_user=test_user_cro)


# ---------------------------------------------------------------------------
# 5. HIGH-6: Risk-end write escalation, archived Control<->Risk links + audit, ORM redaction
# ---------------------------------------------------------------------------


async def test_high6_ict_risk_write_escalation_and_control_risk_link_guards_and_redaction(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    other_dept = await _make_department(db_session, "H6-OTHER", "High6 Other Dept")
    role = await _make_role_with_perms(
        db_session,
        "h6_reporter",
        [("risks", "read"), ("risks", "write"), ("threats", "read"), ("threats", "write")],
    )
    reporter = await _make_user(
        db_session,
        email="h6-reporter@test.com",
        name="H6 Reporter",
        role_id=role.id,
        department_id=test_department.id,
    )
    reporter = await _reload_user(db_session, reporter.id)

    other_risk = await _make_risk(db_session, code="R-H6-OTHER", department_id=other_dept.id, owner_id=test_user_cro.id)
    await _make_kri(db_session, risk=other_risk, name="H6 Reporter KRI", reporting_owner_id=reporter.id)
    await db_session.commit()

    # Reporter can read other_risk via KRI reporting ownership, but MUST NOT get write access on Risk<->Threat links
    with pytest.raises(AuthorizationError, match="Access denied"):
        await require_risk_end_access(
            db_session,
            risk_id=other_risk.id,
            current_user=reporter,
            other_resource="threats",
            require_write=True,
        )

    # Archived Control / Archived Risk links rejected with 409; live link emits ActivityLog
    live_risk = await _make_risk(
        db_session, code="R-H6-LIVE", department_id=test_department.id, owner_id=test_user_cro.id
    )
    archived_risk = await _make_risk(
        db_session, code="R-H6-ARCH", department_id=test_department.id, owner_id=test_user_cro.id, is_archived=True
    )
    live_control = Control(
        name="H6 Live Control",
        description="desc",
        department_id=test_department.id,
        control_owner_id=test_user_cro.id,
    )
    archived_control = Control(
        name="H6 Archived Control",
        description="desc",
        department_id=test_department.id,
        control_owner_id=test_user_cro.id,
        is_archived=True,
    )
    db_session.add_all([live_control, archived_control])
    await db_session.commit()

    with pytest.raises(HTTPException) as exc_ctrl:
        await create_control_risk_link(
            db_session,
            control_id=archived_control.id,
            risk_id=live_risk.id,
            effectiveness="effective",
            notes=None,
            current_user=test_user_cro,
        )
    assert exc_ctrl.value.status_code == 409

    with pytest.raises(HTTPException) as exc_risk:
        await create_control_risk_link(
            db_session,
            control_id=live_control.id,
            risk_id=archived_risk.id,
            effectiveness="effective",
            notes=None,
            current_user=test_user_cro,
        )
    assert exc_risk.value.status_code == 409

    created = await create_control_risk_link(
        db_session,
        control_id=live_control.id,
        risk_id=live_risk.id,
        effectiveness="effective",
        notes="test",
        current_user=test_user_cro,
    )
    link_id = created.link.id
    link_logs = (
        (
            await db_session.execute(
                select(ActivityLog).where(
                    ActivityLog.entity_type == ActivityEntityType.CONTROL_RISK_LINK.value,
                    ActivityLog.entity_id == link_id,
                    ActivityLog.action == ActivityAction.LINK.value,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(link_logs) == 1

    # Redacting unreadable risk MUST NOT mutate tracked ORM link.risk_id on subsequent commit
    hidden_link = ControlRiskLink(control_id=live_control.id, risk_id=other_risk.id, effectiveness="effective")
    db_session.add(hidden_link)
    await db_session.commit()
    from sqlalchemy.orm import selectinload

    tracked = (
        await db_session.execute(
            select(ControlRiskLink)
            .options(selectinload(ControlRiskLink.risk), selectinload(ControlRiskLink.control))
            .where(ControlRiskLink.id == hidden_link.id)
        )
    ).scalar_one()
    outsider_dept_user = await _make_user(
        db_session,
        email="h6-viewer@test.com",
        name="H6 Viewer",
        role_id=role.id,
        department_id=test_department.id,
    )
    outsider_dept_user = await _reload_user(db_session, outsider_dept_user.id)
    redacted = await redact_links_for_visible_risks(db_session, current_user=outsider_dept_user, links=[tracked])
    assert redacted[0].risk is None
    assert tracked.risk is not None
    await db_session.commit()  # Would fail with IntegrityError if tracked ORM row was mutated!

    await delete_control_risk_link(
        db_session,
        control_id=live_control.id,
        risk_id=live_risk.id,
        current_user=test_user_cro,
    )
    unlink_logs = (
        (
            await db_session.execute(
                select(ActivityLog).where(
                    ActivityLog.entity_type == ActivityEntityType.CONTROL_RISK_LINK.value,
                    ActivityLog.entity_id == link_id,
                    ActivityLog.action == ActivityAction.UNLINK.value,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(unlink_logs) == 1


# ---------------------------------------------------------------------------
# 6. HIGH-8: Questionnaire owner sync, archived risk & inactive owner guards
# ---------------------------------------------------------------------------


async def test_high8_questionnaire_owner_sync_and_archived_inactive_guards(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    test_user_employee: User,
):
    new_owner = await _make_user(
        db_session,
        email="h8-new-owner@test.com",
        name="H8 New Owner",
        role_id=test_role_employee.id,
        department_id=test_department.id,
    )
    inactive_owner = await _make_user(
        db_session,
        email="h8-inactive@test.com",
        name="H8 Inactive",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        is_active=False,
    )
    risk = await _make_risk(
        db_session, code="R-H8-001", department_id=test_department.id, owner_id=test_user_employee.id
    )
    archived_risk = await _make_risk(
        db_session, code="R-H8-ARCH", department_id=test_department.id, owner_id=test_user_employee.id, is_archived=True
    )
    inactive_owner_risk = await _make_risk(
        db_session, code="R-H8-INACT", department_id=test_department.id, owner_id=inactive_owner.id
    )
    await db_session.commit()

    # Cannot send questionnaire for archived risk or inactive owner
    with pytest.raises(HTTPException) as exc_arch:
        await send_questionnaire_for_risk(db=db_session, risk_id=archived_risk.id, current_user=test_user_cro)
    assert exc_arch.value.status_code == 409

    with pytest.raises(HTTPException) as exc_inact:
        await send_questionnaire_for_risk(db=db_session, risk_id=inactive_owner_risk.id, current_user=test_user_cro)
    assert exc_inact.value.status_code == 400

    # Send on live risk, then reassign owner via apply_risk_update_directly
    q = await send_questionnaire_for_risk(db=db_session, risk_id=risk.id, current_user=test_user_cro)
    await db_session.commit()
    assert q.assigned_to_user_id == test_user_employee.id

    await apply_risk_update_directly(
        db_session,
        risk=risk,
        update_data={"owner_id": new_owner.id},
        current_user=test_user_cro,
    )
    await db_session.refresh(q)
    assert q.assigned_to_user_id == new_owner.id

    loaded_new_owner = await _reload_user(db_session, new_owner.id)
    assert can_act_on_questionnaire(test_user_employee, q) is False
    assert can_act_on_questionnaire(loaded_new_owner, q) is True
    assert [item.id for item in await list_questionnaire_inbox(db_session, test_user_employee)] == []
    assert [item.id for item in await list_questionnaire_inbox(db_session, loaded_new_owner)] == [q.id]

    # Deadline service skips archived risks and inactive assignees
    now = datetime(2026, 2, 2, 10, 0, tzinfo=UTC)  # Monday
    due_soon = now + timedelta(days=ConfigDefaults.QUESTIONNAIRE_PRE_DUE_REMINDER_DAYS)
    db_session.add_all(
        [
            RiskQuestionnaire(
                risk_id=archived_risk.id,
                assigned_to_user_id=test_user_employee.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.sent,
                template_key="risk_owner_reassessment",
                template_version="v2",
                sent_at=now - timedelta(days=1),
                due_at=due_soon,
            ),
            RiskQuestionnaire(
                risk_id=inactive_owner_risk.id,
                assigned_to_user_id=inactive_owner.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.sent,
                template_key="risk_owner_reassessment",
                template_version="v2",
                sent_at=now - timedelta(days=1),
                due_at=due_soon,
            ),
        ]
    )
    await db_session.commit()

    dl_res = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert dl_res["notifications_created"] == 0


# ---------------------------------------------------------------------------
# 7. HIGH-10 & MED-4: KRI limit inversion & archived parent risk restore
# ---------------------------------------------------------------------------


async def test_high10_and_med4_kri_limit_inversion_and_archived_parent_restore(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
):
    risk = await _make_risk(db_session, code="R-H10-001", department_id=test_department.id, owner_id=test_user_cro.id)
    kri = await _make_kri(db_session, risk=risk, name="H10 Limit KRI", lower_limit=10.0, upper_limit=50.0)
    await db_session.commit()

    # Concurrent edit lowered upper_limit to 20; pending approval tries to set lower_limit=30 (old=10 matches!)
    kri.upper_limit = 20.0
    await db_session.commit()
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_cro.id,
        reason="Test KRI limit inversion",
        status=ApprovalStatus.PENDING,
        pending_changes={"lower_limit": {"old": 10.0, "new": 30.0}},
    )
    db_session.add(approval)
    await db_session.commit()

    result = await _apply_kri_generic_edit(
        db_session, approval, kri, approval.pending_changes, test_user_cro, approval.id
    )
    assert result.outcome == SideEffectOutcome.AUTO_REJECTED
    assert kri.lower_limit == 10.0

    # MED-4: cannot restore archived KRI whose parent Risk is archived
    risk.is_archived = True
    kri.is_archived = True
    await db_session.commit()
    with pytest.raises(ConflictError, match="archived risk"):
        await restore_kri_detail(db=db_session, kri_id=kri.id, current_user=test_user_cro)


# ---------------------------------------------------------------------------
# 8. HIGH-11: CRO-only bypass, direct correction audit + breach event, scope narrowing
# ---------------------------------------------------------------------------


async def test_high11_cro_only_bypass_audit_breach_and_history_scope(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_risk_manager: User,
):
    other_dept = await _make_department(db_session, "H11-OTHER", "High11 Other Dept")
    risk = await _make_risk(db_session, code="R-H11-001", department_id=test_department.id, owner_id=test_user_cro.id)
    kri = await _make_kri(
        db_session,
        risk=risk,
        name="H11 Breach KRI",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=80.0,
        last_period_end=date(2025, 12, 31),
        reporting_owner_id=test_user_cro.id,
    )
    entry = KRIValueHistory(
        kri_id=kri.id,
        value=50.0,
        period_start=date(2025, 10, 1),
        period_end=date(2025, 12, 31),
        lower_limit=0.0,
        upper_limit=80.0,
        unit="%",
        breach_status="within",
        recorded_by_id=test_user_cro.id,
    )
    db_session.add(entry)

    # Configure CRO-only scenarios for kri_history_correction and risk_delete
    for key in ("kri_history_correction", "risk_delete"):
        scenario = (
            await db_session.execute(select(ApprovalScenario).where(ApprovalScenario.key == key))
        ).scalar_one_or_none()
        if scenario is None:
            db_session.add(
                ApprovalScenario(
                    key=key,
                    display_name=key,
                    description=f"Test scenario {key}",
                    requires_approval=True,
                    approver_roles=["cro"],
                )
            )
        else:
            scenario.requires_approval = True
            scenario.approver_roles = ["cro"]
    await db_session.commit()

    # Grant production risk_manager write/delete permissions (conftest role is minimal)
    for resource, action in (("risks", "write"), ("risks", "delete")):
        perm = (
            await db_session.execute(
                select(Permission).where(Permission.resource == resource, Permission.action == action)
            )
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(resource=resource, action=action, description=f"{resource}:{action}")
            db_session.add(perm)
            await db_session.flush()
        existing_rp = (
            await db_session.execute(
                select(RolePermission).where(
                    RolePermission.role_id == test_user_risk_manager.role_id,
                    RolePermission.permission_id == perm.id,
                )
            )
        ).scalar_one_or_none()
        if existing_rp is None:
            db_session.add(RolePermission(role_id=test_user_risk_manager.role_id, permission_id=perm.id))
    await db_session.commit()
    rm_user = await _reload_user(db_session, test_user_risk_manager.id)

    # Risk Manager cannot bypass CRO-only kri_history_correction -> queues approval instead!
    import json

    rm_res = await correct_kri_history_governance(
        db=db_session,
        kri_id=kri.id,
        entry_id=entry.id,
        data=KRIHistoryEdit(value=55.0, reason="RM attempt"),
        current_user=rm_user,
    )
    assert rm_res.status_code == 202
    assert "approval_id" in json.loads(rm_res.body)

    # Risk Manager cannot bypass CRO-only risk_delete -> queues approval instead!
    rm_del = await archive_risk_detail(
        db=db_session,
        risk_id=risk.id,
        reason="RM delete attempt",
        current_user=rm_user,
    )
    assert rm_del.kind == "approval_queued"

    # CRO applies direct correction moving latest value into breach -> emits kri_updated + kri.breach_detected
    cro_res = await correct_kri_history_governance(
        db=db_session,
        kri_id=kri.id,
        entry_id=entry.id,
        data=KRIHistoryEdit(value=99.0, reason="CRO correction into breach"),
        current_user=test_user_cro,
    )
    assert cro_res.value == 99.0

    kri_update_logs = (
        (
            await db_session.execute(
                select(ActivityLog).where(
                    ActivityLog.entity_type == ActivityEntityType.KRI.value,
                    ActivityLog.entity_id == kri.id,
                    ActivityLog.action == ActivityAction.UPDATE.value,
                )
            )
        )
        .scalars()
        .all()
    )
    assert any(log.changes and "current_value" in log.changes for log in kri_update_logs)

    breach_events = (
        (
            await db_session.execute(
                select(OutboxEvent).where(
                    OutboxEvent.event_type == "kri.breach_detected",
                    OutboxEvent.aggregate_id == kri.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(breach_events) == 1

    # Sibling-KRI reporting owner from another department cannot correct another KRI's history
    role = await _make_role_with_perms(db_session, "h11_sibling_writer", [("risks", "read"), ("risks", "write")])
    sibling_user = await _make_user(
        db_session,
        email="h11-sibling@test.com",
        name="H11 Sibling",
        role_id=role.id,
        department_id=other_dept.id,
    )
    sibling_user = await _reload_user(db_session, sibling_user.id)
    await _make_kri(db_session, risk=risk, name="H11 Sibling KRI", reporting_owner_id=sibling_user.id)
    await db_session.commit()

    assert await _has_history_correction_access(db_session, sibling_user, kri) is False


# ---------------------------------------------------------------------------
# 9. MED-1, MED-5, CRIT-2, & Area 6 CRITICAL C6
# ---------------------------------------------------------------------------


async def test_group9_config_nan_sub_outsourcing_owner_vendor_issues_deadlines_and_c6(
    db_session: AsyncSession,
    client_cro: AsyncClient,
    test_department: Department,
    test_user_cro: User,
    test_user_risk_manager: User,
    test_user_employee: User,
    test_user_platform_admin: User,
):
    # MED-1: NaN / Inf / out-of-range float global config validation + safe fallback
    cfg = GlobalConfig(
        key="kri_warning_upper_margin_ratio",
        value="0.1",
        value_type="string",
        category="monitoring",
        display_name="KRI Warning Margin",
        is_editable=True,
    )
    for bad_val in ("NaN", "inf", "-inf", "1.5", "-0.1", "not_a_number"):
        with pytest.raises(ValidationError):
            validate_global_config_value(cfg, bad_val)

    cfg.value = "NaN"
    db_session.add(cfg)
    await db_session.commit()
    clear_config_cache()
    mon_cfg = await get_kri_monitoring_config(db_session)
    assert mon_cfg.warning_upper_margin_ratio == ConfigDefaults.KRI_WARNING_UPPER_MARGIN_RATIO

    # kri_reminder_days_before config lookup
    db_session.add(
        GlobalConfig(
            key="kri_reminder_days_before",
            value="9",
            value_type="int",
            category="notifications",
            display_name="KRI Reminder Days Before",
            is_editable=True,
        )
    )
    await db_session.commit()
    clear_config_cache()
    kri_cfg = await load_kri_deadline_config(db_session)
    assert kri_cfg["advance_reminder_days"] == 9

    # Sub-outsourcing contract_id reassignment blocked when child references predecessor_id
    vendor = Vendor(
        name="G9 Chain Vendor",
        process="Operations",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add(vendor)
    await db_session.flush()
    c1 = VendorContract(vendor_id=vendor.id, contract_reference="C-G9-1")
    c2 = VendorContract(vendor_id=vendor.id, contract_reference="C-G9-2")
    db_session.add_all([c1, c2])
    await db_session.flush()
    parent_so = VendorSubOutsourcing(
        vendor_id=vendor.id,
        contract_id=c1.id,
        sub_provider_name="Tier 1 Sub",
    )
    db_session.add(parent_so)
    await db_session.flush()
    child_so = VendorSubOutsourcing(
        vendor_id=vendor.id,
        contract_id=c1.id,
        predecessor_id=parent_so.id,
        sub_provider_name="Tier 2 Sub",
    )
    db_session.add(child_so)
    await db_session.commit()

    with pytest.raises(ValidationError, match="downstream sub-outsourcing"):
        await update_vendor_sub_outsourcing_detail(
            db=db_session,
            vendor_id=vendor.id,
            entry_id=parent_so.id,
            payload=VendorSubOutsourcingUpdate(contract_id=c2.id),
            current_user=test_user_cro,
        )

    # Platform Admin rejected as Risk/Control/Reporting owner
    for label in ("Risk owner", "Control owner", "Reporting owner"):
        with pytest.raises(HTTPException) as exc_admin:
            await validate_active_owner_reference(db_session, user_id=test_user_platform_admin.id, label=label)
        assert exc_admin.value.status_code == 400
        assert "Platform Admin" in exc_admin.value.detail

    # Non-privileged vendor owner without vendors:read cannot see department_id IS NULL vendor
    no_vendor_read_role = await _make_role_with_perms(db_session, "g9_no_vendor_read", [("risks", "read")])
    no_vr_user = await _make_user(
        db_session,
        email="g9-novr@test.com",
        name="No VR",
        role_id=no_vendor_read_role.id,
        department_id=test_department.id,
    )
    no_vr_user = await _reload_user(db_session, no_vr_user.id)
    deptless_vendor = Vendor(
        name="Deptless Vendor",
        process="Operations",
        department_id=None,
        outsourcing_owner_user_id=no_vr_user.id,
    )
    db_session.add(deptless_vendor)
    await db_session.commit()

    scoped_vendors = (
        (await db_session.execute(apply_vendor_visibility_scope(select(Vendor.id), no_vr_user))).scalars().all()
    )
    assert deptless_vendor.id not in scoped_vendors

    # get_issue_scope_clause returns false() when user lacks issues:read
    issue_clause = await get_issue_scope_clause(db_session, no_vr_user)
    assert issue_clause is not None
    assert str(issue_clause) == "false"

    # Department detail excludes exception-suppressed issues from open_issue_count & overdue_issue_count
    now = utc_now()
    suppressed_issue = Issue(
        title="G9 Suppressed Open Overdue Issue",
        severity="high",
        status="open",
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
        opened_at=now - timedelta(days=5),
        due_at=now - timedelta(days=1),
    )
    db_session.add(suppressed_issue)
    await db_session.flush()
    db_session.add(
        IssueException(
            issue_id=suppressed_issue.id,
            status="approved",
            reason="Active exception",
            requested_by_id=test_user_cro.id,
            approved_by_id=test_user_cro.id,
            approved_at=now - timedelta(hours=1),
            expires_at=now + timedelta(days=10),
        )
    )
    await db_session.commit()

    dept_resp = await client_cro.get(f"/api/v1/departments/{test_department.id}")
    assert dept_resp.status_code == 200
    assert dept_resp.json()["open_issue_count"] == 0
    assert dept_resp.json()["overdue_issue_count"] == 0

    # Multi-recipient deadline dedupe scopes by user_id
    db_session.add(
        Notification(
            user_id=test_user_employee.id,
            type=NotificationType.KRI_BREACH_DETECTED,
            title="Breach",
            message="KRI is above limit",
            resource_type="kri",
            resource_id=99999,
            created_at=now,
        )
    )
    await db_session.commit()
    assert (
        await has_recent_deadline_notification(
            db_session,
            resource_type="kri",
            resource_id=99999,
            notification_type=NotificationType.KRI_BREACH_DETECTED,
            lookback_days=7,
            now=now,
            user_id=test_user_employee.id,
        )
        is True
    )
    assert (
        await has_recent_deadline_notification(
            db_session,
            resource_type="kri",
            resource_id=99999,
            notification_type=NotificationType.KRI_BREACH_DETECTED,
            lookback_days=7,
            now=now,
            user_id=test_user_risk_manager.id,
        )
        is False
    )

    # C6 + Reopen bug in IssueDeadlineService:
    # 1) Manually closed issue without remediation plan is NOT reopened when old exception expires
    # 2) Query filters out unrelated closed issues and avoids cascading selectin scans on issue_links/linked entities
    manual_closed_issue = Issue(
        title="G9 Manual Closed No Plan",
        severity="medium",
        status="closed",
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
        opened_at=now - timedelta(days=20),
        closed_at=now - timedelta(days=5),
        due_at=now - timedelta(days=10),
    )
    unrelated_closed_issue = Issue(
        title="G9 Unrelated Closed",
        severity="low",
        status="closed",
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
        opened_at=now - timedelta(days=10),
        closed_at=now - timedelta(days=2),
        due_at=now + timedelta(days=60),
    )
    db_session.add_all([manual_closed_issue, unrelated_closed_issue])
    await db_session.flush()
    db_session.add(
        IssueException(
            issue_id=manual_closed_issue.id,
            status="approved",
            reason="Old expired exception",
            requested_by_id=test_user_cro.id,
            approved_by_id=test_user_cro.id,
            approved_at=now - timedelta(days=15),
            expires_at=now - timedelta(hours=1),
        )
    )
    await db_session.commit()

    executed_sql: list[str] = []
    sync_engine = db_session.bind.sync_engine

    def _capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        executed_sql.append(statement.lower())

    event.listen(sync_engine, "before_cursor_execute", _capture_sql)
    try:
        issue_dl = await IssueDeadlineService.check_issue_deadlines(db_session, now=now)
    finally:
        event.remove(sync_engine, "before_cursor_execute", _capture_sql)

    assert issue_dl["total_checked"] == 2  # suppressed_issue + manual_closed_issue; excludes unrelated_closed_issue
    assert issue_dl["exceptions_expired"] == 1
    assert issue_dl["reopened"] == 0
    await db_session.refresh(manual_closed_issue)
    assert manual_closed_issue.status == "closed"
    # Verify cascading selectin scans on issue_links and linked business tables did NOT happen
    for forbidden in ("from issue_links", "from risks", "from controls", "from control_executions", "from vendors"):
        assert not any(forbidden in sql for sql in executed_sql), f"Unexpected cascading scan: {forbidden}"

    # Also verify defense-in-depth: _expire_exceptions does not reopen when another active exception exists
    from types import SimpleNamespace

    synthetic_expired = IssueException(
        id=9001,
        issue_id=manual_closed_issue.id,
        status="approved",
        reason="Expired",
        expires_at=now - timedelta(hours=1),
    )
    synthetic_active = IssueException(
        id=9002,
        issue_id=manual_closed_issue.id,
        status="approved",
        reason="Active",
        approved_at=now - timedelta(minutes=30),
        expires_at=now + timedelta(days=10),
    )
    synthetic_issue = SimpleNamespace(
        id=manual_closed_issue.id,
        title="Dual Exception Issue",
        status="closed",
        closed_at=now - timedelta(days=1),
        department_id=test_department.id,
        remediation_plan=IssueRemediationPlan(
            issue_id=manual_closed_issue.id,
            status="active",
            progress_percent=10,
        ),
        exceptions=[synthetic_expired, synthetic_active],
    )
    # Use a no-op add on a mock session check via _active_exception guard
    assert IssueDeadlineService._active_exception(synthetic_issue, now) is synthetic_active

    # Also verify KRIDeadlineService breach fan-out still works cleanly when one recipient already notified
    risk_k = await _make_risk(
        db_session, code="R-G9-KRI", department_id=test_department.id, owner_id=test_user_employee.id
    )
    breach_kri = await _make_kri(
        db_session,
        risk=risk_k,
        name="G9 Breach KRI",
        current_value=95.0,
        lower_limit=0.0,
        upper_limit=80.0,
    )
    await db_session.flush()
    db_session.add(
        Notification(
            user_id=test_user_employee.id,
            type=NotificationType.KRI_BREACH_DETECTED,
            title="Existing owner alert",
            message=f"KRI '{breach_kri.metric_name}' is above limit.",
            resource_type="kri",
            resource_id=breach_kri.id,
            created_at=now - timedelta(hours=1),
        )
    )
    await db_session.commit()
    kri_dl = await KRIDeadlineService.check_kri_deadlines(db_session, today=now.date(), now=now)
    assert kri_dl["breached"] >= 1
    rm_notifs = (
        (
            await db_session.execute(
                select(Notification).where(
                    Notification.user_id == test_user_risk_manager.id,
                    Notification.resource_type == "kri",
                    Notification.resource_id == breach_kri.id,
                    Notification.type == NotificationType.KRI_BREACH_DETECTED,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rm_notifs) == 1


@pytest.mark.asyncio
async def test_r1c_dept_manager_fallback_primary_approver_and_unloaded_permissions(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_employee: User,
    test_user_risk_manager: User,
):
    from sqlalchemy.orm import selectinload

    dept_manager = await _make_user(
        db_session,
        name="R1C Dept Manager Fallback",
        email="r1c-dept-mgr@example.com",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
    )
    test_department.manager_id = dept_manager.id
    await db_session.flush()

    # Load manager WITHOUT Role.permissions to also verify MissingGreenlet fix (#1)
    unloaded_manager = (
        await db_session.execute(
            select(User)
            .options(selectinload(User.role), selectinload(User.department))
            .where(User.id == dept_manager.id)
        )
    ).scalar_one()

    risk = await _make_risk(
        db_session,
        code="R-R1C-MGR",
        department_id=test_department.id,
        owner_id=None,
    )
    kri = await _make_kri(db_session, risk=risk, name="R1C Fallback KRI")
    control = Control(
        name="R1C Fallback Control",
        description="Control without risk owner",
        frequency="monthly",
        status="active",
        department_id=test_department.id,
    )
    db_session.add(control)
    await db_session.flush()

    created_approvals: dict[ApprovalResourceType, ApprovalRequest] = {}
    for res_type, res_id in (
        (ApprovalResourceType.RISK, risk.id),
        (ApprovalResourceType.KRI, kri.id),
        (ApprovalResourceType.CONTROL, control.id),
    ):
        approval = ApprovalRequest(
            resource_type=res_type,
            resource_id=res_id,
            resource_name=f"Fallback {res_type.value}",
            action_type=ApprovalActionType.EDIT,
            status=ApprovalStatus.PENDING,
            requested_by_id=test_user_employee.id,
            primary_approver_id=dept_manager.id,
            scenario_key="risk_edit_priority",
            scenario_approver_roles=["risk_owner", "risk_manager", "cro"],
            pending_changes={"description": {"old": "a", "new": "b"}},
            reason="Test manager fallback",
        )
        db_session.add(approval)
        await db_session.flush()
        created_approvals[res_type] = approval
        await assert_can_approve(db_session, approval, unloaded_manager)
        await assert_can_reject(db_session, approval, unloaded_manager)

    # Once department manager changes, stale manager is blocked
    test_department.manager_id = test_user_risk_manager.id
    await db_session.flush()
    with pytest.raises(AuthorizationError):
        await assert_can_approve(db_session, created_approvals[ApprovalResourceType.RISK], unloaded_manager)
    with pytest.raises(AuthorizationError):
        await assert_can_reject(db_session, created_approvals[ApprovalResourceType.RISK], unloaded_manager)


@pytest.mark.asyncio
async def test_r1c_approved_risk_edit_syncs_open_questionnaire_owner(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    test_user_employee: User,
):
    from app.services._approval_execution.edit_risk_control import _apply_edit_risk_control

    new_owner = await _make_user(
        db_session,
        name="R1C New Risk Owner",
        email="r1c-new-owner@example.com",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
    )
    risk = await _make_risk(
        db_session,
        code="R-R1C-QSYNC",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
    )
    questionnaire = await send_questionnaire_for_risk(
        db=db_session,
        risk_id=risk.id,
        current_user=test_user_cro,
    )
    assert questionnaire.assigned_to_user_id == test_user_employee.id

    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk.id,
        resource_name=risk.name,
        action_type=ApprovalActionType.EDIT,
        status=ApprovalStatus.APPROVED,
        requested_by_id=test_user_employee.id,
        pending_changes={"owner_id": {"old": test_user_employee.id, "new": new_owner.id}},
        reason="Approved owner reassignment",
    )
    db_session.add(approval)
    await db_session.flush()

    result = await _apply_edit_risk_control(db_session, approval, test_user_cro)
    assert result.outcome == SideEffectOutcome.APPLIED
    await db_session.refresh(questionnaire)
    assert questionnaire.assigned_to_user_id == new_owner.id


@pytest.mark.asyncio
async def test_r1c_approved_kri_history_correction_emits_breach_outbox_event(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    test_user_employee: User,
):
    from app.services._kri_history.approval_execution import apply_approved_kri_history_correction

    reporter = await _make_user(
        db_session,
        name="R1C KRI Reporter",
        email="r1c-kri-reporter@example.com",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
    )
    risk = await _make_risk(
        db_session,
        code="R-R1C-HIST",
        department_id=test_department.id,
        owner_id=test_user_employee.id,
    )
    kri = await _make_kri(
        db_session,
        risk=risk,
        name="R1C Approved Correction KRI",
        current_value=25.0,
        lower_limit=10.0,
        upper_limit=50.0,
        reporting_owner_id=reporter.id,
    )
    entry = KRIValueHistory(
        kri_id=kri.id,
        value=25.0,
        lower_limit=10.0,
        upper_limit=50.0,
        unit="%",
        breach_status="within",
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        recorded_at=utc_now(),
        recorded_by_id=reporter.id,
    )
    db_session.add(entry)
    await db_session.flush()

    await apply_approved_kri_history_correction(
        db=db_session,
        kri=kri,
        entry=entry,
        new_value=88.0,
        corrected_by=test_user_cro,
        approval_id=777,
    )
    await db_session.flush()

    events = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "kri.breach_detected",
                OutboxEvent.aggregate_id == kri.id,
            )
        )
    ).scalars().all()
    recipients = {event.payload["recipient_user_id"] for event in events}
    assert recipients == {reporter.id, test_user_employee.id}


@pytest.mark.asyncio
async def test_r1c_kri_vendor_links_require_vendors_read_and_auto_reject_inactive_requester(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
):
    no_vendor_role = await _make_role_with_perms(
        db_session,
        "r1c_no_vendor_role",
        [("risks", "read"), ("risks", "write")],
    )
    no_vendor_user_raw = await _make_user(
        db_session,
        name="R1C No Vendor User",
        email="r1c-no-vendor@example.com",
        role_id=no_vendor_role.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
    )
    no_vendor_user = await _reload_user(db_session, no_vendor_user_raw.id)
    inactive_requester = await _make_user(
        db_session,
        name="R1C Inactive Requester",
        email="r1c-inactive-req@example.com",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        access_scope=AccessScope.DEPARTMENT,
    )
    risk = await _make_risk(
        db_session,
        code="R-R1C-VLINK",
        department_id=test_department.id,
        owner_id=no_vendor_user.id,
    )
    kri = await _make_kri(db_session, risk=risk, name="R1C Vendor Link KRI")
    vendor = Vendor(
        name="R1C Linked Vendor",
        process="Core IT",
        vendor_type="it_service_provider",
        department_id=test_department.id,
        outsourcing_owner_user_id=test_user_cro.id,
    )
    db_session.add(vendor)
    await db_session.flush()
    db_session.add(VendorKRILink(vendor_id=vendor.id, kri_id=kri.id))
    await db_session.commit()

    # R1C #5: prepare_kri_update must treat hidden vendor as non-visible when caller lacks vendors:read
    _kri, normalized_ids, current_ids = await prepare_kri_update(
        db_session,
        kri_id=kri.id,
        update_data={"linked_vendor_ids": []},
        current_user=no_vendor_user,
    )
    assert normalized_ids == []
    assert current_ids == []

    # R1C #9: inactive requester during approved KRI vendor-link edit returns auto_rejected instead of 403
    inactive_requester.is_active = False
    await db_session.flush()
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        status=ApprovalStatus.PENDING,
        requested_by_id=inactive_requester.id,
        pending_changes={"linked_vendor_ids": {"old": [vendor.id], "new": []}},
        reason="Unlink vendor",
    )
    db_session.add(approval)
    await db_session.flush()

    result = await _apply_kri_generic_edit(
        db_session,
        approval,
        _kri,
        approval.pending_changes,
        test_user_cro,
        approval.id,
    )
    assert result.outcome == SideEffectOutcome.AUTO_REJECTED
    assert "no longer active" in (result.reason or "").lower()


@pytest.mark.asyncio
async def test_r2b_1_questionnaire_deadline_skips_former_owner_who_cannot_act(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    test_user_employee: User,
) -> None:
    """R2B #1: Former risk owner who can no longer act does not receive questionnaire deadline notifications."""
    new_owner = await _make_user(
        db_session,
        email="r2b1-dl-new-owner@example.com",
        name="R2B1 DL New Owner",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        is_active=True,
    )
    risk = await _make_risk(
        db_session,
        code="R-R2B1-DL",
        department_id=test_department.id,
        owner_id=new_owner.id,
    )
    now = datetime(2026, 2, 2, 10, 0, tzinfo=UTC)  # Monday
    due_soon = now + timedelta(days=ConfigDefaults.QUESTIONNAIRE_PRE_DUE_REMINDER_DAYS)
    # Stale assignee still points at active former owner test_user_employee (who is NOT owner and NOT dept head)
    stale_q = RiskQuestionnaire(
        risk_id=risk.id,
        assigned_to_user_id=test_user_employee.id,
        sent_by_user_id=test_user_cro.id,
        status=RiskQuestionnaireStatus.sent,
        template_key="risk_owner_reassessment",
        template_version="v2",
        sent_at=now - timedelta(days=1),
        due_at=due_soon,
    )
    db_session.add(stale_q)
    await db_session.commit()

    dl_res = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert dl_res["notifications_created"] == 0


@pytest.mark.asyncio
async def test_r2b_2_assert_can_cancel_rejects_inactive_user(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
) -> None:
    """R2B #2: Inactive requester or inactive privileged user is denied by assert_can_cancel."""
    from app.services._approval_execution.authorization import assert_can_cancel

    inactive_requester = await _make_user(
        db_session,
        email="r2b2-inactive-cancel@example.com",
        name="R2B2 Inactive Requester",
        role_id=test_role_employee.id,
        department_id=test_department.id,
        is_active=False,
    )
    risk = await _make_risk(
        db_session,
        code="R-R2B2-CANCEL",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk.id,
        resource_name=risk.name,
        action_type=ApprovalActionType.EDIT,
        status=ApprovalStatus.PENDING,
        requested_by_id=inactive_requester.id,
        reason="Pending edit",
    )
    db_session.add(approval)
    await db_session.commit()

    with pytest.raises(AuthorizationError, match="Access denied"):
        await assert_can_cancel(db_session, approval, inactive_requester)


@pytest.mark.asyncio
async def test_archive_detail_already_archived_no_duplicate_audit_preserves_timestamp_and_blocks_non_bypass(
    db_session: AsyncSession,
    test_department: Department,
    test_user_approval_requester: User,
    test_user_cro: User,
) -> None:
    """Direct archive keeps 204 without duplicate audit/timestamp overwrite; non-bypass rejects already-archived."""
    risk = await _make_risk(
        db_session,
        code="R-R2-IDEMP",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    await db_session.commit()

    first = await archive_risk_detail(
        db=db_session,
        risk_id=risk.id,
        reason="Initial archive",
        current_user=test_user_cro,
    )
    assert first.kind == "applied"
    assert first.response.status_code == 204
    await db_session.refresh(risk)
    first_archived_at = risk.archived_at
    assert first_archived_at is not None

    # Repeat direct archive keeps 204, preserves archived_at, and emits no duplicate ARCHIVE audit row
    second = await archive_risk_detail(
        db=db_session,
        risk_id=risk.id,
        reason="Idempotent re-archive",
        current_user=test_user_cro,
    )
    assert second.kind == "applied"
    assert second.response.status_code == 204
    await db_session.refresh(risk)
    assert risk.archived_at == first_archived_at

    archive_logs = (
        await db_session.execute(
            select(ActivityLog).where(
                ActivityLog.entity_type == ActivityEntityType.RISK.value,
                ActivityLog.entity_id == risk.id,
                ActivityLog.action == ActivityAction.ARCHIVE.value,
            )
        )
    ).scalars().all()
    assert len(archive_logs) == 1

    # Non-bypass requester cannot queue a delete approval for an already-archived entity
    with pytest.raises(ValidationError, match="Risk is already archived"):
        await archive_risk_detail(
            db=db_session,
            risk_id=risk.id,
            reason="Should not queue",
            current_user=test_user_approval_requester,
        )


