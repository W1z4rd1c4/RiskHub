from __future__ import annotations

from app.core.permissions import has_permission
from app.models import ApprovalRequest, ApprovalResourceType, ApprovalStatus, User
from app.schemas.approval_request import ApprovalRequestCapabilities
from app.services._governed_mutations import GovernedProcessIdentity
from app.services.approval_scenario_policy import approval_privilege_tier

from .common import PENDING_APPROVAL_STATUSES


def _can_potentially_view_approval_resource(
    current_user: User,
    approval: ApprovalRequest,
    *,
    is_privileged: bool,
) -> bool:
    if is_privileged:
        return True
    if approval.resource_type in (ApprovalResourceType.RISK, ApprovalResourceType.KRI):
        return has_permission(current_user, "risks", "read")
    if approval.resource_type == ApprovalResourceType.CONTROL:
        return has_permission(current_user, "controls", "read")
    if approval.resource_type == ApprovalResourceType.THREAT:
        return has_permission(current_user, "threats", "read")
    return True


def approval_capabilities(
    *,
    approval: ApprovalRequest,
    current_user: User,
    governed_identity: GovernedProcessIdentity | None = None,
    governed_resolver: bool = False,
    has_resource_access: bool | None = None,
) -> ApprovalRequestCapabilities:
    is_active = bool(getattr(current_user, "is_active", True))
    if governed_identity is not None:
        is_pending = approval.status in PENDING_APPROVAL_STATUSES
        is_requester = governed_identity.requested_by_id == current_user.id
        can_resolve = bool(is_active and is_pending and governed_resolver and not is_requester)
        return ApprovalRequestCapabilities(
            can_read=True,
            can_approve=can_resolve,
            can_reject=can_resolve,
            can_cancel=bool(is_active and is_pending and is_requester),
            can_cancel_as_requester=bool(is_active and is_pending and is_requester),
            can_cancel_as_resolver=False,
            can_view_pending_changes=bool(governed_identity.pending_changes),
            can_view_resolution_notes=approval.resolution_notes is not None,
            can_inspect_side_effects=can_resolve,
            is_requester=is_requester,
            is_primary_approver=False,
            is_privileged_resolver=can_resolve,
            is_pending=is_pending,
            requires_privileged_resolution=False,
            would_apply_side_effects_on_approve=can_resolve,
        )

    tier = approval_privilege_tier(current_user, approval)
    is_privileged = tier.is_privileged
    is_requester = tier.is_requester
    is_pending = approval.status in PENDING_APPROVAL_STATUSES
    can_view_resource = (
        has_resource_access
        if has_resource_access is not None
        else _can_potentially_view_approval_resource(
            current_user,
            approval,
            is_privileged=is_privileged,
        )
    )
    is_primary_approver = bool(
        tier.is_primary_approver and is_active and (is_privileged or can_view_resource)
    )
    scenario_match = (
        None
        if tier.scenario_match is None
        else bool(tier.scenario_match and is_active and (is_privileged or can_view_resource))
    )
    privileged_scenario_match = tier.privileged_scenario_match
    if scenario_match is None:
        can_approve = is_active and not is_requester and (
            (approval.status == ApprovalStatus.PENDING and (is_primary_approver or is_privileged))
            or (approval.status == ApprovalStatus.PENDING_PRIVILEGED and is_privileged)
        )
        can_reject = bool(is_active and is_pending and is_privileged)
    else:
        can_approve = is_active and not is_requester and (
            (approval.status == ApprovalStatus.PENDING and scenario_match)
            or (
                approval.status == ApprovalStatus.PENDING_PRIVILEGED
                and is_privileged
                and privileged_scenario_match is True
            )
        )
        can_reject = is_active and not is_requester and bool(
            (approval.status == ApprovalStatus.PENDING and scenario_match)
            or (
                approval.status == ApprovalStatus.PENDING_PRIVILEGED
                and is_privileged
                and privileged_scenario_match is True
            )
        )
    can_cancel_as_requester = bool(is_active and is_pending and is_requester)
    is_governed_mutation = approval.governed_mutation_proposal is not None
    can_cancel_as_resolver = bool(
        is_active and is_pending and is_privileged and not is_governed_mutation
    )
    requires_privileged_resolution = bool(
        approval.requires_privileged_approval or approval.status == ApprovalStatus.PENDING_PRIVILEGED
    )
    is_first_stage_approver = is_primary_approver or scenario_match is True
    would_apply_side_effects_on_approve = bool(
        can_approve
        and (
            is_privileged
            or (
                approval.status == ApprovalStatus.PENDING
                and is_first_stage_approver
                and not approval.requires_privileged_approval
            )
        )
    )
    return ApprovalRequestCapabilities(
        can_read=True,
        can_approve=can_approve,
        can_reject=can_reject,
        can_cancel=can_cancel_as_requester or can_cancel_as_resolver,
        can_cancel_as_requester=can_cancel_as_requester,
        can_cancel_as_resolver=can_cancel_as_resolver,
        can_view_pending_changes=bool(approval.pending_changes),
        can_view_resolution_notes=approval.resolution_notes is not None,
        can_inspect_side_effects=bool(is_active and is_privileged),
        is_requester=is_requester,
        is_primary_approver=is_primary_approver,
        is_privileged_resolver=is_privileged,
        is_pending=is_pending,
        requires_privileged_resolution=requires_privileged_resolution,
        would_apply_side_effects_on_approve=would_apply_side_effects_on_approve,
    )
