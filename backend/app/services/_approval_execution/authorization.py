from typing import Optional

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.approval_helpers import get_primary_approver_for_control, get_primary_approver_for_risk
from app.core.datetime_utils import utc_now
from app.core.exceptions import AuthorizationError, ValidationError
from app.models import (
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
    ControlRiskLink,
    KeyRiskIndicator,
    Risk,
    User,
)
from app.services.approval_scenario_policy import (
    ApprovalPrivilegeTier,
    can_resolve_scenario_approval,
    can_view_approval_resource,
    ensure_user_permissions_loaded,
    resolve_approval_privilege_tier,
    scenario_roles_for_approval,
)


async def _is_live_risk_owner_approver(
    db: AsyncSession,
    current_user: User,
    approval: ApprovalRequest,
) -> bool:
    """Verify the user still matches the live risk owner or department-manager fallback."""
    if approval.resource_id is None:
        return False
    if approval.resource_type == ApprovalResourceType.RISK:
        live_approver_id = await get_primary_approver_for_risk(
            db,
            approval.resource_id,
            requester_id=approval.requested_by_id,
        )
        return live_approver_id == current_user.id
    if approval.resource_type == ApprovalResourceType.KRI:
        kri = await db.get(KeyRiskIndicator, approval.resource_id)
        if kri is None:
            return False
        live_approver_id = await get_primary_approver_for_risk(
            db,
            kri.risk_id,
            requester_id=approval.requested_by_id,
        )
        return live_approver_id == current_user.id
    if approval.resource_type == ApprovalResourceType.CONTROL:
        linked_owner = await db.scalar(
            select(
                exists(
                    select(1)
                    .select_from(ControlRiskLink)
                    .join(Risk, Risk.id == ControlRiskLink.risk_id)
                    .where(
                        ControlRiskLink.control_id == approval.resource_id,
                        Risk.owner_id == current_user.id,
                    )
                )
            )
        )
        if linked_owner:
            return True
        live_approver_id = await get_primary_approver_for_control(
            db,
            approval.resource_id,
            requester_id=approval.requested_by_id,
        )
        return live_approver_id == current_user.id
    return False


def _matched_only_via_primary_approver(approval: ApprovalRequest, current_user: User) -> bool:
    roles = scenario_roles_for_approval(approval)
    if roles is None:
        return False
    role_name = getattr(getattr(current_user, "role", None), "name", None)
    return role_name not in roles


async def assert_can_approve(
    db: AsyncSession,
    approval: ApprovalRequest,
    current_user: User,
) -> tuple[bool, bool, bool]:
    """Check if current_user can approve the given approval.

    Returns:
        Tuple of (is_privileged, is_primary_approver, is_scenario_approver)

    Raises:
        AuthorizationError if user cannot approve
        ValidationError if approval is not in a pending state
    """
    if not getattr(current_user, "is_active", True):
        raise AuthorizationError("Access denied")

    current_user = await ensure_user_permissions_loaded(db, current_user)
    tier = await resolve_approval_privilege_tier(db, current_user, approval)

    if tier.is_requester:
        raise AuthorizationError("Users cannot approve their own requests")

    if approval.status == ApprovalStatus.PENDING:
        if tier.scenario_match is False:
            raise AuthorizationError("This approval scenario does not allow your role to approve this request")
        if tier.scenario_match is True:
            if not await can_resolve_scenario_approval(db, current_user, approval):
                raise AuthorizationError("Access denied")
            if (
                not tier.is_privileged
                and tier.is_primary_approver
                and _matched_only_via_primary_approver(approval, current_user)
                and not await _is_live_risk_owner_approver(db, current_user, approval)
            ):
                raise AuthorizationError("Access denied")
        if tier.scenario_match is None:
            if not tier.is_primary_approver and not tier.is_privileged:
                raise AuthorizationError("Only the primary approver or a privileged user can approve this request")
            if tier.is_primary_approver and not tier.is_privileged:
                if not await can_view_approval_resource(db, current_user, approval):
                    raise AuthorizationError("Access denied")
    elif approval.status == ApprovalStatus.PENDING_PRIVILEGED:
        if tier.privileged_scenario_match is False or not tier.is_privileged:
            raise AuthorizationError("This request requires approval-resolution authority")
    else:
        raise ValidationError(f"Cannot approve request with status: {approval.status.value}")

    return tier.is_privileged, tier.is_primary_approver, tier.scenario_match is True


async def assert_can_reject(db: AsyncSession, approval: ApprovalRequest, current_user: User) -> None:
    if not getattr(current_user, "is_active", True):
        raise AuthorizationError("Access denied")

    if approval.status not in (ApprovalStatus.PENDING, ApprovalStatus.PENDING_PRIVILEGED):
        raise ValidationError(f"Cannot reject request with status: {approval.status.value}")

    current_user = await ensure_user_permissions_loaded(db, current_user)
    tier = await resolve_approval_privilege_tier(db, current_user, approval)
    if tier.scenario_match is None:
        if not tier.is_privileged:
            raise AuthorizationError("Only authorized approval resolvers can reject requests")
    elif tier.is_requester:
        raise AuthorizationError("Requesters must cancel their own approval requests instead of rejecting them")
    elif approval.status == ApprovalStatus.PENDING:
        if not tier.scenario_match:
            raise AuthorizationError("This approval scenario does not allow your role to reject this request")
        if not await can_resolve_scenario_approval(db, current_user, approval):
            raise AuthorizationError("Access denied")
        if (
            not tier.is_privileged
            and tier.is_primary_approver
            and _matched_only_via_primary_approver(approval, current_user)
            and not await _is_live_risk_owner_approver(db, current_user, approval)
        ):
            raise AuthorizationError("Access denied")
    elif not tier.is_privileged or tier.privileged_scenario_match is not True:
        raise AuthorizationError("This request requires approval-resolution authority")


async def assert_can_cancel(
    db: AsyncSession,
    approval: ApprovalRequest,
    current_user: User,
) -> ApprovalPrivilegeTier:
    if not getattr(current_user, "is_active", True):
        raise AuthorizationError("Access denied")

    tier = await resolve_approval_privilege_tier(db, current_user, approval)
    if not tier.is_requester and not tier.is_privileged:
        raise AuthorizationError("Only the requester or approval resolvers can cancel requests")

    if approval.status not in (ApprovalStatus.PENDING, ApprovalStatus.PENDING_PRIVILEGED):
        raise ValidationError(f"Cannot cancel request with status: {approval.status.value}")

    return tier


def apply_status_transition(
    approval: ApprovalRequest,
    *,
    current_user: User,
    resolution_notes: Optional[str],
    is_privileged: bool,
    is_primary_approver: bool,
    is_scenario_approver: bool,
) -> bool:
    """Apply the status transition for an approval.

    Mutates the approval object in place.

    Returns:
        True if side effects (DELETE/EDIT) should be applied,
        False if transitioning to PENDING_PRIVILEGED (no side effects yet).
    """
    if approval.status == ApprovalStatus.PENDING:
        if is_privileged:
            # Privileged user bypasses tiered approval
            approval.status = ApprovalStatus.APPROVED
            approval.resolved_by_id = current_user.id
            approval.resolved_at = utc_now()
            approval.resolution_notes = resolution_notes
            return True
        elif is_primary_approver or is_scenario_approver:
            # First-stage approver approving
            approval.primary_approved_at = utc_now()
            if approval.requires_privileged_approval:
                # Move to PENDING_PRIVILEGED
                approval.status = ApprovalStatus.PENDING_PRIVILEGED
                approval.resolution_notes = (
                    f"Primary approval by Risk Owner: {resolution_notes}"
                    if is_primary_approver
                    else f"Scenario approval: {resolution_notes}"
                )
                return False
            else:
                # No privileged approval needed, finalize
                approval.status = ApprovalStatus.APPROVED
                approval.resolved_by_id = current_user.id
                approval.resolved_at = utc_now()
                approval.resolution_notes = resolution_notes
                return True

    elif approval.status == ApprovalStatus.PENDING_PRIVILEGED:
        # Privileged user finalizing after primary approval
        approval.status = ApprovalStatus.APPROVED
        approval.privileged_approver_id = current_user.id
        approval.privileged_approved_at = utc_now()
        approval.resolved_by_id = current_user.id
        approval.resolved_at = utc_now()
        approval.resolution_notes = (approval.resolution_notes or "") + f"\nPrivileged approval: {resolution_notes}"
        return True

    # Should not reach here if assert_can_approve was called
    return False
