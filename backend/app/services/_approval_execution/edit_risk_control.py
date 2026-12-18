import logging
from collections.abc import Mapping
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import activity_logger
from app.core.audit.control import control_updated
from app.core.audit.risk import risk_updated
from app.core.exceptions import ValidationError
from app.models import ApprovalRequest, ApprovalResourceType, Control, Risk, User
from app.schemas.risk import RiskStatusEnum

from .constants import EDITABLE_FIELDS
from .helpers import (
    apply_whitelisted_pending_changes,
    archived_resource_auto_rejection,
    missing_resource_auto_rejection,
)
from .results import SideEffectResult

logger = logging.getLogger("app.services.approval_execution_service")


def _validate_risk_edit_status(changes: Mapping[str, Any]) -> None:
    if "status" not in changes:
        return
    change = changes["status"]
    proposed = change.get("new") if isinstance(change, Mapping) else None
    if not isinstance(proposed, str) or proposed not in {status.value for status in RiskStatusEnum}:
        raise ValidationError(
            "This stored Risk edit does not match the current lifecycle contract. "
            "Cancel or reject it and submit a new request through the appropriate action.",
            code="risk_edit_status_unsupported",
        )


def _risk_execution_changes(changes: dict) -> dict:
    """Convert the persisted ISO date copy without mutating approval storage."""
    acceptance_change = changes.get("acceptance_date")
    if not isinstance(acceptance_change, dict):
        return changes

    converted_change = dict(acceptance_change)
    for side in ("old", "new"):
        value = converted_change.get(side)
        if isinstance(value, str):
            try:
                converted_change[side] = date.fromisoformat(value)
            except ValueError:
                pass
    converted_changes = dict(changes)
    converted_changes["acceptance_date"] = converted_change
    return converted_changes


async def _apply_edit_risk_control(
    db: AsyncSession,
    approval: ApprovalRequest,
    current_user: User,
) -> SideEffectResult:
    """Apply pending_changes to Risk or Control.

    For risks: also recomputes derived scores (gross_score, net_score) if probability/impact changed.
    For controls: also sets updated_by_id for audit attribution.
    """
    changes = approval.pending_changes
    if not changes:
        return SideEffectResult.applied()

    if approval.resource_type == ApprovalResourceType.RISK:
        changes = _risk_execution_changes(changes)
        risk_result = await db.execute(select(Risk).where(Risk.id == approval.resource_id).with_for_update())
        risk = risk_result.scalar_one_or_none()
        if not risk:
            return missing_resource_auto_rejection(approval, resource_label="Risk", logger=logger)
        if risk.is_archived:
            return archived_resource_auto_rejection(approval, resource_label="Risk", logger=logger)
        if risk:
            previous_owner_id = risk.owner_id
            allowed_fields = EDITABLE_FIELDS.get("risk", set())
            field_changes = await apply_whitelisted_pending_changes(
                db,
                approval=approval,
                target=risk,
                changes=changes,
                allowed_fields=allowed_fields,
                owner_field_labels={"owner_id": "Risk owner"},
                validate_changes=_validate_risk_edit_status,
            )
            if field_changes.stale_result is not None:
                return field_changes.stale_result
            risk_applied_changes = field_changes.applied_changes
            risk_rejected_fields = field_changes.rejected_fields

            # Log rejected fields (security audit, no values logged)
            if risk_rejected_fields:
                logger.warning(
                    f"Approval #{approval.id}: Rejected non-whitelisted fields for risk: {risk_rejected_fields}"
                )

            # Recompute derived scores if probability/impact changed
            gross_inputs_changed = any(k in risk_applied_changes for k in ("gross_probability", "gross_impact"))
            net_inputs_changed = any(k in risk_applied_changes for k in ("net_probability", "net_impact"))

            if gross_inputs_changed:
                old_gross_score = risk.gross_score
                risk.gross_score = risk.gross_probability * risk.gross_impact
                if risk.gross_score != old_gross_score:
                    risk_applied_changes["gross_score"] = {"old": old_gross_score, "new": risk.gross_score}

            if net_inputs_changed:
                old_net_score = risk.net_score
                risk.net_score = risk.net_probability * risk.net_impact
                if risk.net_score != old_net_score:
                    risk_applied_changes["net_score"] = {"old": old_net_score, "new": risk.net_score}

            if "owner_id" in risk_applied_changes and risk.owner_id != previous_owner_id and risk.owner_id is not None:
                from app.services._risk_questionnaires import sync_open_questionnaire_owner

                await sync_open_questionnaire_owner(
                    db,
                    risk_id=risk.id,
                    new_owner_id=risk.owner_id,
                )

            if risk_applied_changes:
                await risk_updated(
                    db,
                    actor=current_user,
                    risk=risk,
                    changes=risk_applied_changes,
                    description=f"Updated via approval #{approval.id}",
                    log_activity_func=activity_logger.log_activity,
                )
            return SideEffectResult.applied()

    elif approval.resource_type == ApprovalResourceType.CONTROL:
        control_result = await db.execute(select(Control).where(Control.id == approval.resource_id).with_for_update())
        control = control_result.scalar_one_or_none()
        if not control:
            return missing_resource_auto_rejection(approval, resource_label="Control", logger=logger)
        if control.is_archived:
            return archived_resource_auto_rejection(approval, resource_label="Control", logger=logger)
        if control:
            allowed_fields = EDITABLE_FIELDS.get("control", set())
            field_changes = await apply_whitelisted_pending_changes(
                db,
                approval=approval,
                target=control,
                changes=changes,
                allowed_fields=allowed_fields,
                owner_field_labels={"control_owner_id": "Control owner"},
            )
            if field_changes.stale_result is not None:
                return field_changes.stale_result
            control_applied_changes = field_changes.applied_changes
            control_rejected_fields = field_changes.rejected_fields

            # Log rejected fields (security audit, no values logged)
            if control_rejected_fields:
                logger.warning(
                    f"Approval #{approval.id}: Rejected non-whitelisted fields for control: {control_rejected_fields}"
                )

            # Set audit attribution for control edits
            if control_applied_changes:
                control.updated_by_id = current_user.id
                await control_updated(
                    db,
                    actor=current_user,
                    control=control,
                    changes=control_applied_changes,
                    description=f"Updated via approval #{approval.id}",
                    log_activity_func=activity_logger.log_activity,
                )
            return SideEffectResult.applied()
    return SideEffectResult.applied()
