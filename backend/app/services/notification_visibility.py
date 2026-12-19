"""Visibility helpers for user-owned notification payloads."""

from typing import Any

from sqlalchemy import String, and_, cast, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.datetime_utils import utc_now
from app.core.permissions import (
    control_visibility_clause,
    get_issue_scope_clause,
    has_permission,
    kri_visibility_clause,
    risk_visibility_clause,
    vendor_visibility_clause,
)
from app.models import (
    ApprovalRequest,
    Control,
    Issue,
    KeyRiskIndicator,
    Notification,
    Risk,
    RiskQuestionnaire,
    User,
)
from app.models.approval_request import ApprovalResourceType
from app.models.vendor import Vendor
from app.services._approval_queue import (
    live_threat_resolver_approval_ids,
    live_vendor_resolver_approval_ids,
    valid_threat_approvals,
    valid_vendor_approvals,
)
from app.services._governed_mutations import (
    any_governed_mutation_proposal_exists_clause,
    live_asset_resolver_approval_ids,
    valid_asset_approval_ids,
    valid_extended_process_approval_ids,
)
from app.services.approval_scenario_policy import (
    approval_privilege_tier,
    governed_process_requester_clause,
    process_approval_resolver_clause,
)


def _escape_like_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _json_role_contains(role_name: str) -> ColumnElement[bool]:
    escaped = _escape_like_literal(f'"{role_name}"')
    return cast(ApprovalRequest.scenario_approver_roles, String).like(f"%{escaped}%", escape="\\")


async def visible_notification_clause(
    db: AsyncSession,
    current_user: User,
    *,
    unread_only: bool = False,
) -> ColumnElement[bool]:
    """Build the bounded SQL predicate for notifications visible to the current actor."""
    now = utc_now()
    not_expired_clause = or_(Notification.expires_at.is_(None), Notification.expires_at > now)

    risk_clause = await risk_visibility_clause(db, current_user)
    control_clause = control_visibility_clause(current_user)
    kri_clause = await kri_visibility_clause(db, current_user)
    vendor_clause = vendor_visibility_clause(current_user)
    issue_clause = (
        await get_issue_scope_clause(db, current_user) if has_permission(current_user, "issues", "read") else false()
    )
    approval_scan_query = select(Notification.resource_id).where(
        Notification.user_id == current_user.id,
        func.lower(Notification.resource_type) == "approval",
        Notification.resource_id.is_not(None),
        not_expired_clause,
    )
    if unread_only:
        approval_scan_query = approval_scan_query.where(Notification.is_read.is_(False))
    notification_approval_ids = {
        linked_approval_id
        for linked_approval_id in (await db.execute(approval_scan_query)).scalars()
        if linked_approval_id is not None
    }
    if notification_approval_ids:
        valid_extended_ids = await valid_extended_process_approval_ids(
            db,
            approval_ids=notification_approval_ids,
        )
        valid_asset_ids = await valid_asset_approval_ids(
            db,
            approval_ids=notification_approval_ids,
        )
        live_asset_resolver_ids = (
            await live_asset_resolver_approval_ids(
                db,
                current_user=current_user,
                approval_ids=notification_approval_ids,
            )
        ) & valid_asset_ids
        valid_vendor_proposals = await valid_vendor_approvals(
            db,
            approval_ids=notification_approval_ids,
        )
        live_vendor_resolver_ids = await live_vendor_resolver_approval_ids(
            db,
            current_user=current_user,
            proposals=valid_vendor_proposals,
        )
        valid_threat_proposals = await valid_threat_approvals(
            db,
            approval_ids=notification_approval_ids,
        )
        live_threat_resolver_ids = await live_threat_resolver_approval_ids(
            db,
            current_user=current_user,
            proposals=valid_threat_proposals,
        )
    else:
        valid_extended_ids = frozenset()
        valid_asset_ids = frozenset()
        live_asset_resolver_ids = frozenset()
        valid_vendor_proposals = {}
        live_vendor_resolver_ids = frozenset()
        valid_threat_proposals = {}
        live_threat_resolver_ids = frozenset()
    resource_type = func.lower(Notification.resource_type)

    resource_clauses: list[ColumnElement[bool]] = [
        Notification.resource_type.is_(None),
        Notification.resource_id.is_(None),
        and_(resource_type == "risk", _risk_exists_clause(risk_clause, Notification.resource_id)),
        and_(resource_type == "control", _control_exists_clause(control_clause, Notification.resource_id)),
        and_(resource_type == "kri", _kri_exists_clause(kri_clause, Notification.resource_id)),
        and_(resource_type == "vendor", _vendor_exists_clause(vendor_clause, Notification.resource_id)),
        and_(resource_type == "issue", _issue_exists_clause(issue_clause, Notification.resource_id)),
        and_(resource_type == "questionnaire", _questionnaire_exists_clause(risk_clause, Notification.resource_id)),
    ]
    if notification_approval_ids:
        resource_clauses.append(
            and_(
                resource_type == "approval",
                _approval_exists_clause(
                    current_user,
                    risk_clause=risk_clause,
                    control_clause=control_clause,
                    kri_clause=kri_clause,
                    resource_id=Notification.resource_id,
                    valid_extended_approval_ids=valid_extended_ids,
                    valid_asset_approval_ids=valid_asset_ids,
                    live_asset_resolver_ids=live_asset_resolver_ids,
                    valid_vendor_approval_ids=frozenset(valid_vendor_proposals),
                    live_vendor_resolver_ids=live_vendor_resolver_ids,
                    valid_threat_approval_ids=frozenset(valid_threat_proposals),
                    live_threat_resolver_ids=live_threat_resolver_ids,
                ),
            )
        )

    return and_(
        Notification.user_id == current_user.id,
        not_expired_clause,
        or_(*resource_clauses),
    )


async def paginate_visible_notifications(
    db: AsyncSession,
    current_user: User,
    *,
    skip: int,
    limit: int,
    unread_only: bool = False,
) -> tuple[list[Notification], int, int]:
    visibility_clause = await visible_notification_clause(db, current_user, unread_only=unread_only)
    aggregate_query = (
        select(
            func.count(),
            func.count().filter(Notification.is_read.is_(False)),
        )
        .select_from(Notification)
        .where(visibility_clause)
    )
    if unread_only:
        aggregate_query = aggregate_query.where(Notification.is_read.is_(False))
    total, unread_count = (await db.execute(aggregate_query)).one()

    page_query = (
        select(Notification)
        .where(visibility_clause)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset(skip)
        .limit(limit)
    )
    if unread_only:
        page_query = page_query.where(Notification.is_read.is_(False))

    notifications = list((await db.execute(page_query)).scalars().all())
    return notifications, total, unread_count


async def count_visible_unread_notifications(db: AsyncSession, current_user: User) -> int:
    visibility_clause = await visible_notification_clause(db, current_user, unread_only=True)
    result = await db.execute(
        select(func.count()).select_from(Notification).where(visibility_clause, Notification.is_read.is_(False))
    )
    return result.scalar() or 0


def _risk_exists_clause(
    visibility_clause: ColumnElement[bool] | None,
    resource_id: Any,
) -> ColumnElement[bool]:
    query = select(Risk.id).where(Risk.id == resource_id)
    if visibility_clause is not None:
        query = query.where(visibility_clause)
    return query.exists()


def _control_exists_clause(
    visibility_clause: ColumnElement[bool] | None,
    resource_id: Any,
) -> ColumnElement[bool]:
    query = select(Control.id).where(Control.id == resource_id)
    if visibility_clause is not None:
        query = query.where(visibility_clause)
    return query.exists()


def _kri_exists_clause(
    visibility_clause: ColumnElement[bool] | None,
    resource_id: Any,
) -> ColumnElement[bool]:
    query = (
        select(KeyRiskIndicator.id)
        .join(Risk, Risk.id == KeyRiskIndicator.risk_id)
        .where(KeyRiskIndicator.id == resource_id)
    )
    if visibility_clause is not None:
        query = query.where(visibility_clause)
    return query.exists()


def _vendor_exists_clause(
    visibility_clause: ColumnElement[bool] | None,
    resource_id: Any,
) -> ColumnElement[bool]:
    query = select(Vendor.id).where(Vendor.id == resource_id)
    if visibility_clause is not None:
        query = query.where(visibility_clause)
    return query.exists()


def _issue_exists_clause(
    visibility_clause: ColumnElement[bool] | None,
    resource_id: Any,
) -> ColumnElement[bool]:
    query = select(Issue.id).where(Issue.id == resource_id)
    if visibility_clause is not None:
        query = query.where(visibility_clause)
    return query.exists()


def _questionnaire_exists_clause(
    risk_visibility_clause_value: ColumnElement[bool] | None,
    resource_id: Any,
) -> ColumnElement[bool]:
    query = (
        select(RiskQuestionnaire.id)
        .join(Risk, Risk.id == RiskQuestionnaire.risk_id)
        .where(RiskQuestionnaire.id == resource_id)
    )
    if risk_visibility_clause_value is not None:
        query = query.where(risk_visibility_clause_value)
    return query.exists()


def _approval_exists_clause(
    current_user: User,
    *,
    risk_clause: ColumnElement[bool] | None,
    control_clause: ColumnElement[bool] | None,
    kri_clause: ColumnElement[bool] | None,
    resource_id: Any,
    valid_extended_approval_ids: frozenset[int],
    valid_asset_approval_ids: frozenset[int],
    live_asset_resolver_ids: frozenset[int],
    valid_vendor_approval_ids: frozenset[int],
    live_vendor_resolver_ids: frozenset[int],
    valid_threat_approval_ids: frozenset[int],
    live_threat_resolver_ids: frozenset[int],
) -> ColumnElement[bool]:
    any_proposal = any_governed_mutation_proposal_exists_clause()
    direct_clauses: list[ColumnElement[bool]] = [
        or_(
            and_(
                ~any_proposal,
                ApprovalRequest.requested_by_id == current_user.id,
            ),
            governed_process_requester_clause(
                current_user.id,
                valid_extended_approval_ids,
            ),
            and_(
                ApprovalRequest.id.in_(tuple(valid_asset_approval_ids))
                if valid_asset_approval_ids
                else false(),
                or_(
                    ApprovalRequest.requested_by_id == current_user.id,
                    ApprovalRequest.id.in_(tuple(live_asset_resolver_ids))
                    if live_asset_resolver_ids
                    else false(),
                ),
            ),
            and_(
                ApprovalRequest.id.in_(tuple(valid_vendor_approval_ids))
                if valid_vendor_approval_ids
                else false(),
                or_(
                    ApprovalRequest.requested_by_id == current_user.id,
                    ApprovalRequest.id.in_(tuple(live_vendor_resolver_ids))
                    if live_vendor_resolver_ids
                    else false(),
                ),
            ),
            and_(
                ApprovalRequest.id.in_(tuple(valid_threat_approval_ids))
                if valid_threat_approval_ids
                else false(),
                or_(
                    ApprovalRequest.requested_by_id == current_user.id,
                    ApprovalRequest.id.in_(tuple(live_threat_resolver_ids))
                    if live_threat_resolver_ids
                    else false(),
                ),
            ),
        ),
        process_approval_resolver_clause(
            current_user,
            valid_extended_approval_ids,
        ),
        and_(
            ~any_proposal,
            ApprovalRequest.primary_approver_id == current_user.id,
        ),
    ]
    if approval_privilege_tier(current_user).is_privileged:
        direct_clauses.append(
            and_(
                ~any_proposal,
                true(),
            )
        )

    role_name = getattr(getattr(current_user, "role", None), "name", None)
    scenario_clause: ColumnElement[bool] = false()
    if role_name:
        scenario_clause = and_(
            ~any_proposal,
            ApprovalRequest.scenario_approver_roles.is_not(None),
            _json_role_contains(str(role_name)),
            _approval_resource_visibility_clause(
                risk_clause=risk_clause,
                control_clause=control_clause,
                kri_clause=kri_clause,
            ),
        )

    return (
        select(ApprovalRequest.id)
        .where(
            ApprovalRequest.id == resource_id,
            or_(*direct_clauses, scenario_clause),
        )
        .exists()
    )


def _approval_resource_visibility_clause(
    *,
    risk_clause: ColumnElement[bool] | None,
    control_clause: ColumnElement[bool] | None,
    kri_clause: ColumnElement[bool] | None,
) -> ColumnElement[bool]:
    return or_(
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.RISK,
            _risk_exists_clause(risk_clause, ApprovalRequest.resource_id),
        ),
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.CONTROL,
            _control_exists_clause(control_clause, ApprovalRequest.resource_id),
        ),
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.KRI,
            _kri_exists_clause(kri_clause, ApprovalRequest.resource_id),
        ),
    )
