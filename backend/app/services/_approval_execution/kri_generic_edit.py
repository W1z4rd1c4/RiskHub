from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import activity_logger
from app.core.audit.kri import kri_updated
from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.core.owner_reference_validation import validate_active_owner_reference
from app.core.user_query_options import user_selectinload_options
from app.models import ApprovalRequest, KeyRiskIndicator, User
from app.services._kri_history import record_approved_kri_current_value_edit
from app.services._vendor_links import apply_kri_vendor_assignment_change, normalize_vendor_ids

from .constants import EDITABLE_FIELDS
from .results import SideEffectResult
from .staleness import reject_if_stale_pending_change, reject_if_stale_value

logger = logging.getLogger("app.services.approval_execution_service")


async def _apply_kri_generic_edit(
    db: AsyncSession,
    approval: ApprovalRequest,
    kri: KeyRiskIndicator,
    changes: dict,
    current_user: User,
    approval_id: int,
) -> SideEffectResult:
    """Apply generic field edits to a KRI, with optional value recording."""
    value_change = changes.get("current_value")
    allowed_fields = EDITABLE_FIELDS.get("kri", set())
    applied_changes: dict = {}
    rejected_fields: list[str] = []
    current_vendor_ids = sorted(link.vendor_id for link in getattr(kri, "vendor_links", []) or [])
    legacy_field_aliases = {
        "measurement_unit": "unit",
        "reporting_frequency": "frequency",
    }

    for field, vals in changes.items():
        mapped_field = legacy_field_aliases.get(field, field)
        if mapped_field != "linked_vendor_ids":
            continue
        stale_result = reject_if_stale_value(
            approval,
            field="linked_vendor_ids",
            current_value=current_vendor_ids,
            expected_value=normalize_vendor_ids((vals or {}).get("old")),
        )
        if stale_result is not None:
            return stale_result
        break

    stale_result = reject_if_stale_pending_change(
        approval,
        target=kri,
        changes=changes,
        allowed_fields=allowed_fields - {"linked_vendor_ids", "current_value"},
        field_aliases=legacy_field_aliases,
    )
    if stale_result is not None:
        return stale_result

    if "lower_limit" in changes or "upper_limit" in changes:
        lower_change = changes.get("lower_limit")
        upper_change = changes.get("upper_limit")
        effective_lower = lower_change.get("new") if isinstance(lower_change, dict) else kri.lower_limit
        effective_upper = upper_change.get("new") if isinstance(upper_change, dict) else kri.upper_limit
        if effective_lower is not None and effective_upper is not None and effective_lower > effective_upper:
            logger.warning(
                "Approval #%s: KRI %s edit would produce inverted limits (lower=%s, upper=%s); auto-rejecting",
                approval_id,
                kri.id,
                effective_lower,
                effective_upper,
            )
            return SideEffectResult.auto_rejected(
                "Approved limit change would produce lower_limit > upper_limit against current KRI state."
            )

    vendor_change_vals: dict | None = None
    has_vendor_change = False
    for field, vals in changes.items():
        if legacy_field_aliases.get(field, field) == "linked_vendor_ids":
            has_vendor_change = True
            vendor_change_vals = vals if isinstance(vals, dict) else {}
            break

    if has_vendor_change:
        requester_user: User | None = None
        if approval.requested_by_id is not None:
            requester_user = (
                await db.execute(
                    select(User)
                    .options(*user_selectinload_options(include_permissions=True))
                    .where(User.id == approval.requested_by_id)
                )
            ).scalar_one_or_none()
        if (
            requester_user is None
            or not requester_user.is_active
            or requester_user.role is None
            or not requester_user.role.is_active
        ):
            logger.warning(
                "Approval #%s: requester %s is missing or inactive; auto-rejecting KRI %s vendor link change",
                approval_id,
                approval.requested_by_id,
                kri.id,
            )
            return SideEffectResult.auto_rejected(
                "Requester is missing or inactive and cannot authorize KRI vendor link changes."
            )
        try:
            async with db.begin_nested():
                requested_vendor_ids, vendor_changes = await apply_kri_vendor_assignment_change(
                    db,
                    kri=kri,
                    current_user=requester_user,
                    requested_vendor_ids=(vendor_change_vals or {}).get("new"),
                    current_vendor_ids=current_vendor_ids,
                )
        except (AuthorizationError, ConflictError, NotFoundError, ValidationError) as exc:
            logger.warning(
                "Approval #%s: KRI %s vendor link change failed apply-time validation (%s); auto-rejecting",
                approval_id,
                kri.id,
                exc.detail,
            )
            return SideEffectResult.auto_rejected(
                f"KRI vendor link change could not be applied ({exc.detail})."
            )
        applied_changes.update(vendor_changes)
        current_vendor_ids = requested_vendor_ids

    for field, vals in changes.items():
        mapped_field = legacy_field_aliases.get(field, field)
        if mapped_field in {"current_value", "linked_vendor_ids"}:
            continue
        if mapped_field not in allowed_fields:
            rejected_fields.append(field)
            continue
        if mapped_field == "reporting_owner_id":
            await validate_active_owner_reference(
                db,
                user_id=vals.get("new"),
                label="Reporting owner",
            )
        if hasattr(kri, mapped_field):
            setattr(kri, mapped_field, vals.get("new"))
            applied_changes[mapped_field] = {
                "old": vals.get("old"),
                "new": vals.get("new"),
            }

    if rejected_fields:
        logger.warning("Approval #%s: Rejected non-whitelisted fields for KRI: %s", approval_id, rejected_fields)

    if value_change is not None:
        try:
            applied_changes.update(
                await record_approved_kri_current_value_edit(
                    db=db,
                    kri=kri,
                    value=value_change.get("new"),
                    old_value=value_change.get("old"),
                    recorded_by=current_user,
                    approval_id=approval_id,
                )
            )
        except ValueError as e:
            logger.error("Failed to record value during approval: %s", str(e))
            raise ValidationError(f"KRI value recording failed: {str(e)}")

    if applied_changes:
        await kri_updated(
            db,
            actor=current_user,
            kri=kri,
            changes=applied_changes,
            description=f"Updated via approval #{approval_id}",
            log_activity_func=activity_logger.log_activity,
        )
    return SideEffectResult.applied()
