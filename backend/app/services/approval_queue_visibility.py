"""Approval queue visibility helpers."""

from __future__ import annotations

from sqlalchemy import String, and_, cast, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement, Select

from app.core.permissions import control_visibility_clause, kri_visibility_clause, risk_visibility_clause
from app.models import (
    ApprovalRequest,
    ApprovalResourceType,
    ApprovalStatus,
    Control,
    GovernedMutationProposal,
    KeyRiskIndicator,
    Process,
    Risk,
    User,
)
from app.services._approval_queue import (
    live_threat_resolver_approval_ids,
    live_vendor_resolver_approval_ids,
    valid_threat_approvals,
    valid_vendor_approvals,
)
from app.services._governed_mutations import (
    THREAT_EDIT_KIND,
    any_governed_mutation_proposal_exists_clause,
    is_vendor_governed_kind,
    live_asset_resolver_approval_ids,
    valid_asset_approvals,
    valid_extended_process_approval_ids,
)
from app.services.approval_scenario_policy import (
    approval_privilege_tier,
    approval_resource_type_filter_clause,
    governed_process_approval_exists_clause,
    governed_process_requester_clause,
    process_approval_resolver_clause,
    process_approval_visibility_clause,
)

PENDING_APPROVAL_STATUSES = (ApprovalStatus.PENDING, ApprovalStatus.PENDING_PRIVILEGED)


def _json_role_contains(role_name: str):
    return cast(ApprovalRequest.scenario_approver_roles, String).contains(f'"{role_name}"')


def _scenario_role_match_clause(current_user: User):
    clauses = []
    role_name = getattr(getattr(current_user, "role", None), "name", None)
    if role_name:
        clauses.append(_json_role_contains(str(role_name)))
    clauses.append(and_(_json_role_contains("risk_owner"), ApprovalRequest.primary_approver_id == current_user.id))
    return or_(*clauses) if clauses else false()


async def _approval_resource_visibility_clause(db: AsyncSession, current_user: User):
    risk_query = select(Risk.id)
    risk_clause = await risk_visibility_clause(db, current_user)
    if risk_clause is not None:
        risk_query = risk_query.where(risk_clause)

    control_query = select(Control.id)
    control_clause = control_visibility_clause(current_user)
    if control_clause is not None:
        control_query = control_query.where(control_clause)

    kri_query = select(KeyRiskIndicator.id).join(Risk)
    kri_clause = await kri_visibility_clause(db, current_user)
    if kri_clause is not None:
        kri_query = kri_query.where(kri_clause)

    process_query = select(Process.id)
    process_clause = process_approval_visibility_clause(current_user)
    if process_clause is not None:
        process_query = process_query.where(process_clause)

    return or_(
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.RISK,
            ApprovalRequest.resource_id.in_(risk_query),
        ),
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.CONTROL,
            ApprovalRequest.resource_id.in_(control_query),
        ),
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.KRI,
            ApprovalRequest.resource_id.in_(kri_query),
        ),
        and_(
            ApprovalRequest.resource_type == ApprovalResourceType.PROCESS,
            ApprovalRequest.resource_id.in_(process_query),
        ),
    )


async def _probe_pending_approval_kinds(db: AsyncSession) -> list[tuple[str | None, str | None]]:
    """Return distinct ``(primary_resource_type, mutation_kind)`` pairs for pending approvals.

    An empty list means no pending approvals exist at all.
    A ``(None, None)`` pair indicates at least one legacy (non-governed) pending approval.
    """
    rows = (
        await db.execute(
            select(
                GovernedMutationProposal.primary_resource_type,
                GovernedMutationProposal.mutation_kind,
            )
            .select_from(ApprovalRequest)
            .outerjoin(
                GovernedMutationProposal,
                GovernedMutationProposal.approval_request_id == ApprovalRequest.id,
            )
            .where(ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES))
            .group_by(
                GovernedMutationProposal.primary_resource_type,
                GovernedMutationProposal.mutation_kind,
            )
        )
    ).all()
    return [(row[0], row[1]) for row in rows]


async def _build_visible_pending_approvals_query(
    db: AsyncSession,
    *,
    current_user: User,
    resource_type: ApprovalResourceType | None = None,
    include_requester: bool = True,
    pending_kinds: list[tuple[str | None, str | None]] | None = None,
) -> Select[ApprovalRequest]:
    resolved_kinds = pending_kinds if pending_kinds is not None else await _probe_pending_approval_kinds(db)
    if not resolved_kinds:
        return (
            select(ApprovalRequest)
            .where(false())
            .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
        )

    has_process_proposals = any(rt == "process" for rt, _ in resolved_kinds)
    has_asset_proposals = any(rt == "asset" for rt, _ in resolved_kinds)
    has_vendor_proposals = any(kind is not None and is_vendor_governed_kind(kind) for _, kind in resolved_kinds)
    has_threat_proposals = any(kind == THREAT_EDIT_KIND for _, kind in resolved_kinds)
    has_legacy_pending = any(rt is None and kind is None for rt, kind in resolved_kinds)

    valid_extended_ids = (
        await valid_extended_process_approval_ids(
            db,
            approval_statuses=PENDING_APPROVAL_STATUSES,
        )
        if has_process_proposals
        else frozenset()
    )
    valid_asset_proposals = (
        await valid_asset_approvals(
            db,
            approval_statuses=PENDING_APPROVAL_STATUSES,
        )
        if has_asset_proposals
        else {}
    )
    valid_asset_ids = frozenset(valid_asset_proposals)
    valid_vendor_proposals = (
        await valid_vendor_approvals(
            db,
            approval_statuses=PENDING_APPROVAL_STATUSES,
        )
        if has_vendor_proposals
        else {}
    )
    valid_vendor_ids = frozenset(valid_vendor_proposals)
    valid_threat_proposals = (
        await valid_threat_approvals(
            db,
            approval_statuses=PENDING_APPROVAL_STATUSES,
        )
        if has_threat_proposals
        else {}
    )
    valid_threat_ids = frozenset(valid_threat_proposals)
    asset_governed = ApprovalRequest.id.in_(tuple(valid_asset_ids)) if valid_asset_ids else false()
    live_asset_resolver_ids = (
        await live_asset_resolver_approval_ids(
            db,
            current_user=current_user,
            proposals=valid_asset_proposals,
        )
        if valid_asset_proposals
        else frozenset()
    )
    asset_resolver = ApprovalRequest.id.in_(tuple(live_asset_resolver_ids)) if live_asset_resolver_ids else false()
    vendor_governed = ApprovalRequest.id.in_(tuple(valid_vendor_ids)) if valid_vendor_ids else false()
    vendor_requester = and_(
        vendor_governed,
        ApprovalRequest.requested_by_id == current_user.id,
    )
    live_vendor_resolver_ids = (
        await live_vendor_resolver_approval_ids(
            db,
            current_user=current_user,
            proposals=valid_vendor_proposals,
        )
        if valid_vendor_proposals
        else frozenset()
    )
    vendor_resolver = ApprovalRequest.id.in_(tuple(live_vendor_resolver_ids)) if live_vendor_resolver_ids else false()
    threat_governed = ApprovalRequest.id.in_(tuple(valid_threat_ids)) if valid_threat_ids else false()
    threat_requester = and_(
        threat_governed,
        ApprovalRequest.requested_by_id == current_user.id,
    )
    live_threat_resolver_ids = (
        await live_threat_resolver_approval_ids(
            db,
            current_user=current_user,
            proposals=valid_threat_proposals,
        )
        if valid_threat_proposals
        else frozenset()
    )
    threat_resolver = ApprovalRequest.id.in_(tuple(live_threat_resolver_ids)) if live_threat_resolver_ids else false()
    governed_process = governed_process_approval_exists_clause(valid_extended_ids)
    any_proposal = any_governed_mutation_proposal_exists_clause()

    legacy_visibility: ColumnElement[bool]
    if not has_legacy_pending:
        legacy_visibility = false()
    elif include_requester and approval_privilege_tier(current_user).is_privileged:
        legacy_visibility = true()
    else:
        legacy_candidate_clauses = [
            and_(
                ApprovalRequest.primary_approver_id == current_user.id,
                ApprovalRequest.status == ApprovalStatus.PENDING,
                ApprovalRequest.requested_by_id != current_user.id,
            ),
            and_(
                ApprovalRequest.status == ApprovalStatus.PENDING,
                ApprovalRequest.requested_by_id != current_user.id,
                ApprovalRequest.scenario_approver_roles.is_not(None),
                _scenario_role_match_clause(current_user),
                await _approval_resource_visibility_clause(db, current_user),
            ),
        ]
        legacy_visibility = or_(*legacy_candidate_clauses)

    candidate_clauses = [
        and_(
            governed_process,
            ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES),
            process_approval_resolver_clause(current_user, valid_extended_ids),
        ),
        and_(
            ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES),
            asset_resolver,
        ),
        and_(
            ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES),
            vendor_resolver,
        ),
        and_(
            ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES),
            threat_resolver,
        ),
        and_(
            ~any_proposal,
            ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES),
            legacy_visibility,
        ),
    ]
    if include_requester:
        candidate_clauses.append(
            and_(
                ApprovalRequest.status.in_(PENDING_APPROVAL_STATUSES),
                or_(
                    and_(
                        ~any_proposal,
                        ApprovalRequest.requested_by_id == current_user.id,
                    ),
                    governed_process_requester_clause(current_user.id, valid_extended_ids),
                    and_(asset_governed, ApprovalRequest.requested_by_id == current_user.id),
                    vendor_requester,
                    threat_requester,
                ),
            )
        )

    query = select(ApprovalRequest).where(or_(*candidate_clauses))
    if resource_type is not None:
        query = query.where(
            or_(
                approval_resource_type_filter_clause(resource_type, valid_extended_ids),
                and_(true() if resource_type == ApprovalResourceType.ASSET else false(), asset_governed),
                and_(true() if resource_type == ApprovalResourceType.VENDOR else false(), vendor_governed),
                and_(true() if resource_type == ApprovalResourceType.THREAT else false(), threat_governed),
            )
        )
    return query.order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())


async def build_visible_pending_approvals_query(
    db: AsyncSession,
    *,
    current_user: User,
    resource_type: ApprovalResourceType | None = None,
    include_requester: bool = True,
) -> Select[ApprovalRequest]:
    """Build the canonical pending-approval visibility query before pagination."""
    return await _build_visible_pending_approvals_query(
        db,
        current_user=current_user,
        resource_type=resource_type,
        include_requester=include_requester,
    )


async def count_visible_pending_approvals_for_user(
    db: AsyncSession,
    *,
    current_user: User,
) -> int:
    """Count non-privileged pending approvals visible to requester, primary, or scenario approver."""
    pending_kinds = await _probe_pending_approval_kinds(db)
    if not pending_kinds:
        return 0
    query = await _build_visible_pending_approvals_query(
        db,
        current_user=current_user,
        pending_kinds=pending_kinds,
    )
    return (await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))).scalar() or 0
