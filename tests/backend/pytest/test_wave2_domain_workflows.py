"""Wave 2 Track A regression tests for domain workflows, approvals, KRIs, issues,
questionnaires, orphans, snapshots, department dependencies, and sub-outsourcing.

Covers audit findings:
C-A3-01, C-A3-02, C-A3-03, C-A3-04, C-A3-07, C-A3-08, C-A3-09, C-A3-10,
C-A3-13, C-A3-14, C-A3-15, C-A3-16 (+ C-A4-11), C-A3-17, C-A3-18, C-A3-19.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import asyncpg.exceptions as asyncpg_exceptions
import pytest
from fastapi import HTTPException
from sqlalchemy import delete, event, select
from sqlalchemy.dialects.postgresql.asyncpg import AsyncAdapt_asyncpg_dbapi
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core._snapshot_metrics.approvals import count_pending_approvals
from app.core._snapshot_metrics.kri import count_risks_without_kri
from app.core._snapshot_metrics.orphaned import count_orphaned_items
from app.core._snapshot_metrics.risk_control import calculate_control_coverage
from app.core.approval_helpers import (
    check_control_requires_privileged_approval,
    control_privileged_approval_requirements,
    get_primary_approver_for_control,
    get_primary_approver_for_risk,
)
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.exceptions import AuthorizationError, ConflictError, ValidationError
from app.models import (
    ActivityAction,
    ActivityEntityType,
    ActivityLog,
    ApprovalActionType,
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalScenario,
    ApprovalStatus,
    Asset,
    ControlRiskLink,
    Department,
    GlobalConfig,
    Issue,
    IssueException,
    IssueRemediationPlan,
    KeyRiskIndicator,
    Notification,
    NotificationType,
    OrphanedItem,
    OutboxEvent,
    Process,
    RiskQuestionnaire,
    Role,
    Threat,
    User,
    Vendor,
    VendorContract,
    VendorKRILink,
    VendorSubOutsourcing,
)
from app.models.global_config import clear_config_cache
from app.models.issue import IssueExceptionStatus, IssueRemediationStatus, IssueStatus
from app.models.key_risk_indicator import KRIFrequency
from app.models.kri_history import KRIValueHistory
from app.models.risk import ControlEffectiveness
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.schemas.approval_request import ApprovalRequestCreate, ApprovalResourceTypeEnum
from app.schemas.kri import KRIRecordValue
from app.schemas.risk import RiskCreate
from app.schemas.vendor_sub_outsourcing import VendorSubOutsourcingUpdate
from app.services._approval_execution.authorization import assert_can_approve, assert_can_reject
from app.services._approval_execution.kri_generic_edit import _apply_kri_generic_edit
from app.services._approval_execution.results import SideEffectOutcome
from app.services._approval_queue.delete_intake import build_delete_intake_plan
from app.services._authorization_capabilities.approvals import approval_capabilities
from app.services._dashboard_metrics.risks import load_risk_distribution, load_risks_by_cell
from app.services._entity_mutation_lifecycle.approval_plans import (
    create_control_edit_approval_if_required,
    create_risk_edit_approval_if_required,
    first_high_risk_linked_risk,
)
from app.services._entity_mutation_lifecycle.archive_plans import archive_kri_detail, archive_risk_no_commit
from app.services._entity_mutation_lifecycle.lifecycle import create_risk_detail
from app.services._entity_mutation_lifecycle.policy import prepare_kri_update
from app.services._governed_mutations.vendor_resolution import _assert_sub_outsourcing_edit_chain
from app.services._issue_workflow.exceptions import revoke_exception
from app.services._issue_workflow.remediation import update_progress
from app.services._kri_history import clock as kri_clock
from app.services._kri_history import queries as kri_queries
from app.services._kri_history.approval_execution import (
    apply_approved_kri_value_submission,
    record_approved_kri_current_value_edit,
)
from app.services._kri_history.corrections import apply_history_correction
from app.services._kri_history.direct_application import apply_kri_value_directly
from app.services._monitoring_status import get_kri_monitoring_config
from app.services._orphaned_items.flagging import flag_orphaned_items, scan_uncategorised_items
from app.services._orphaned_items.reads import get_orphan_detail, get_pending_orphans_with_details
from app.services._orphaned_items.resolution import resolve_orphan
from app.services._orphaned_items.stats import get_orphan_stats
from app.services._orphaned_items.workflow import OrphanResolutionConflict
from app.services._risk_questionnaires.validation import validate_submit_answers
from app.services._risk_questionnaires.workflow import send_questionnaire_for_risk
from app.services._vendor_governance.sub_outsourcing_lifecycle import update_vendor_sub_outsourcing_detail
from app.services._vendor_links.kri_bridge import assign_vendors_to_kri, validate_assignable_vendors
from app.services._vendor_links.workflow import unlink_vendor_target
from app.services.approval_execution_service import approve_request_workflow
from app.services.kri_deadline_support import load_kri_deadline_config
from app.services.notification_creation_helpers import find_existing_notification
from app.services.outbox import dispatch_pending_outbox_events
from app.services.questionnaire_deadline_service import QuestionnaireDeadlineService
from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk


def _sessionmaker(async_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)


def _make_vendor(
    name: str,
    *,
    department_id: int,
    owner_id: int,
    is_archived: bool = False,
) -> Vendor:
    return Vendor(
        name=name,
        process="IT",
        subprocess=None,
        department_id=department_id,
        outsourcing_owner_user_id=owner_id,
        vendor_type="ict",
        risk_score_1_5=3,
        supports_important_core_insurance_function=False,
        dora_relevant=False,
        is_significant_vendor=False,
        has_alternative_providers=True,
        status="active",
        is_archived=is_archived,
    )


def _make_process(code: str, *, department_id: int, owner_id: int, is_archived: bool = False) -> Process:
    return Process(
        f_code=code,
        l0_area="Operations",
        l1_process=f"Process {code}",
        owning_department_id=department_id,
        process_owner_user_id=owner_id,
        is_archived=is_archived,
    )


def _make_asset(code: str, *, department_id: int, owner_id: int, is_archived: bool = False) -> Asset:
    return Asset(
        name=f"Asset {code}",
        asset_type="application",
        owning_department_id=department_id,
        business_owner_user_id=owner_id,
        ict_owner_user_id=owner_id,
        is_archived=is_archived,
    )


# ---------------------------------------------------------------------------
# 1. C-A3-01: Privileged scenario escalation & legacy self-rejection guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_01_risk_manager_matching_risk_owner_escalates_instead_of_finalizing(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_risk_manager: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_risk_manager.id,
        risk_id_code="R-CA301-01",
        name="Original Risk Name",
    )
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk.id,
        resource_name=risk.name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Test priority risk edit",
        primary_approver_id=test_user_risk_manager.id,
        requires_privileged_approval=True,
        status=ApprovalStatus.PENDING,
        scenario_key="risk_edit_priority",
        scenario_approver_roles=["risk_owner", "cro"],
        pending_changes={"name": {"old": "Original Risk Name", "new": "Updated Risk Name"}},
    )
    db_session.add(approval)
    await db_session.commit()
    await db_session.refresh(approval)

    # Capabilities must reflect escalation (not side-effect application) for risk_manager
    rm_caps = approval_capabilities(approval=approval, current_user=test_user_risk_manager)
    assert rm_caps.can_approve is True
    assert rm_caps.would_apply_side_effects_on_approve is False

    eff_priv, is_primary, is_scenario = await assert_can_approve(db_session, approval, test_user_risk_manager)
    assert eff_priv is False
    assert is_primary is True
    assert is_scenario is True

    # Stage 1 approval by risk_manager must escalate to PENDING_PRIVILEGED for CRO
    escalated = await approve_request_workflow(
        db_session, approval.id, test_user_risk_manager, "Primary owner approved"
    )
    assert escalated.status == ApprovalStatus.PENDING_PRIVILEGED
    await db_session.refresh(risk)
    assert risk.name == "Original Risk Name"

    # CRO capabilities show finalization and CRO approval applies side effects
    cro_caps = approval_capabilities(approval=escalated, current_user=test_user_cro)
    assert cro_caps.can_approve is True
    assert cro_caps.would_apply_side_effects_on_approve is True

    finalized = await approve_request_workflow(db_session, approval.id, test_user_cro, "CRO approved")
    assert finalized.status == ApprovalStatus.APPROVED
    await db_session.refresh(risk)
    assert risk.name == "Updated Risk Name"


@pytest.mark.asyncio
async def test_c_a3_01_requester_cannot_self_reject_legacy_approval(
    db_session: AsyncSession,
    test_user_risk_manager: User,
) -> None:
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=1,
        resource_name="Legacy Risk",
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_risk_manager.id,
        reason="Legacy edit reason",
        status=ApprovalStatus.PENDING,
        scenario_approver_roles=None,
    )

    caps = approval_capabilities(approval=approval, current_user=test_user_risk_manager)
    assert caps.can_reject is False

    with pytest.raises(AuthorizationError, match="cancel"):
        await assert_can_reject(db_session, approval, test_user_risk_manager)


# ---------------------------------------------------------------------------
# 2. C-A3-02: Priority risk retains sensitive-field approval when scenario off
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_02_priority_risk_retains_sensitive_field_approval_when_priority_scenario_disabled(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    db_session.add(
        ApprovalScenario(
            key="risk_edit_priority",
            display_name="Priority Risk Edit",
            description="Priority risk edit scenario",
            requires_approval=False,
            approver_roles=[],
        )
    )
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA302-01",
        name="Priority Risk",
        overrides={"is_priority": True, "category": "Operations"},
    )
    await db_session.commit()

    # Non-sensitive edit bypasses approval when priority scenario is disabled
    non_sensitive = await create_risk_edit_approval_if_required(
        db_session,
        risk=risk,
        update_data={"description": "Minor text tweak"},
        current_user=test_user_employee,
    )
    assert non_sensitive is None

    # Sensitive field edit MUST still queue approval
    sensitive = await create_risk_edit_approval_if_required(
        db_session,
        risk=risk,
        update_data={"category": "Compliance"},
        current_user=test_user_employee,
    )
    assert sensitive is not None
    assert sensitive.kind == "approval_queued"


# ---------------------------------------------------------------------------
# 3. C-A3-03: Null reporting_owner_id eager load & days_until_due parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_03_kri_due_queries_load_risk_owner_and_align_days_until_due(
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA303-01",
    )
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Null Reporting Owner KRI",
        description="Fallback to risk owner",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
        reporting_owner_id=None,
        last_period_end=None,
        created_at=datetime(2025, 1, 1, tzinfo=UTC),
    )
    db_session.add(kri)
    await db_session.commit()
    kri_id = kri.id
    cro_name = test_user_cro.name
    db_session.expunge_all()

    monkeypatch.setattr(kri_clock, "today", lambda: date(2025, 2, 20))
    overdue = await kri_queries.get_overdue_kris(db_session)
    overdue_row = next(row for row in overdue if row["kri_id"] == kri_id)
    assert overdue_row["reporting_owner_name"] == cro_name
    assert overdue_row["days_overdue"] == 5

    db_session.expunge_all()
    monkeypatch.setattr(kri_clock, "today", lambda: date(2025, 1, 28))
    due_soon = await kri_queries.get_due_soon_kris(db_session)
    due_soon_row = next(row for row in due_soon if row["kri_id"] == kri_id)
    assert due_soon_row["reporting_owner_name"] == cro_name
    assert due_soon_row["due_date"] == "2025-02-15"
    assert due_soon_row["days_until_due"] == 18


# ---------------------------------------------------------------------------
# 4. C-A3-04: Valid ControlEffectiveness on orphaned control resolution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_04_resolve_orphaned_control_sets_valid_medium_effectiveness(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA304-01",
    )
    control = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        name="Orphan Control C-A3-04",
    )
    orphan = OrphanedItem(
        item_type="control",
        item_id=control.id,
        previous_owner_id=test_user_employee.id,
        status="pending",
    )
    db_session.add(orphan)
    await db_session.commit()
    await db_session.refresh(orphan)

    await resolve_orphan(
        db_session,
        orphan_id=orphan.id,
        resolved_by_id=test_user_cro.id,
        new_owner_id=test_user_cro.id,
        department_id=test_department.id,
        target_risk_id=risk.id,
    )

    link = (
        await db_session.execute(
            select(ControlRiskLink).where(
                ControlRiskLink.control_id == control.id,
                ControlRiskLink.risk_id == risk.id,
            )
        )
    ).scalar_one()
    assert link.effectiveness == ControlEffectiveness.medium.value


# ---------------------------------------------------------------------------
# 5. C-A3-07: Archived entities cannot be edited or re-archived via approvals
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_07_archived_entities_auto_reject_edit_and_delete_approvals(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_risk_manager: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA307-01",
        name="Archived Risk Guard",
    )
    control = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        name="Archived Control Guard",
    )
    kri = await create_test_kri(db_session, risk_id=risk.id, metric_name="Archived KRI Guard")

    orig_archived_at = utc_now() - timedelta(days=2)
    for entity in (risk, control, kri):
        entity.mark_archived(test_user_risk_manager, when=orig_archived_at)
    await db_session.commit()

    # Direct archive_risk_no_commit must not overwrite archived_by_id or archived_at
    await archive_risk_no_commit(db_session, risk=risk, current_user=test_user_cro)
    assert risk.archived_by_id == test_user_risk_manager.id
    assert coerce_utc(risk.archived_at) == coerce_utc(orig_archived_at)

    # Delete approval intake must reject already-archived Risk, Control, and KRI with ConflictError (409)
    for res_type, res_id in (
        (ApprovalResourceTypeEnum.risk, risk.id),
        (ApprovalResourceTypeEnum.control, control.id),
        (ApprovalResourceTypeEnum.kri, kri.id),
    ):
        with pytest.raises(ConflictError, match="already archived") as intake_exc:
            await build_delete_intake_plan(
                db=db_session,
                request_data=ApprovalRequestCreate(
                    resource_type=res_type,
                    resource_id=res_id,
                    reason="Archive again",
                ),
                current_user=test_user_cro,
            )
        assert intake_exc.value.status_code == 409

    # Pending EDIT and DELETE approvals for already-archived Risk/Control/KRI must auto-reject
    approvals = [
        ApprovalRequest(
            resource_type=ApprovalResourceType.RISK,
            resource_id=risk.id,
            resource_name=risk.name,
            action_type=ApprovalActionType.EDIT,
            requested_by_id=test_user_employee.id,
            reason="Archived edit risk",
            status=ApprovalStatus.PENDING,
            pending_changes={"name": {"old": "Archived Risk Guard", "new": "Mutated"}},
        ),
        ApprovalRequest(
            resource_type=ApprovalResourceType.CONTROL,
            resource_id=control.id,
            resource_name=control.name,
            action_type=ApprovalActionType.EDIT,
            requested_by_id=test_user_employee.id,
            reason="Archived edit control",
            status=ApprovalStatus.PENDING,
            pending_changes={"name": {"old": "Archived Control Guard", "new": "Mutated"}},
        ),
        ApprovalRequest(
            resource_type=ApprovalResourceType.KRI,
            resource_id=kri.id,
            resource_name=kri.metric_name,
            action_type=ApprovalActionType.EDIT,
            requested_by_id=test_user_employee.id,
            reason="Archived edit KRI",
            status=ApprovalStatus.PENDING,
            pending_changes={"description": {"old": kri.description, "new": "Mutated"}},
        ),
        ApprovalRequest(
            resource_type=ApprovalResourceType.RISK,
            resource_id=risk.id,
            resource_name=risk.name,
            action_type=ApprovalActionType.DELETE,
            requested_by_id=test_user_employee.id,
            reason="Archived delete risk",
            status=ApprovalStatus.PENDING,
        ),
        ApprovalRequest(
            resource_type=ApprovalResourceType.CONTROL,
            resource_id=control.id,
            resource_name=control.name,
            action_type=ApprovalActionType.DELETE,
            requested_by_id=test_user_employee.id,
            reason="Archived delete control",
            status=ApprovalStatus.PENDING,
        ),
        ApprovalRequest(
            resource_type=ApprovalResourceType.KRI,
            resource_id=kri.id,
            resource_name=kri.metric_name,
            action_type=ApprovalActionType.DELETE,
            requested_by_id=test_user_employee.id,
            reason="Archived delete KRI",
            status=ApprovalStatus.PENDING,
        ),
    ]
    db_session.add_all(approvals)
    await db_session.commit()
    for req in approvals:
        await db_session.refresh(req)

    for req in approvals:
        resolved = await approve_request_workflow(db_session, req.id, test_user_cro, "Attempt apply")
        assert resolved.status == ApprovalStatus.REJECTED
        assert "archived" in (resolved.resolution_notes or "").lower()

    for entity in (risk, control, kri):
        await db_session.refresh(entity)
        assert entity.archived_by_id == test_user_risk_manager.id
        assert coerce_utc(entity.archived_at) == coerce_utc(orig_archived_at)
    assert risk.name == "Archived Risk Guard"
    assert control.name == "Archived Control Guard"


# ---------------------------------------------------------------------------
# 6. C-A3-08: Issue remediation reopening & completed_at invariant
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_08_issue_remediation_reopening_clears_completed_at_and_avoids_trap(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    issue = Issue(
        title="Remediation Reopen Issue",
        severity="high",
        status=IssueStatus.in_progress,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
        opened_at=utc_now(),
    )
    db_session.add(issue)
    await db_session.flush()
    plan = IssueRemediationPlan(
        issue_id=issue.id,
        status=IssueRemediationStatus.active,
        progress_percent=50,
    )
    issue.remediation_plan = plan
    db_session.add(plan)
    await db_session.commit()

    # Reach 100% -> completed + ready_for_validation + completed_at set
    await update_progress(db_session, issue=issue, actor=test_user_cro, progress_percent=100)
    assert issue.status == IssueStatus.ready_for_validation.value
    assert plan.status == IssueRemediationStatus.completed.value
    assert plan.completed_at is not None

    # Status="active" alone while progress is still 100% must be rejected
    with pytest.raises(ConflictError, match="100%"):
        await update_progress(db_session, issue=issue, actor=test_user_cro, remediation_status="active")

    # Lowering progress below 100% reopens remediation to active and clears completed_at
    await update_progress(db_session, issue=issue, actor=test_user_cro, progress_percent=70)
    assert issue.status == IssueStatus.in_progress.value
    assert plan.status == IssueRemediationStatus.active.value
    assert plan.progress_percent == 70
    assert plan.completed_at is None

    # Not trapped in completed: can now transition to blocked
    await update_progress(db_session, issue=issue, actor=test_user_cro, remediation_status="blocked")
    assert plan.status == IssueRemediationStatus.blocked.value
    assert plan.completed_at is None


# ---------------------------------------------------------------------------
# 7. C-A3-09: KRI edit inverted limits, requester vendor auth, archived vendor
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_09_kri_edit_limits_requester_vendor_auth_and_archived_vendor_rejection(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA309-01",
    )
    kri = await create_test_kri(db_session, risk_id=risk.id, metric_name="Limit Check KRI")
    # Live KRI starts at lower=0, upper=100; simulate concurrent upper change to 40
    kri.upper_limit = 40.0
    await db_session.commit()

    inverted_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Update lower limit",
        status=ApprovalStatus.PENDING,
        pending_changes={"lower_limit": {"old": 0.0, "new": 50.0}},
    )
    db_session.add(inverted_approval)
    await db_session.commit()

    resolved = await approve_request_workflow(db_session, inverted_approval.id, test_user_cro, "Approve lower")
    assert resolved.status == ApprovalStatus.REJECTED
    assert "lower_limit > upper_limit" in (resolved.resolution_notes or "")
    await db_session.refresh(kri)
    assert kri.lower_limit == 0.0

    # Zero-tolerance [0.0, 0.0] KRI: both non-limit edits and [0.0, 0.0] limit edits succeed cleanly
    zero_kri = await create_test_kri(
        db_session,
        risk_id=risk.id,
        metric_name="Zero Tolerance KRI",
        overrides={"current_value": 0.0, "lower_limit": 0.0, "upper_limit": 0.0},
    )
    zero_desc_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=zero_kri.id,
        resource_name=zero_kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Update description on zero-tolerance KRI",
        status=ApprovalStatus.PENDING,
        pending_changes={"description": {"old": zero_kri.description, "new": "Zero tolerance updated"}},
    )
    db_session.add(zero_desc_approval)
    await db_session.commit()
    zero_desc_resolved = await approve_request_workflow(
        db_session, zero_desc_approval.id, test_user_cro, "Approve description"
    )
    assert zero_desc_resolved.status == ApprovalStatus.APPROVED
    await db_session.refresh(zero_kri)
    assert zero_kri.description == "Zero tolerance updated"

    zero_limit_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Tighten to zero tolerance",
        status=ApprovalStatus.PENDING,
        pending_changes={"upper_limit": {"old": 40.0, "new": 0.0}},
    )
    db_session.add(zero_limit_approval)
    await db_session.commit()
    zero_limit_resolved = await approve_request_workflow(
        db_session, zero_limit_approval.id, test_user_cro, "Approve zero limit"
    )
    assert zero_limit_resolved.status == ApprovalStatus.APPROVED
    await db_session.refresh(kri)
    assert kri.lower_limit == 0.0
    assert kri.upper_limit == 0.0

    # Archived vendor rejected when NEWLY added, while retaining or unlinking pre-existing archived vendor works
    archived_vendor = _make_vendor(
        "Archived Vendor CA309",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=True,
    )
    live_vendor = _make_vendor(
        "Live Vendor CA309",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        is_archived=False,
    )
    other_dept = Department(name="Other Dept CA309", code="OTHER_CA309", is_active=True)
    db_session.add_all([archived_vendor, live_vendor, other_dept])
    await db_session.flush()
    other_vendor = _make_vendor(
        "Other Dept Vendor CA309",
        department_id=other_dept.id,
        owner_id=test_user_cro.id,
        is_archived=False,
    )
    db_session.add(other_vendor)
    await db_session.commit()

    with pytest.raises(ConflictError, match="archived vendor"):
        await validate_assignable_vendors(
            db_session,
            current_user=test_user_cro,
            vendor_ids=[archived_vendor.id],
        )

    # Pre-existing link to an archived vendor: retaining it while adding a live vendor succeeds
    db_session.add(VendorKRILink(vendor_id=archived_vendor.id, kri_id=kri.id))
    await db_session.commit()

    _prepared_kri, prepared_vendor_ids, current_ids = await prepare_kri_update(
        db_session,
        kri_id=kri.id,
        update_data={
            "linked_vendor_ids": [archived_vendor.id, live_vendor.id],
            "lower_limit": 0.0,
            "upper_limit": 10.0,
        },
        current_user=test_user_cro,
    )
    assert current_ids == [archived_vendor.id]
    assert prepared_vendor_ids == [archived_vendor.id, live_vendor.id]

    retained_and_added = await assign_vendors_to_kri(
        db_session,
        kri=kri,
        current_user=test_user_cro,
        linked_vendor_ids=[archived_vendor.id, live_vendor.id],
    )
    await db_session.commit()
    assert retained_and_added == [archived_vendor.id, live_vendor.id]

    # Vendor-side unlink on archived vendor still rejects with ConflictError
    with pytest.raises(ConflictError):
        await unlink_vendor_target(
            db_session,
            vendor_id=archived_vendor.id,
            current_user=test_user_cro,
            kind="kri",
            entity_id=kri.id,
        )

    # KRI-side unlinking of the pre-existing archived vendor succeeds cleanly
    await prepare_kri_update(
        db_session,
        kri_id=kri.id,
        update_data={"linked_vendor_ids": [live_vendor.id], "lower_limit": 0.0, "upper_limit": 10.0},
        current_user=test_user_cro,
    )
    remaining_ids = await assign_vendors_to_kri(
        db_session,
        kri=kri,
        current_user=test_user_cro,
        linked_vendor_ids=[live_vendor.id],
    )
    await db_session.commit()
    assert remaining_ids == [live_vendor.id]
    db_links = (
        await db_session.execute(select(VendorKRILink.vendor_id).where(VendorKRILink.kri_id == kri.id))
    ).scalars().all()
    assert list(db_links) == [live_vendor.id]

    # KRI vendor assignment during approval execution must authorize as requester and auto-reject on failure
    original_desc = kri.description
    unauth_vendor_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Link unauthorized vendor",
        status=ApprovalStatus.PENDING,
        pending_changes={
            "description": {"old": original_desc, "new": "Must not leak on auto-reject"},
            "linked_vendor_ids": {"old": [live_vendor.id], "new": [live_vendor.id, other_vendor.id]},
        },
    )
    db_session.add(unauth_vendor_approval)
    await db_session.commit()

    unauth_resolved = await approve_request_workflow(
        db_session, unauth_vendor_approval.id, test_user_cro, "Approve vendor link"
    )
    assert unauth_resolved.status == ApprovalStatus.REJECTED
    assert "Auto-rejected:" in (unauth_resolved.resolution_notes or "")
    await db_session.refresh(kri)
    assert kri.description == original_desc

    # Deactivated requester, inactive-role requester, and archived vendor addition must all auto-reject cleanly
    inactive_role = Role(
        name="inactive_role_ca309",
        display_name="Inactive Role CA309",
        description="Inactive role",
        is_active=False,
    )
    db_session.add(inactive_role)
    await db_session.flush()
    inactive_requester = User(
        name="Inactive Requester CA309",
        email="inactive.req.ca309@example.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=False,
    )
    inactive_role_requester = User(
        name="Inactive Role Requester CA309",
        email="inactive.role.req.ca309@example.com",
        department_id=test_department.id,
        role_id=inactive_role.id,
        is_active=True,
    )
    other_cro = User(
        name="Second CRO CA309",
        email="second.cro.ca309@example.com",
        department_id=test_department.id,
        role_id=test_user_cro.role_id,
        is_active=True,
    )
    db_session.add_all([inactive_requester, inactive_role_requester, other_cro])
    await db_session.commit()

    for requester_id, reason, new_vendors in (
        (other_cro.id, "Link archived vendor", [live_vendor.id, archived_vendor.id]),
        (inactive_requester.id, "Inactive requester vendor change", []),
        (inactive_role_requester.id, "Inactive role requester vendor change", []),
    ):
        req = ApprovalRequest(
            resource_type=ApprovalResourceType.KRI,
            resource_id=kri.id,
            resource_name=kri.metric_name,
            action_type=ApprovalActionType.EDIT,
            requested_by_id=requester_id,
            reason=reason,
            status=ApprovalStatus.PENDING,
            pending_changes={"linked_vendor_ids": {"old": [live_vendor.id], "new": new_vendors}},
        )
        db_session.add(req)
        await db_session.commit()

        outcome = await approve_request_workflow(db_session, req.id, test_user_cro, "Approve")
        assert outcome.status == ApprovalStatus.REJECTED
        assert "Auto-rejected:" in (outcome.resolution_notes or "")

    # Missing requester (requested_by_id=None / non-existent user) must auto-reject and NEVER fall back to CRO
    from sqlalchemy.orm import selectinload

    reloaded_kri = (
        await db_session.execute(
            select(KeyRiskIndicator)
            .options(selectinload(KeyRiskIndicator.vendor_links))
            .where(KeyRiskIndicator.id == kri.id)
        )
    ).scalar_one()
    missing_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=kri.id,
        resource_name=kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=None,
        reason="Missing requester",
        status=ApprovalStatus.PENDING,
        pending_changes={"linked_vendor_ids": {"old": [live_vendor.id], "new": []}},
    )
    missing_result = await _apply_kri_generic_edit(
        db_session,
        missing_approval,
        reloaded_kri,
        missing_approval.pending_changes or {},
        test_user_cro,
        approval_id=9999,
    )
    assert missing_result.outcome == SideEffectOutcome.AUTO_REJECTED

    still_links = (
        await db_session.execute(select(VendorKRILink.vendor_id).where(VendorKRILink.kri_id == kri.id))
    ).scalars().all()
    assert list(still_links) == [live_vendor.id]


# ---------------------------------------------------------------------------
# 8. C-A3-10: Approved KRI value submission / edit / correction breach outbox
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_10_approved_kri_paths_and_correction_enqueue_breach_outbox(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA310-01",
    )
    kri = KeyRiskIndicator(
        risk_id=risk.id,
        metric_name="Breach Outbox KRI",
        description="Tests breach outbox on all paths",
        current_value=50.0,
        lower_limit=10.0,
        upper_limit=100.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
        reporting_owner_id=test_user_employee.id,
    )
    db_session.add(kri)
    await db_session.commit()
    await db_session.refresh(kri)

    # 1) apply_approved_kri_value_submission breaching upper limit
    await apply_approved_kri_value_submission(
        db=db_session,
        kri=kri,
        value=150.0,
        old_value=50.0,
        recorded_by=test_user_employee,
        recorded_at=datetime(2026, 2, 5, tzinfo=UTC),
        period_end=date(2026, 1, 31),
        approval_id=101,
    )
    await db_session.flush()
    events_1 = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_type == "kri",
                OutboxEvent.aggregate_id == kri.id,
                OutboxEvent.event_type == "kri.breach_detected",
            )
        )
    ).scalars().all()
    assert len(events_1) == 2  # reporting_owner + distinct risk_owner

    # 2) record_approved_kri_current_value_edit breaching lower limit
    await record_approved_kri_current_value_edit(
        db=db_session,
        kri=kri,
        value=2.0,
        old_value=150.0,
        recorded_by=test_user_cro,
        approval_id=102,
    )
    await db_session.flush()
    events_2 = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_type == "kri",
                OutboxEvent.aggregate_id == kri.id,
                OutboxEvent.event_type == "kri.breach_detected",
            )
        )
    ).scalars().all()
    assert len(events_2) == 4

    # 3) apply_history_correction turning a within-limit period into a breach
    hist_entry = KRIValueHistory(
        kri_id=kri.id,
        value=50.0,
        lower_limit=10.0,
        upper_limit=100.0,
        breach_status="within",
        period_start=date(2025, 11, 1),
        period_end=date(2025, 11, 30),
        recorded_by_id=test_user_employee.id,
        recorded_at=datetime(2025, 12, 2, tzinfo=UTC),
    )
    db_session.add(hist_entry)
    await db_session.commit()

    await apply_history_correction(
        db=db_session,
        entry_id=hist_entry.id,
        new_value=180.0,
        corrected_by_id=test_user_cro.id,
        description="Corrected to breach",
    )
    await db_session.commit()
    events_3 = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_type == "kri",
                OutboxEvent.aggregate_id == kri.id,
                OutboxEvent.event_type == "kri.breach_detected",
            )
        )
    ).scalars().all()
    assert len(events_3) == 6

    # 4) Correcting an already-breaching history entry (150.0 -> 180.0 on 2026-01-31)
    #    followed by retracting (180.0 -> 50.0) and re-breaching (50.0 -> 180.0)
    #    must NEVER collide on app_outbox_events.idempotency_key!
    jan_entry = (
        await db_session.execute(
            select(KRIValueHistory).where(
                KRIValueHistory.kri_id == kri.id,
                KRIValueHistory.period_end == date(2026, 1, 31),
            )
        )
    ).scalar_one()

    await apply_history_correction(
        db=db_session,
        entry_id=jan_entry.id,
        new_value=180.0,
        corrected_by_id=test_user_cro.id,
        description="Raise breach 150 -> 180",
    )
    await db_session.commit()

    await apply_history_correction(
        db=db_session,
        entry_id=jan_entry.id,
        new_value=50.0,
        corrected_by_id=test_user_cro.id,
        description="Retract breach 180 -> 50",
    )
    await db_session.commit()

    await apply_history_correction(
        db=db_session,
        entry_id=jan_entry.id,
        new_value=180.0,
        corrected_by_id=test_user_cro.id,
        description="Re-breach 50 -> 180",
    )
    await db_session.commit()

    events_4 = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_type == "kri",
                OutboxEvent.aggregate_id == kri.id,
                OutboxEvent.event_type == "kri.breach_detected",
            )
        )
    ).scalars().all()
    assert len(events_4) == 10  # +2 for 150->180, +0 for 180->50, +2 for 50->180
    assert len({e.idempotency_key for e in events_4}) == 10

    # 5) Direct value breach on a new period followed by correcting that same entry to a higher breach
    await apply_kri_value_directly(
        db_session,
        kri=kri,
        data=KRIRecordValue(
            value=140.0,
            period_end=date(2025, 12, 31),
            recorded_at=datetime(2026, 1, 5, tzinfo=UTC),
        ),
        current_user=test_user_cro,
        is_privileged_submission=True,
    )
    dec_entry = (
        await db_session.execute(
            select(KRIValueHistory).where(
                KRIValueHistory.kri_id == kri.id,
                KRIValueHistory.period_end == date(2025, 12, 31),
            )
        )
    ).scalar_one()
    await apply_history_correction(
        db=db_session,
        entry_id=dec_entry.id,
        new_value=165.0,
        corrected_by_id=test_user_cro.id,
        description="Direct breach then corrected higher",
    )
    await db_session.commit()
    events_5 = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_type == "kri",
                OutboxEvent.aggregate_id == kri.id,
                OutboxEvent.event_type == "kri.breach_detected",
            )
        )
    ).scalars().all()
    assert len(events_5) == 14
    assert len({e.idempotency_key for e in events_5}) == 14


# ---------------------------------------------------------------------------
# 9. C-A3-13: KRI delete privileged flag, live risk & active owner filters
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_13_kri_delete_privileged_and_live_active_routing(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_approval_requester: User,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    priority_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA313-PRI",
        overrides={"is_priority": True, "net_score": 20},
    )
    kri = await create_test_kri(db_session, risk_id=priority_risk.id, metric_name="Priority KRI Delete")

    # Both delete_intake and archive_kri_detail must require privileged approval
    plan = await build_delete_intake_plan(
        db=db_session,
        request_data=ApprovalRequestCreate(
            resource_type=ApprovalResourceTypeEnum.kri,
            resource_id=kri.id,
            reason="Delete KRI on priority risk",
        ),
        current_user=test_user_approval_requester,
    )
    assert plan.requires_privileged_approval is True

    outcome = await archive_kri_detail(
        db=db_session,
        kri_id=kri.id,
        reason="Archive priority KRI",
        current_user=test_user_approval_requester,
    )
    assert outcome.kind == "approval_queued"
    approval = (
        await db_session.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.resource_type == ApprovalResourceType.KRI,
                ApprovalRequest.resource_id == kri.id,
            )
        )
    ).scalar_one()
    assert approval.requires_privileged_approval is True

    # Control linked only to archived priority risk + live low risk must not require privileged approval
    archived_priority_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA313-ARCH",
        overrides={"is_priority": True, "net_score": 25, "is_archived": True},
    )
    low_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_employee.id,
        risk_id_code="R-CA313-LOW",
        overrides={"is_priority": False, "gross_score": 4, "net_score": 4},
    )
    control = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_approval_requester.id,
        name="Control Live Risk Filter",
    )
    db_session.add_all(
        [
            ControlRiskLink(control_id=control.id, risk_id=archived_priority_risk.id),
            ControlRiskLink(control_id=control.id, risk_id=low_risk.id),
        ]
    )
    await db_session.commit()

    assert await check_control_requires_privileged_approval(db_session, control.id) is False
    assert (await control_privileged_approval_requirements(db_session, {control.id}))[control.id] is False
    has_high, _ = await first_high_risk_linked_risk(db_session, control.id)
    assert has_high is False

    # Inactive owner must be skipped in get_primary_approver_for_risk and get_primary_approver_for_control
    inactive_owner = User(
        name="Inactive Owner CA313",
        email="inactive.ca313@example.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=False,
    )
    active_manager = User(
        name="Active Manager CA313",
        email="active.mgr.ca313@example.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=True,
    )
    db_session.add_all([inactive_owner, active_manager])
    await db_session.flush()
    test_department.manager_id = active_manager.id
    low_risk.owner_id = inactive_owner.id
    await db_session.commit()

    assert await get_primary_approver_for_risk(db_session, low_risk.id) == active_manager.id
    assert await get_primary_approver_for_control(db_session, control.id) == active_manager.id

    # create_control_edit_approval_if_required passes requester_id so self-owner falls back to next risk/manager
    low_risk.owner_id = test_user_approval_requester.id
    await db_session.commit()
    edit_outcome = await create_control_edit_approval_if_required(
        db_session,
        control=control,
        current_user=test_user_approval_requester,
        update_data={"name": "Renamed Control"},
        is_owner=True,
    )
    assert edit_outcome is not None
    ctrl_approval = (
        await db_session.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.resource_type == ApprovalResourceType.CONTROL,
                ApprovalRequest.resource_id == control.id,
                ApprovalRequest.action_type == ApprovalActionType.EDIT,
            )
        )
    ).scalar_one()
    assert ctrl_approval.primary_approver_id == active_manager.id


# ---------------------------------------------------------------------------
# 10. C-A3-14: Auto-reject cleanup/audit, escalation notification, dedup limit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_14_auto_reject_audit_escalation_notify_and_find_existing_limit(
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    test_department: Department,
    test_user_employee: User,
    test_user_risk_manager: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_risk_manager.id,
        risk_id_code="R-CA314-01",
        name="Escalation Risk",
    )
    approval = ApprovalRequest(
        resource_type=ApprovalResourceType.RISK,
        resource_id=risk.id,
        resource_name=risk.name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=test_user_employee.id,
        reason="Escalation test",
        primary_approver_id=test_user_risk_manager.id,
        requires_privileged_approval=True,
        status=ApprovalStatus.PENDING,
        scenario_key="risk_edit_priority",
        scenario_approver_roles=["risk_owner", "cro"],
        pending_changes={"name": {"old": "Escalation Risk", "new": "Escalated Rename"}},
    )
    db_session.add(approval)
    await db_session.flush()
    # Seed stage-1 notification for CRO as would happen at PENDING creation
    db_session.add(
        Notification(
            user_id=test_user_cro.id,
            type=NotificationType.APPROVAL_PENDING,
            title="New edit request",
            message="Initial creation notification",
            resource_type="approval",
            resource_id=approval.id,
        )
    )
    await db_session.commit()
    approval_id = approval.id

    # Stage 1 escalates to PENDING_PRIVILEGED and dispatches escalation outbox event
    escalated = await approve_request_workflow(
        db_session, approval_id, test_user_risk_manager, "Primary approved"
    )
    assert escalated.status == ApprovalStatus.PENDING_PRIVILEGED
    processed = await dispatch_pending_outbox_events(_sessionmaker(async_engine))
    assert processed >= 1

    # CRO must now have a second (escalation) APPROVAL_PENDING notification
    cro_notifs = (
        await db_session.execute(
            select(Notification).where(
                Notification.user_id == test_user_cro.id,
                Notification.type == NotificationType.APPROVAL_PENDING,
                Notification.resource_type == "approval",
                Notification.resource_id == approval_id,
            )
        )
    ).scalars().all()
    assert len(cro_notifs) == 2

    # find_existing_notification must not raise MultipleResultsFound with 2 rows
    existing = await find_existing_notification(
        db_session,
        user_id=test_user_cro.id,
        notification_type=NotificationType.APPROVAL_PENDING,
        resource_type="approval",
        resource_id=approval_id,
    )
    assert existing is not None

    # Archive risk before stage-2 approval -> auto-reject must clear privileged fields & emit REJECT log
    risk.mark_archived(test_user_risk_manager)
    await db_session.commit()

    auto_rejected = await approve_request_workflow(db_session, approval_id, test_user_cro, "Tier 2 attempt")
    assert auto_rejected.status == ApprovalStatus.REJECTED
    assert auto_rejected.privileged_approver_id is None
    assert auto_rejected.privileged_approved_at is None

    reject_log = (
        await db_session.execute(
            select(ActivityLog).where(
                ActivityLog.entity_type == ActivityEntityType.APPROVAL.value,
                ActivityLog.entity_id == approval_id,
                ActivityLog.action == ActivityAction.REJECT.value,
            )
        )
    ).scalar_one_or_none()
    assert reject_log is not None
    assert "Auto-rejected" in (reject_log.description or "")


# ---------------------------------------------------------------------------
# 11. C-A3-15: Snapshot metrics & department-scoped orphan stats
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_15_snapshot_metrics_and_orphan_stats_scoping(
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA315-01",
    )
    archived_kri = await create_test_kri(db_session, risk_id=risk.id, metric_name="Archived KRI")
    archived_kri.mark_archived(test_user_cro)
    archived_ctrl = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        name="Archived Control",
    )
    archived_ctrl.mark_archived(test_user_cro)
    db_session.add(ControlRiskLink(control_id=archived_ctrl.id, risk_id=risk.id))

    proc = _make_process("F-CA315", department_id=test_department.id, owner_id=test_user_cro.id)
    asset = _make_asset("A-CA315", department_id=test_department.id, owner_id=test_user_cro.id)
    vendor = _make_vendor("Vendor CA315", department_id=test_department.id, owner_id=test_user_cro.id)
    threat = Threat(
        name="Global Threat CA315",
        threat_steward_user_id=test_user_cro.id,
    )
    db_session.add_all([proc, asset, vendor, threat])
    await db_session.flush()

    db_session.add_all(
        [
            ApprovalRequest(
                resource_type=ApprovalResourceType.PROCESS,
                resource_id=proc.id,
                resource_name=proc.l1_process,
                action_type=ApprovalActionType.EDIT,
                requested_by_id=test_user_employee.id,
                reason="Pending process edit",
                status=ApprovalStatus.PENDING,
            ),
            ApprovalRequest(
                resource_type=ApprovalResourceType.ASSET,
                resource_id=asset.id,
                resource_name=asset.name,
                action_type=ApprovalActionType.EDIT,
                requested_by_id=test_user_employee.id,
                reason="Pending asset edit",
                status=ApprovalStatus.PENDING,
            ),
            ApprovalRequest(
                resource_type=ApprovalResourceType.VENDOR,
                resource_id=vendor.id,
                resource_name=vendor.name,
                action_type=ApprovalActionType.EDIT,
                requested_by_id=test_user_employee.id,
                reason="Pending vendor edit",
                status=ApprovalStatus.PENDING,
            ),
            OrphanedItem(item_type="process", item_id=proc.id, previous_owner_id=test_user_cro.id, status="pending"),
            OrphanedItem(
                item_type="asset",
                item_id=asset.id,
                previous_owner_id=test_user_cro.id,
                responsibility_role="business_owner",
                status="pending",
            ),
            OrphanedItem(
                item_type="vendor",
                item_id=vendor.id,
                previous_owner_id=test_user_cro.id,
                responsibility_role="outsourcing_owner",
                status="pending",
            ),
            OrphanedItem(item_type="threat", item_id=threat.id, previous_owner_id=test_user_cro.id, status="pending"),
        ]
    )
    await db_session.commit()

    # Archived KRI & archived Control must not count toward coverage
    assert await count_risks_without_kri(db_session, [test_department.id]) == 1
    assert await calculate_control_coverage(db_session, [test_department.id]) == 0

    # Department-scoped counts include process, asset, and vendor
    assert await count_pending_approvals(db_session, [test_department.id]) == 3
    assert await count_orphaned_items(db_session, [test_department.id]) == 3

    # Department-scoped orphan stats must NOT expose global threat orphans
    scoped_stats = await get_orphan_stats(db_session, test_user_employee)
    assert scoped_stats["threat_count"] == 0
    assert scoped_stats["process_count"] == 1
    assert scoped_stats["asset_count"] == 1
    assert scoped_stats["vendor_count"] == 1
    assert scoped_stats["total_count"] == 3

    global_stats = await get_orphan_stats(db_session, test_user_cro)
    assert global_stats["threat_count"] == 1


# ---------------------------------------------------------------------------
# 12. C-A3-16 & C-A4-11: Department blockers, batch query, live orphan flagging
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_16_department_delete_blockers_and_batch_list_query_budget(
    client_factory,
    db_session: AsyncSession,
    async_engine: AsyncEngine,
    test_user_cro: User,
) -> None:
    dept_proc = Department(name="Dept Process Blocker", code="DEPT_PROC", is_active=True)
    dept_asset = Department(name="Dept Asset Blocker", code="DEPT_ASSET", is_active=True)
    dept_arch_proc = Department(name="Dept Archived Process Blocker", code="DEPT_APROC", is_active=True)
    dept_arch_asset = Department(name="Dept Archived Asset Blocker", code="DEPT_AASSET", is_active=True)
    dept_issue = Department(name="Dept Issue Blocker", code="DEPT_ISSUE", is_active=True)
    extra_depts = [Department(name=f"Dept Batch {i}", code=f"DEPT_B_{i}", is_active=True) for i in range(8)]
    db_session.add_all([dept_proc, dept_asset, dept_arch_proc, dept_arch_asset, dept_issue, *extra_depts])
    await db_session.flush()

    db_session.add(_make_process("F-DEPT-BLK", department_id=dept_proc.id, owner_id=test_user_cro.id))
    db_session.add(_make_asset("A-DEPT-BLK", department_id=dept_asset.id, owner_id=test_user_cro.id))
    db_session.add(
        _make_process("F-DEPT-ABLK", department_id=dept_arch_proc.id, owner_id=test_user_cro.id, is_archived=True)
    )
    db_session.add(
        _make_asset("A-DEPT-ABLK", department_id=dept_arch_asset.id, owner_id=test_user_cro.id, is_archived=True)
    )
    db_session.add(
        Issue(
            title="Dept Blocker Issue",
            severity="medium",
            status=IssueStatus.open,
            source_type="manual",
            department_id=dept_issue.id,
            owner_user_id=test_user_cro.id,
            created_by_id=test_user_cro.id,
            opened_at=utc_now(),
        )
    )
    await db_session.commit()

    async with client_factory(current_user=test_user_cro) as client:
        for dept, expected_word in (
            (dept_proc, "processes"),
            (dept_asset, "assets"),
            (dept_arch_proc, "processes"),
            (dept_arch_asset, "assets"),
            (dept_issue, "issues"),
        ):
            del_resp = await client.delete(f"/api/v1/riskhub/departments/{dept.id}")
            assert del_resp.status_code == 400
            assert expected_word in del_resp.json()["detail"]

        # C-A4-11: listing 12+ departments executes constant batched SQL queries (not 6N+1)
        select_count = 0

        def _count_selects(_conn, _cursor, statement: str, *_args) -> None:
            nonlocal select_count
            if statement.lstrip().upper().startswith("SELECT"):
                select_count += 1

        event.listen(async_engine.sync_engine, "before_cursor_execute", _count_selects)
        try:
            list_resp = await client.get("/api/v1/riskhub/departments")
        finally:
            event.remove(async_engine.sync_engine, "before_cursor_execute", _count_selects)

        assert list_resp.status_code == 200
        rows_by_id = {row["id"]: row for row in list_resp.json()}
        assert rows_by_id[dept_proc.id]["capabilities"]["can_delete"] is False
        assert rows_by_id[dept_asset.id]["capabilities"]["can_delete"] is False
        assert rows_by_id[dept_arch_proc.id]["capabilities"]["can_delete"] is False
        assert rows_by_id[dept_arch_asset.id]["capabilities"]["can_delete"] is False
        assert rows_by_id[dept_issue.id]["capabilities"]["can_delete"] is False
        # 1 auth/user lookup + 1 departments query + 9 grouped count queries = ~11-15 total, far below 6*12=72
        assert select_count <= 20


@pytest.mark.asyncio
async def test_c_a3_16_orphan_flagging_skips_archived_and_flags_active_kri_owner(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
) -> None:
    leaving_user = User(
        name="Leaving Owner CA316",
        email="leaving.ca316@example.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=True,
    )
    uncat_dept = Department(name="Uncategorised", code="UNCAT", is_active=True)
    db_session.add_all([leaving_user, uncat_dept])
    await db_session.flush()

    archived_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=leaving_user.id,
        risk_id_code="R-CA316-ARCH",
        overrides={"is_archived": True},
    )
    live_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA316-LIVE",
    )
    archived_ctrl = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=leaving_user.id,
        name="Archived Ctrl CA316",
    )
    archived_ctrl.mark_archived(test_user_cro)
    active_kri = KeyRiskIndicator(
        risk_id=live_risk.id,
        metric_name="Active KRI Leaving Reporter",
        description="Should be flagged on deactivation",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
        reporting_owner_id=leaving_user.id,
    )
    archived_kri = KeyRiskIndicator(
        risk_id=live_risk.id,
        metric_name="Archived KRI Leaving Reporter",
        description="Must not be flagged",
        current_value=50.0,
        lower_limit=0.0,
        upper_limit=100.0,
        unit="%",
        frequency=KRIFrequency.monthly.value,
        reporting_owner_id=leaving_user.id,
        is_archived=True,
    )
    archived_proc = _make_process(
        "F-CA316-A", department_id=test_department.id, owner_id=leaving_user.id, is_archived=True
    )
    archived_asset = _make_asset(
        "A-CA316-A", department_id=test_department.id, owner_id=leaving_user.id, is_archived=True
    )
    archived_vendor = _make_vendor(
        "V-CA316-A", department_id=test_department.id, owner_id=leaving_user.id, is_archived=True
    )
    archived_threat = Threat(
        name="Archived Threat CA316",
        threat_steward_user_id=leaving_user.id,
        is_archived=True,
    )
    uncat_archived_risk = await create_test_risk(
        db_session,
        department_id=uncat_dept.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA316-UNCAT-A",
        overrides={"is_archived": True},
    )
    db_session.add_all(
        [active_kri, archived_kri, archived_proc, archived_asset, archived_vendor, archived_threat]
    )
    await db_session.commit()

    flagged = await flag_orphaned_items(db_session, leaving_user.id)
    assert {(o.item_type, o.item_id) for o in flagged} == {("kri", active_kri.id)}
    assert ("risk", archived_risk.id) not in {(o.item_type, o.item_id) for o in flagged}
    leaving_user.is_active = False
    await db_session.commit()

    swept = await scan_uncategorised_items(db_session)
    assert swept == 0
    uncat_orphan = (
        await db_session.execute(
            select(OrphanedItem).where(OrphanedItem.item_type == "risk", OrphanedItem.item_id == uncat_archived_risk.id)
        )
    ).scalar_one_or_none()
    assert uncat_orphan is None

    # End-to-end KRI reporting-owner orphan capabilities & resolution
    kri_orphan = flagged[0]
    pending_list = await get_pending_orphans_with_details(
        db_session, item_type="kri", status="pending", current_user=test_user_cro
    )
    kri_row = next(row for row in pending_list if row["id"] == kri_orphan.id)
    assert kri_row["capabilities"]["requires_owner"] is True
    assert kri_row["capabilities"]["requires_risk"] is False
    detail = await get_orphan_detail(db_session, kri_orphan.id, current_user=test_user_cro)
    assert detail is not None
    assert detail["capabilities"]["requires_owner"] is True
    assert detail["capabilities"]["requires_risk"] is False

    # Missing new_owner_id is rejected
    with pytest.raises(ValueError, match="new_owner_id is required"):
        await resolve_orphan(
            db_session,
            orphan_id=kri_orphan.id,
            resolved_by_id=test_user_cro.id,
            new_owner_id=None,
        )

    # Resolve with an active non-Platform-Admin owner (no target_risk_id required)
    resolved_orphan = await resolve_orphan(
        db_session,
        orphan_id=kri_orphan.id,
        resolved_by_id=test_user_cro.id,
        new_owner_id=test_user_cro.id,
    )
    assert resolved_orphan.status == "resolved"
    assert resolved_orphan.new_owner_id == test_user_cro.id
    await db_session.refresh(active_kri)
    assert active_kri.reporting_owner_id == test_user_cro.id

    kri_audit = (
        await db_session.execute(
            select(ActivityLog).where(
                ActivityLog.entity_type == ActivityEntityType.KRI.value,
                ActivityLog.entity_id == active_kri.id,
                ActivityLog.action == ActivityAction.UPDATE.value,
            )
        )
    ).scalar_one_or_none()
    assert kri_audit is not None
    assert kri_audit.changes == {"reporting_owner_id": {"old": leaving_user.id, "new": test_user_cro.id}}

    # Stale KRI reporting-owner orphan (owner already reassigned to active user) raises OrphanResolutionConflict
    stale_orphan = OrphanedItem(
        item_type="kri",
        item_id=active_kri.id,
        previous_owner_id=leaving_user.id,
        status="pending",
    )
    db_session.add(stale_orphan)
    await db_session.commit()
    with pytest.raises(OrphanResolutionConflict):
        await resolve_orphan(
            db_session,
            orphan_id=stale_orphan.id,
            resolved_by_id=test_user_cro.id,
            new_owner_id=test_user_cro.id,
        )


# ---------------------------------------------------------------------------
# 13. C-A3-17: Questionnaires archived/inactive/blank + create_risk_detail FK
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_17_questionnaires_and_create_risk_integrity_error(
    db_session: AsyncSession,
    test_department: Department,
    test_role_employee: Role,
    test_user_cro: User,
    seed_risk_types,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archived_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA317-ARCH",
        overrides={"is_archived": True},
    )
    with pytest.raises(HTTPException) as arch_exc:
        await send_questionnaire_for_risk(db=db_session, risk_id=archived_risk.id, current_user=test_user_cro)
    assert arch_exc.value.status_code == 409

    inactive_owner = User(
        name="Inactive Q Owner",
        email="inactive.q.ca317@example.com",
        department_id=test_department.id,
        role_id=test_role_employee.id,
        is_active=False,
    )
    db_session.add(inactive_owner)
    await db_session.flush()
    inactive_owner_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=inactive_owner.id,
        risk_id_code="R-CA317-INACT",
    )
    with pytest.raises(HTTPException) as inact_exc:
        await send_questionnaire_for_risk(db=db_session, risk_id=inactive_owner_risk.id, current_user=test_user_cro)
    assert inact_exc.value.status_code == 400

    # QuestionnaireDeadlineService skips archived risk and inactive assignee
    now = datetime(2026, 5, 4, 9, 0, tzinfo=UTC)  # Monday
    db_session.add_all(
        [
            RiskQuestionnaire(
                risk_id=archived_risk.id,
                assigned_to_user_id=test_user_cro.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.sent,
                template_key="risk_owner_reassessment",
                template_version="v2",
                sent_at=now - timedelta(days=20),
                due_at=now - timedelta(days=5),
            ),
            RiskQuestionnaire(
                risk_id=inactive_owner_risk.id,
                assigned_to_user_id=inactive_owner.id,
                sent_by_user_id=test_user_cro.id,
                status=RiskQuestionnaireStatus.sent,
                template_key="risk_owner_reassessment",
                template_version="v2",
                sent_at=now - timedelta(days=20),
                due_at=now - timedelta(days=5),
            ),
        ]
    )
    await db_session.commit()
    deadline_res = await QuestionnaireDeadlineService.check_questionnaire_deadlines(db_session, now=now)
    assert deadline_res["total_checked"] == 0
    assert deadline_res["notifications_created"] == 0

    # validate_submit_answers rejects None, empty string, and whitespace-only strings
    missing, _invalid = validate_submit_answers(
        template_version="v2",
        answers={
            "risk_assessment.q1_description_changed": False,
            "risk_assessment.q4_controls_effective": None,
            "risk_assessment.q8_outlook_trend": "",
            "risk_assessment.q9_mitigation_actions": "   ",
            "risk_assessment.q11_likelihood_12m": 3,
            "risk_assessment.q12_worst_case_impact": 4,
        },
    )
    assert "risk_assessment.q1_description_changed" not in missing
    assert missing == {
        "risk_assessment.q4_controls_effective",
        "risk_assessment.q8_outlook_trend",
        "risk_assessment.q9_mitigation_actions",
    }

    # create_risk_detail must NOT treat FK IntegrityError as Risk ID collision or burn 5 retries
    dept_id = test_department.id
    cro_id = test_user_cro.id

    async def _reload_cro() -> User:
        from app.core.user_query_options import user_selectinload_options

        return (
            await db_session.execute(
                select(User).options(*user_selectinload_options(include_permissions=True)).where(User.id == cro_id)
            )
        ).scalar_one()

    fk_exc = IntegrityError(
        "INSERT INTO risks ...",
        {},
        Exception("FOREIGN KEY constraint failed"),
    )
    flush_calls = 0

    async def fail_flush_fk() -> None:
        nonlocal flush_calls
        flush_calls += 1
        raise fk_exc

    monkeypatch.setattr(db_session, "flush", fail_flush_fk)
    with pytest.raises(ValidationError, match="Referenced record does not exist"):
        await create_risk_detail(
            db=db_session,
            risk_data=RiskCreate(
                name="FK Fail Risk",
                process="Testing",
                description="FK violation",
                department_id=dept_id,
                owner_id=cro_id,
                risk_type="operational",
            ),
            current_user=await _reload_cro(),
        )
    assert flush_calls == 1

    # Real AsyncAdapt_asyncpg_dbapi.IntegrityError + asyncpg.exceptions discrimination
    def _wrap_asyncpg(pg_err: BaseException, *, name: str = "Test Risk", desc: str = "Desc") -> IntegrityError:
        adapted = AsyncAdapt_asyncpg_dbapi.IntegrityError(pg_err)
        adapted.__cause__ = pg_err
        return IntegrityError(
            "INSERT INTO risks (risk_id_code, name, description) VALUES ($1, $2, $3)",
            {"risk_id_code": "R-001", "name": name, "description": desc},
            adapted,
        )

    # 1) UniqueViolation on risks_pkey with SQL mentioning risk_id_code and params mentioning "Unique duplicate"
    #    must NOT be misclassified as risk_id_code collision or FK error (re-raises IntegrityError on attempt 1)
    pkey_err = asyncpg_exceptions.UniqueViolationError.new(
        {
            "C": "23505",
            "n": "risks_pkey",
            "M": 'duplicate key value violates unique constraint "risks_pkey"',
        }
    )
    pkey_sa_exc = _wrap_asyncpg(pkey_err, name="Unique duplicate", desc="Unique foreign key")
    pkey_calls = 0

    async def fail_flush_pkey() -> None:
        nonlocal pkey_calls
        pkey_calls += 1
        raise pkey_sa_exc

    monkeypatch.setattr(db_session, "flush", fail_flush_pkey)
    with pytest.raises(IntegrityError):
        await create_risk_detail(
            db=db_session,
            risk_data=RiskCreate(
                name="Unique duplicate",
                process="Testing",
                description="Unique foreign key",
                department_id=dept_id,
                owner_id=cro_id,
                risk_type="operational",
            ),
            current_user=await _reload_cro(),
        )
    assert pkey_calls == 1

    # 2) CheckViolation (23514) whose Risk name/description contain "Unique" and "foreign key"
    #    must NOT be misclassified as risk_id_code collision or FK violation
    check_err = asyncpg_exceptions.CheckViolationError.new(
        {
            "C": "23514",
            "n": "ck_risks_scores",
            "M": 'new row for relation "risks" violates check constraint "ck_risks_scores"',
        }
    )
    check_sa_exc = _wrap_asyncpg(check_err, name="Unique foreign key", desc="duplicate risk_id_code foreign key")
    check_calls = 0

    async def fail_flush_check() -> None:
        nonlocal check_calls
        check_calls += 1
        raise check_sa_exc

    monkeypatch.setattr(db_session, "flush", fail_flush_check)
    with pytest.raises(IntegrityError):
        await create_risk_detail(
            db=db_session,
            risk_data=RiskCreate(
                name="Unique foreign key",
                process="Testing",
                description="duplicate risk_id_code foreign key",
                department_id=dept_id,
                owner_id=cro_id,
                risk_type="operational",
            ),
            current_user=await _reload_cro(),
        )
    assert check_calls == 1

    # 3) ForeignKeyViolation (23503) via asyncpg -> ValidationError on attempt 1
    pg_fk_err = asyncpg_exceptions.ForeignKeyViolationError.new(
        {
            "C": "23503",
            "n": "risks_department_id_fkey",
            "M": 'insert or update on table "risks" violates foreign key constraint "risks_department_id_fkey"',
        }
    )
    pg_fk_sa_exc = _wrap_asyncpg(pg_fk_err)
    pg_fk_calls = 0

    async def fail_flush_pg_fk() -> None:
        nonlocal pg_fk_calls
        pg_fk_calls += 1
        raise pg_fk_sa_exc

    monkeypatch.setattr(db_session, "flush", fail_flush_pg_fk)
    with pytest.raises(ValidationError, match="Referenced record does not exist"):
        await create_risk_detail(
            db=db_session,
            risk_data=RiskCreate(
                name="Asyncpg FK Risk",
                process="Testing",
                description="Asyncpg FK",
                department_id=dept_id,
                owner_id=cro_id,
                risk_type="operational",
            ),
            current_user=await _reload_cro(),
        )
    assert pg_fk_calls == 1

    # 4) UniqueViolation on ix_risks_risk_id_code with explicit risk_id_code -> ConflictError on attempt 1
    code_err = asyncpg_exceptions.UniqueViolationError.new(
        {
            "C": "23505",
            "n": "ix_risks_risk_id_code",
            "M": 'duplicate key value violates unique constraint "ix_risks_risk_id_code"',
        }
    )
    code_sa_exc = _wrap_asyncpg(code_err)
    code_calls = 0

    async def fail_flush_code() -> None:
        nonlocal code_calls
        code_calls += 1
        raise code_sa_exc

    monkeypatch.setattr(db_session, "flush", fail_flush_code)
    with pytest.raises(ConflictError, match="already exists"):
        await create_risk_detail(
            db=db_session,
            risk_data=RiskCreate(
                risk_id_code="R-EXPLICIT-DUP",
                name="Explicit Dup Risk",
                process="Testing",
                description="Explicit dup",
                department_id=dept_id,
                owner_id=cro_id,
                risk_type="operational",
            ),
            current_user=await _reload_cro(),
        )
    assert code_calls == 1


# ---------------------------------------------------------------------------
# 14. C-A3-18: Exception revoke check & sub-outsourcing successor contract lock
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_18_revoke_exception_checks_remaining_active_and_sub_outsourcing_blocks_contract_move(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issue = Issue(
        title="Revoke Exception Issue",
        severity="high",
        status=IssueStatus.closed,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user_cro.id,
        created_by_id=test_user_cro.id,
        opened_at=utc_now() - timedelta(days=5),
        closed_at=utc_now() - timedelta(days=1),
    )
    db_session.add(issue)
    await db_session.flush()
    plan = IssueRemediationPlan(
        issue_id=issue.id,
        status=IssueRemediationStatus.active,
        progress_percent=40,
    )
    issue.remediation_plan = plan
    exc1 = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.approved.value,
        reason="Active exception 1",
        requested_by_id=test_user_cro.id,
        approved_by_id=test_user_cro.id,
        approved_at=utc_now() - timedelta(days=2),
        expires_at=utc_now() + timedelta(days=30),
    )
    db_session.add_all([plan, exc1])
    await db_session.commit()

    # Simulate legacy DB state where another active approved exception exists alongside exc1:
    # revoking exc1 must keep the closed issue closed.
    other_active = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.approved.value,
        reason="Legacy concurrent exception",
        requested_by_id=test_user_cro.id,
        approved_by_id=test_user_cro.id,
        approved_at=utc_now() - timedelta(days=1),
        expires_at=utc_now() + timedelta(days=60),
    )
    real_execute = db_session.execute

    class _FakeScalarResult:
        def scalars(self):
            return self

        def all(self):
            return [other_active]

    async def execute_with_other_active(stmt, *args, **kwargs):
        if "issue_exceptions" in str(stmt):
            return _FakeScalarResult()
        return await real_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", execute_with_other_active)
    await revoke_exception(db_session, issue=issue, exception=exc1, actor=test_user_cro)
    assert issue.status == IssueStatus.closed
    assert issue.closed_at is not None

    # Restore real execute and reset exc1 to approved -> revoking sole active exception reopens the issue
    monkeypatch.setattr(db_session, "execute", real_execute)
    exc1.status = IssueExceptionStatus.approved.value
    await db_session.commit()

    await revoke_exception(db_session, issue=issue, exception=exc1, actor=test_user_cro)
    assert issue.status == IssueStatus.in_progress.value
    assert issue.closed_at is None

    # Sub-outsourcing contract_id change must be rejected if a child references entry.id as predecessor
    vendor = _make_vendor("SubOut Vendor CA318", department_id=test_department.id, owner_id=test_user_cro.id)
    db_session.add(vendor)
    await db_session.flush()
    contract_a = VendorContract(
        vendor_id=vendor.id,
        contract_reference="CNT-A-CA318",
        arrangement_type="standalone",
    )
    contract_b = VendorContract(
        vendor_id=vendor.id,
        contract_reference="CNT-B-CA318",
        arrangement_type="standalone",
    )
    db_session.add_all([contract_a, contract_b])
    await db_session.flush()
    parent_entry = VendorSubOutsourcing(
        vendor_id=vendor.id,
        contract_id=contract_a.id,
        sub_provider_name="Tier 1 Sub",
    )
    db_session.add(parent_entry)
    await db_session.flush()
    child_entry = VendorSubOutsourcing(
        vendor_id=vendor.id,
        contract_id=contract_a.id,
        predecessor_id=parent_entry.id,
        sub_provider_name="Tier 2 Sub",
    )
    db_session.add(child_entry)
    await db_session.commit()

    with pytest.raises(ValidationError, match="successor") as direct_exc:
        await update_vendor_sub_outsourcing_detail(
            db=db_session,
            vendor_id=vendor.id,
            entry_id=parent_entry.id,
            payload=VendorSubOutsourcingUpdate(contract_id=contract_b.id),
            current_user=test_user_cro,
        )
    assert direct_exc.value.status_code == 422

    with pytest.raises(ValidationError, match="successor") as replay_exc:
        await _assert_sub_outsourcing_edit_chain(
            db_session,
            vendor.id,
            parent_entry,
            {"contract_id": contract_b.id},
        )
    assert replay_exc.value.status_code == 422


# ---------------------------------------------------------------------------
# 15. C-A3-19: KRI deadline seeded config keys + gross dashboard filtering
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_19_kri_deadline_config_and_gross_dashboard_filtering(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    clear_config_cache()
    db_session.add_all(
        [
            GlobalConfig(
                key="kri_warning_upper_margin_ratio",
                value="0.15",
                value_type="string",
                category="notifications",
                display_name="KRI Warning Margin",
            ),
            GlobalConfig(
                key="kri_reminder_days_before",
                value="5",
                value_type="int",
                category="notifications",
                display_name="KRI Reminder Days",
            ),
            GlobalConfig(
                key="overdue_reminder_weeks",
                value="0",
                value_type="int",
                category="notifications",
                display_name="Overdue Reminder Weeks",
            ),
        ]
    )
    await db_session.commit()
    try:
        cfg = await load_kri_deadline_config(db_session)
        assert cfg["near_breach_threshold"] == pytest.approx(0.85)
        assert cfg["advance_reminder_days"] == 5
        assert cfg["overdue_reminder_weeks"] == 1

        # Removing kri_warning_upper_margin_ratio and priming _config_cache via get_kri_monitoring_config()
        # must NOT shadow an explicit near_breach_threshold row in GlobalConfig
        await db_session.execute(
            delete(GlobalConfig).where(GlobalConfig.key == "kri_warning_upper_margin_ratio")
        )
        db_session.add(
            GlobalConfig(
                key="near_breach_threshold",
                value="0.72",
                value_type="string",
                category="notifications",
                display_name="Near Breach Threshold",
            )
        )
        await db_session.commit()
        clear_config_cache()
        monitoring_cfg = await get_kri_monitoring_config(db_session)
        assert monitoring_cfg.warning_upper_margin_ratio == pytest.approx(0.10)
        cfg_after_cache_prime = await load_kri_deadline_config(db_session)
        assert cfg_after_cache_prime["near_breach_threshold"] == pytest.approx(0.72)
    finally:
        clear_config_cache()

    # Risk with HIGH gross score (4x4=16 -> critical under default >=16) and LOW net score (1x2=2)
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA319-GROSS",
        overrides={
            "gross_probability": 4,
            "gross_impact": 4,
            "gross_score": 16,
            "net_probability": 1,
            "net_impact": 2,
            "net_score": 2,
        },
    )
    await db_session.commit()

    gross_critical = await load_risk_distribution(
        db=db_session,
        current_user=test_user_cro,
        department_id=test_department.id,
        risk_level="critical",
        risk_type="gross",
        include_archived=False,
    )
    assert any(item.probability == 4 and item.impact == 4 and item.count == 1 for item in gross_critical.distribution)

    gross_low = await load_risk_distribution(
        db=db_session,
        current_user=test_user_cro,
        department_id=test_department.id,
        risk_level="low",
        risk_type="gross",
        include_archived=False,
    )
    assert gross_low.distribution == []

    cell_rows = await load_risks_by_cell(
        db=db_session,
        current_user=test_user_cro,
        probability=4,
        impact=4,
        department_id=test_department.id,
        risk_type="gross",
        include_archived=False,
        risk_level="critical",
    )
    assert len(cell_rows) == 1
    assert cell_rows[0]["id"] == risk.id
    assert cell_rows[0]["gross_score"] == 16
    assert cell_rows[0]["net_score"] == 2


# ---------------------------------------------------------------------------
# 16. C-A3-18: Exception renewal expires stale approved row + concurrent 409
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_18_approve_exception_expires_stale_row_and_returns_409_on_concurrent_duplicate(
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user_employee: User,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issue = Issue(
        title="Exception Renewal & Conflict Issue",
        severity="high",
        status=IssueStatus.in_progress,
        source_type="manual",
        department_id=test_department.id,
        owner_user_id=test_user_employee.id,
        created_by_id=test_user_cro.id,
        opened_at=utc_now() - timedelta(days=20),
    )
    db_session.add(issue)
    await db_session.flush()

    stale_approved = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.approved.value,
        reason="Prior exception now expired in time",
        requested_by_id=test_user_employee.id,
        approved_by_id=test_user_cro.id,
        approved_at=utc_now() - timedelta(days=15),
        expires_at=utc_now() - timedelta(days=1),
    )
    replacement_req = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.requested.value,
        reason="Renewal exception request",
        requested_by_id=test_user_employee.id,
        requested_at=utc_now() - timedelta(hours=2),
    )
    concurrent_req = IssueException(
        issue_id=issue.id,
        status=IssueExceptionStatus.requested.value,
        reason="Concurrent duplicate exception request",
        requested_by_id=test_user_employee.id,
        requested_at=utc_now() - timedelta(hours=1),
    )
    db_session.add_all([stale_approved, replacement_req, concurrent_req])
    await db_session.commit()
    issue_id = issue.id
    stale_id = stale_approved.id
    replacement_id = replacement_req.id
    concurrent_id = concurrent_req.id

    async with client_factory(current_user=test_user_cro) as client:
        # (a) Renewing while a prior status='approved' row has expires_at < now succeeds and expires prior row
        renew_resp = await client.post(
            f"/api/v1/issues/{issue_id}/approve-exception",
            json={
                "exception_id": replacement_id,
                "expires_at": (utc_now() + timedelta(days=30)).isoformat(),
            },
        )
        assert renew_resp.status_code == 200, renew_resp.text
        assert renew_resp.json()["id"] == replacement_id
        assert renew_resp.json()["status"] == "approved"

        reloaded_stale = (
            await db_session.execute(
                select(IssueException)
                .where(IssueException.id == stale_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert reloaded_stale.status == IssueExceptionStatus.expired

        expiry_audit = (
            await db_session.execute(
                select(ActivityLog).where(
                    ActivityLog.entity_type == ActivityEntityType.ISSUE_EXCEPTION.value,
                    ActivityLog.entity_id == stale_id,
                    ActivityLog.action == ActivityAction.STATUS_CHANGE.value,
                )
            )
        ).scalar_one_or_none()
        assert expiry_audit is not None
        assert expiry_audit.changes == {"status": {"old": "approved", "new": "expired"}}

        # (b) Concurrent duplicate approval hitting uq_issue_exceptions_one_approved_per_issue returns HTTP 409
        monkeypatch.setattr("app.services._issue_workflow.execution.active_exception", lambda _issue: None)
        conflict_resp = await client.post(
            f"/api/v1/issues/{issue_id}/approve-exception",
            json={
                "exception_id": concurrent_id,
                "expires_at": (utc_now() + timedelta(days=30)).isoformat(),
            },
        )
        assert conflict_resp.status_code == 409, conflict_resp.text
        assert "active approved exception" in conflict_resp.json()["detail"].lower()

    db_session.expire_all()
    reloaded_concurrent = (
        await db_session.execute(select(IssueException).where(IssueException.id == concurrent_id))
    ).scalar_one()
    assert reloaded_concurrent.status == IssueExceptionStatus.requested
    concurrent_outbox = (
        await db_session.execute(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_type == "issue_exception",
                OutboxEvent.aggregate_id == concurrent_id,
                OutboxEvent.event_type == "issue.exception_approved",
            )
        )
    ).scalar_one_or_none()
    assert concurrent_outbox is None


# ---------------------------------------------------------------------------
# 17. C-A3-09: prepare_kri_update zero-tolerance + ValidationError auto-reject
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a3_09_prepare_kri_update_zero_tolerance_and_vendor_validation_error_auto_reject(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
) -> None:
    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA309-ZT",
    )
    zero_kri = await create_test_kri(
        db_session,
        risk_id=risk.id,
        metric_name="Zero Tolerance Direct Update KRI",
        overrides={"current_value": 0.0, "lower_limit": 0.0, "upper_limit": 0.0},
    )
    other_cro = User(
        name="Requester CRO CA309",
        email="requester.cro.ca309@example.com",
        department_id=test_department.id,
        role_id=test_user_cro.role_id,
        is_active=True,
    )
    promoted_vendor = _make_vendor(
        "Newly Protected Vendor CA309",
        department_id=test_department.id,
        owner_id=test_user_cro.id,
    )
    db_session.add_all(
        [
            other_cro,
            promoted_vendor,
            ApprovalScenario(
                key="protected_vendor_edit",
                display_name="Protected Vendor Edit",
                description="Independent approval for protected vendors",
                requires_approval=True,
                approver_roles=["risk_manager", "cro"],
            ),
        ]
    )
    await db_session.commit()

    # Non-limit update on a zero-tolerance [0.0, 0.0] KRI must succeed
    prepared, _, _ = await prepare_kri_update(
        db_session,
        kri_id=zero_kri.id,
        update_data={"description": "Updated zero-tolerance description"},
        current_user=test_user_cro,
    )
    assert prepared.id == zero_kri.id

    # Explicit equal limits [0.0, 0.0] and [5.0, 5.0] must succeed
    await prepare_kri_update(
        db_session,
        kri_id=zero_kri.id,
        update_data={"lower_limit": 0.0, "upper_limit": 0.0},
        current_user=test_user_cro,
    )
    await prepare_kri_update(
        db_session,
        kri_id=zero_kri.id,
        update_data={"lower_limit": 5.0, "upper_limit": 5.0},
        current_user=test_user_cro,
    )

    # Inverted limits must still be rejected with ValidationError
    with pytest.raises(ValidationError, match="lower_limit"):
        await prepare_kri_update(
            db_session,
            kri_id=zero_kri.id,
            update_data={"lower_limit": 10.0, "upper_limit": 5.0},
            current_user=test_user_cro,
        )

    # (a) Deleted vendor (ValidationError from ensure_vendors_exist) auto-rejects instead of wedging PENDING
    original_desc = zero_kri.description
    deleted_vendor_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=zero_kri.id,
        resource_name=zero_kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=other_cro.id,
        reason="Link vendor deleted before approval",
        status=ApprovalStatus.PENDING,
        pending_changes={
            "description": {"old": original_desc, "new": "Must not apply on deleted vendor"},
            "linked_vendor_ids": {"old": [], "new": [999_999]},
        },
    )
    db_session.add(deleted_vendor_approval)
    await db_session.commit()

    deleted_outcome = await approve_request_workflow(
        db_session, deleted_vendor_approval.id, test_user_cro, "Approve deleted vendor link"
    )
    assert deleted_outcome.status == ApprovalStatus.REJECTED
    assert "Auto-rejected:" in (deleted_outcome.resolution_notes or "")
    assert "Vendor not found" in (deleted_outcome.resolution_notes or "")
    await db_session.refresh(zero_kri)
    assert zero_kri.description == original_desc

    # (b) Newly-protected vendor (ValidationError from assert_no_direct_protected_vendor_links) auto-rejects cleanly
    promoted_vendor.replaceability = "not_substitutable"
    protected_vendor_approval = ApprovalRequest(
        resource_type=ApprovalResourceType.KRI,
        resource_id=zero_kri.id,
        resource_name=zero_kri.metric_name,
        action_type=ApprovalActionType.EDIT,
        requested_by_id=other_cro.id,
        reason="Link vendor promoted to protected before approval",
        status=ApprovalStatus.PENDING,
        pending_changes={
            "description": {"old": original_desc, "new": "Must not apply on protected vendor"},
            "linked_vendor_ids": {"old": [], "new": [promoted_vendor.id]},
        },
    )
    db_session.add(protected_vendor_approval)
    await db_session.commit()

    protected_outcome = await approve_request_workflow(
        db_session, protected_vendor_approval.id, test_user_cro, "Approve newly protected vendor link"
    )
    assert protected_outcome.status == ApprovalStatus.REJECTED
    assert "Auto-rejected:" in (protected_outcome.resolution_notes or "")
    assert "protected Vendor relationship" in (protected_outcome.resolution_notes or "")
    await db_session.refresh(zero_kri)
    assert zero_kri.description == original_desc
    links = (
        await db_session.execute(select(VendorKRILink).where(VendorKRILink.kri_id == zero_kri.id))
    ).scalars().all()
    assert links == []


# ---------------------------------------------------------------------------
# 18. C-A4-05: scan_uncategorised_items savepoint recovery on concurrent race
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c_a4_05_scan_uncategorised_items_recovers_from_concurrent_insert_via_savepoint(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uncat_dept = Department(name="Uncategorised", code="UNCAT", is_active=True)
    db_session.add(uncat_dept)
    await db_session.flush()

    risk_race = await create_test_risk(
        db_session,
        department_id=uncat_dept.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA405-RACE",
    )
    risk_new = await create_test_risk(
        db_session,
        department_id=uncat_dept.id,
        owner_id=test_user_cro.id,
        risk_id_code="R-CA405-NEW",
    )
    ctrl_race = await create_test_control(
        db_session,
        department_id=uncat_dept.id,
        owner_id=test_user_cro.id,
        name="Uncat Control Race CA405",
    )
    ctrl_new = await create_test_control(
        db_session,
        department_id=uncat_dept.id,
        owner_id=test_user_cro.id,
        name="Uncat Control New CA405",
    )
    kri_race = await create_test_kri(db_session, risk_id=risk_race.id, metric_name="Uncat KRI Race CA405")
    kri_new = await create_test_kri(db_session, risk_id=risk_new.id, metric_name="Uncat KRI New CA405")
    unlinked_race = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        name="Unlinked Control Race CA405",
    )
    unlinked_new = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user_cro.id,
        name="Unlinked Control New CA405",
    )
    await db_session.commit()

    # Simulate concurrent flag_orphaned_items inserting a pending orphan for one item in each of
    # the 4 scan loops right AFTER scan_uncategorised_items executes its candidate SELECT query.
    injected: set[tuple[str, int]] = set()
    race_targets = [
        ("risk", risk_race.id),
        ("control", ctrl_race.id),
        ("kri", kri_race.id),
        ("control", unlinked_race.id),
    ]
    real_execute = db_session.execute

    async def execute_with_concurrent_race(stmt, *args, **kwargs):
        result = await real_execute(stmt, *args, **kwargs)
        sql = str(stmt)
        for item_type, item_id in race_targets:
            if (item_type, item_id) in injected:
                continue
            should_inject = (
                (item_type == "risk" and "FROM risks" in sql and "NOT IN" in sql)
                or (
                    item_type == "control"
                    and item_id == ctrl_race.id
                    and "FROM controls" in sql
                    and "controls.department_id =" in sql
                )
                or (item_type == "kri" and "FROM key_risk_indicators" in sql and "NOT IN" in sql)
                or (
                    item_type == "control"
                    and item_id == unlinked_race.id
                    and "FROM controls" in sql
                    and "control_risk_links" in sql
                )
            )
            if should_inject:
                injected.add((item_type, item_id))
                db_session.add(
                    OrphanedItem(
                        item_type=item_type,
                        item_id=item_id,
                        previous_owner_id=test_user_cro.id,
                        status="pending",
                        orphaned_at=utc_now(),
                    )
                )
                await db_session.flush()
        return result

    monkeypatch.setattr(db_session, "execute", execute_with_concurrent_race)
    try:
        newly_flagged = await scan_uncategorised_items(db_session)
    finally:
        monkeypatch.setattr(db_session, "execute", real_execute)

    # All 4 race targets must have been injected concurrently, and only the 4 genuinely new rows counted
    assert injected == set(race_targets)
    assert newly_flagged == 4

    all_pending = (
        await db_session.execute(select(OrphanedItem).where(OrphanedItem.status == "pending"))
    ).scalars().all()
    assert {(row.item_type, row.item_id) for row in all_pending} == {
        ("risk", risk_race.id),
        ("risk", risk_new.id),
        ("control", ctrl_race.id),
        ("control", ctrl_new.id),
        ("kri", kri_race.id),
        ("kri", kri_new.id),
        ("control", unlinked_race.id),
        ("control", unlinked_new.id),
    }
    assert len(all_pending) == 8

