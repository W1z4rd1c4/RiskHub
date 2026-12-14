"""Visibility helpers for user-owned notification payloads."""

from typing import Any

from sqlalchemy import Boolean, String, and_, cast, false, func, literal, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import FunctionElement

from app.core.permissions import (
    control_visibility_clause,
    get_issue_scope_clause,
    has_permission,
    kri_visibility_clause,
    risk_visibility_clause,
    vendor_visibility_clause,
)
from app.core.sql_uuid import CanonicalUuid4
from app.models import (
    ApprovalRequest,
    Control,
    GovernedMutationProposal,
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
    ASSET_SCENARIO_KEY,
    VENDOR_SCENARIO_KEY,
    IdentityTrim,
    JsonFieldArrayLength,
    JsonFieldArrayText,
    JsonFieldBoolean,
    JsonFieldText,
    JsonFieldType,
    JsonObjectLength,
    JsonType,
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


class _JsonBoundedShape(FunctionElement):
    type = Boolean()
    inherit_cache = True


class _JsonFieldArrayEquals(FunctionElement):
    type = Boolean()
    inherit_cache = True


@compiles(_JsonFieldArrayEquals, "sqlite")
def _compile_json_field_array_equals_sqlite(element, compiler, **kw):
    document, key, expected = [compiler.process(item, **kw) for item in element.clauses]
    return f"(json_extract({document}, '$.' || {key}) = json({expected}))"


@compiles(_JsonFieldArrayEquals, "postgresql")
def _compile_json_field_array_equals_postgresql(element, compiler, **kw):
    document, key, expected = [compiler.process(item, **kw) for item in element.clauses]
    return f"(({document}->({key})) = ({expected})::jsonb)"


@compiles(_JsonBoundedShape, "sqlite")
def _compile_json_bounded_shape_sqlite(element, compiler, **kw):
    (document,) = [compiler.process(value, **kw) for value in element.clauses]
    tree = f"json_tree({document})"
    depth = (
        "((length(fullkey) - length(replace(fullkey, '.', ''))) + "
        "(length(fullkey) - length(replace(fullkey, '[', ''))))"
    )
    return (
        f"((SELECT count(*) FROM {tree}) <= 512 AND "
        f"NOT EXISTS (SELECT 1 FROM {tree} WHERE {depth} > 12) AND "
        f"NOT EXISTS (SELECT 1 FROM {tree} WHERE parent IS NOT NULL "
        "GROUP BY parent HAVING count(*) > 128))"
    )


@compiles(_JsonBoundedShape, "postgresql")
def _compile_json_bounded_shape_postgresql(element, compiler, **kw):
    (document,) = [compiler.process(value, **kw) for value in element.clauses]
    return (
        "(WITH RECURSIVE walk(value, depth) AS ("
        f"SELECT {document}, 0 UNION ALL "
        "SELECT child.value, walk.depth + 1 FROM walk "
        "CROSS JOIN LATERAL jsonb_path_query(walk.value, '$.*') AS child(value) "
        "WHERE walk.depth <= 12 AND jsonb_typeof(walk.value) IN ('object', 'array')"
        ") SELECT count(*) <= 512 AND coalesce(max(depth), 0) <= 12 AND NOT bool_or("
        "CASE jsonb_typeof(value) "
        "WHEN 'array' THEN jsonb_array_length(value) > 128 "
        "WHEN 'object' THEN (SELECT count(*) FROM jsonb_object_keys(value)) > 128 "
        "ELSE false END) FROM walk)"
    )


async def visible_notification_clause(db: AsyncSession, current_user: User) -> ColumnElement[bool]:
    """Build the bounded SQL predicate for notifications visible to the current actor."""
    risk_clause = await risk_visibility_clause(db, current_user)
    control_clause = control_visibility_clause(current_user)
    kri_clause = await kri_visibility_clause(db, current_user)
    vendor_clause = vendor_visibility_clause(current_user)
    issue_clause = (
        await get_issue_scope_clause(db, current_user) if has_permission(current_user, "issues", "read") else false()
    )
    notification_approval_ids = {
        linked_approval_id
        for linked_approval_id in (
            await db.execute(
                select(Notification.resource_id).where(
                    Notification.user_id == current_user.id,
                    func.lower(Notification.resource_type) == "approval",
                    Notification.resource_id.is_not(None),
                )
            )
        ).scalars()
        if linked_approval_id is not None
    }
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
    resource_type = func.lower(Notification.resource_type)

    return and_(
        Notification.user_id == current_user.id,
        or_(
            Notification.resource_type.is_(None),
            Notification.resource_id.is_(None),
            and_(resource_type == "risk", _risk_exists_clause(risk_clause, Notification.resource_id)),
            and_(resource_type == "control", _control_exists_clause(control_clause, Notification.resource_id)),
            and_(resource_type == "kri", _kri_exists_clause(kri_clause, Notification.resource_id)),
            and_(resource_type == "vendor", _vendor_exists_clause(vendor_clause, Notification.resource_id)),
            and_(resource_type == "issue", _issue_exists_clause(issue_clause, Notification.resource_id)),
            and_(resource_type == "questionnaire", _questionnaire_exists_clause(risk_clause, Notification.resource_id)),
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
            ),
        ),
    )


async def can_view_notification_resource(
    db: AsyncSession,
    current_user: User,
    notification: Notification,
) -> bool:
    """Return whether the linked notification payload is still visible to the actor."""
    clause = await visible_notification_clause(db, current_user)
    result = await db.execute(select(Notification.id).where(Notification.id == notification.id, clause))
    return result.scalar_one_or_none() is not None


async def paginate_visible_notifications(
    db: AsyncSession,
    current_user: User,
    *,
    skip: int,
    limit: int,
    unread_only: bool = False,
) -> tuple[list[Notification], int, int]:
    visibility_clause = await visible_notification_clause(db, current_user)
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
    visibility_clause = await visible_notification_clause(db, current_user)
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
            cast(ApprovalRequest.scenario_approver_roles, String).contains(f'"{role_name}"'),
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


def _strict_vendor_proposal_shape_clause() -> ColumnElement[bool]:
    scenario = GovernedMutationProposal.scenario_snapshot
    roles_length = JsonFieldArrayLength(scenario, literal("approver_roles"))
    first_role = JsonFieldArrayText(
        scenario,
        literal("approver_roles"),
        literal(0),
    )
    second_role = JsonFieldArrayText(
        scenario,
        literal("approver_roles"),
        literal(1),
    )
    return and_(
        CanonicalUuid4(GovernedMutationProposal.proposal_id),
        IdentityTrim(GovernedMutationProposal.primary_resource_name) != "",
        JsonType(scenario) == "object",
        JsonObjectLength(scenario) == 3,
        JsonFieldText(scenario, literal("key")) == VENDOR_SCENARIO_KEY,
        JsonFieldBoolean(scenario, literal("requires_approval")) == "true",
        JsonFieldType(scenario, literal("approver_roles")) == "array",
        roles_length.in_((1, 2)),
        first_role.in_(("risk_manager", "cro")),
        or_(roles_length == 1, second_role.in_(("risk_manager", "cro"))),
        or_(roles_length == 1, second_role != first_role),
        _JsonFieldArrayEquals(
            scenario,
            literal("approver_roles"),
            ApprovalRequest.scenario_approver_roles,
        ),
        JsonType(GovernedMutationProposal.base_versions) == "object",
        JsonType(GovernedMutationProposal.before_snapshot) == "object",
        JsonType(GovernedMutationProposal.after_snapshot) == "object",
        JsonType(GovernedMutationProposal.derived_impact_snapshot) == "object",
        JsonType(GovernedMutationProposal.proposed_changes) == "object",
        JsonType(GovernedMutationProposal.impacted_resources_snapshot)
        == "array",
        _JsonBoundedShape(GovernedMutationProposal.scenario_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.base_versions),
        _JsonBoundedShape(GovernedMutationProposal.before_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.after_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.derived_impact_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.proposed_changes),
        _JsonBoundedShape(
            GovernedMutationProposal.impacted_resources_snapshot
        ),
    )


def _strict_asset_proposal_shape_clause() -> ColumnElement[bool]:
    """SQL-side fail-closed envelope checks for correlated notification reads."""
    scenario = GovernedMutationProposal.scenario_snapshot
    roles_length = JsonFieldArrayLength(scenario, literal("approver_roles"))
    first_role = JsonFieldArrayText(
        scenario,
        literal("approver_roles"),
        literal(0),
    )
    second_role = JsonFieldArrayText(
        scenario,
        literal("approver_roles"),
        literal(1),
    )
    return and_(
        CanonicalUuid4(GovernedMutationProposal.proposal_id),
        JsonType(scenario) == "object",
        JsonObjectLength(scenario) == 3,
        JsonFieldText(scenario, literal("key")) == ASSET_SCENARIO_KEY,
        JsonFieldBoolean(scenario, literal("requires_approval")) == "true",
        JsonFieldType(scenario, literal("approver_roles")) == "array",
        roles_length.in_((1, 2)),
        first_role.in_(("risk_manager", "cro")),
        or_(roles_length == 1, second_role.in_(("risk_manager", "cro"))),
        or_(roles_length == 1, second_role != first_role),
        _JsonFieldArrayEquals(
            scenario,
            literal("approver_roles"),
            ApprovalRequest.scenario_approver_roles,
        ),
        JsonType(GovernedMutationProposal.base_versions) == "object",
        JsonType(GovernedMutationProposal.before_snapshot) == "object",
        JsonType(GovernedMutationProposal.after_snapshot) == "object",
        JsonType(GovernedMutationProposal.derived_impact_snapshot) == "object",
        JsonType(GovernedMutationProposal.proposed_changes) == "object",
        JsonType(GovernedMutationProposal.impacted_resources_snapshot) == "array",
        _JsonBoundedShape(GovernedMutationProposal.scenario_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.base_versions),
        _JsonBoundedShape(GovernedMutationProposal.before_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.after_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.derived_impact_snapshot),
        _JsonBoundedShape(GovernedMutationProposal.proposed_changes),
        _JsonBoundedShape(GovernedMutationProposal.impacted_resources_snapshot),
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
