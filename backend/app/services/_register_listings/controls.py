from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, and_, asc, case, desc, false, func, literal, or_, select, true, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.approval_helpers import control_privileged_approval_requirements
from app.core.datetime_utils import utc_now
from app.core.exceptions import ValidationError
from app.core.permissions import (
    can_read_vendor,
    control_visibility_clause,
    risk_visibility_clause,
    visible_risk_ids,
)
from app.core.security import check_permission
from app.models import ApprovalResourceType, Control, ControlRiskLink, Risk, User, VendorControlLink
from app.models._archivable import archived_clause
from app.models.department import Department
from app.schemas.collection import CollectionGroupRead
from app.schemas.control import (
    ControlFormEnum,
    ControlStatusEnum,
    ControlSummary,
    normalize_control_frequency,
)
from app.schemas.vendor_shared import LinkedVendorRead
from app.services._authorization_capabilities.common import pending_approvals_for_resources
from app.services._collection_contracts import CollectionGroupEntry, build_grouped_collection_page
from app.services._collection_filters import (
    coerce_optional_enum,
    coerce_optional_int,
    coerce_optional_string,
)
from app.services._monitoring_response import build_control_monitoring_fields, load_monitoring_response_context
from app.services._monitoring_status import ControlMonitoringStatus, apply_control_monitoring_status_filter
from app.services.authorization_capabilities import control_capabilities

from .lifecycle import CollectionQuery, RegisterListingPlan, SerializeItems, build_register_listing_plan
from .shared import (
    GROUP_UNCATEGORIZED,
    GROUP_UNLINKED_VENDOR,
    build_facet_options,
    parse_prefixed_group_value,
    resolve_register_lifecycle,
    visible_vendor_link_context,
)

CONTROL_GROUP_UNLINKED_VENDOR = GROUP_UNLINKED_VENDOR
CONTROL_GROUP_UNCATEGORIZED = GROUP_UNCATEGORIZED
CONTROL_GROUP_UNKNOWN_DEPARTMENT = "__unknown_department__"
CONTROL_GROUP_NO_PROCESS = "__no_process__"
CONTROL_GROUP_UNKNOWN_RISK_TYPE = "__unknown_risk_type__"
CONTROL_GROUP_UNKNOWN_RISK = "__unknown_risk__"
CONTROL_SQL_GROUPS = {"category", "department", "process", "risk", "risk_type", "type", "vendor"}


def apply_control_lifecycle(query, lifecycle: str):
    if lifecycle == "active":
        return query.where(archived_clause(Control, archived=False))
    if lifecycle == "archived":
        return query.where(archived_clause(Control, archived=True))
    return query


@dataclass(frozen=True)
class ControlListingCriteria:
    query: CollectionQuery
    filters: dict[str, Any]


async def apply_control_department_scoping(
    db: AsyncSession,
    query,
    current_user: User,
    department_id_filter: int | None,
):
    clause = control_visibility_clause(current_user, department_id=department_id_filter)
    return query.where(clause) if clause is not None else query


def apply_control_process_category_filters(
    query,
    process: str | None,
    category: str | None,
    *,
    risk_visibility,
):
    if not process and not category:
        return query

    query = query.join(Control.risk_links).join(ControlRiskLink.risk)
    query = query.where(risk_visibility if risk_visibility is not None else true())
    if process:
        query = query.where(Risk.process == process)
    if category:
        query = query.where(Risk.category == category)
    return query.distinct()


def group_value(value) -> str:
    return str(getattr(value, "value", value))


def control_group_entries(control: ControlSummary, group_by: str) -> list[CollectionGroupEntry]:
    if group_by == "vendor":
        vendors = control.linked_vendors or []
        if not vendors:
            return [CollectionGroupEntry(CONTROL_GROUP_UNLINKED_VENDOR, CONTROL_GROUP_UNLINKED_VENDOR)]
        return [CollectionGroupEntry(f"vendor:{vendor.id}", vendor.name) for vendor in vendors]
    if group_by == "category":
        value = control.control_form or CONTROL_GROUP_UNCATEGORIZED
        return [CollectionGroupEntry(group_value(value), group_value(value))]
    if group_by == "department":
        value = control.department_name or CONTROL_GROUP_UNKNOWN_DEPARTMENT
        return [CollectionGroupEntry(value, value)]
    if group_by == "process":
        return [CollectionGroupEntry(CONTROL_GROUP_NO_PROCESS, CONTROL_GROUP_NO_PROCESS)]
    if group_by in {"risk_type", "type"}:
        value = control.risk_type or CONTROL_GROUP_UNKNOWN_RISK_TYPE
        return [CollectionGroupEntry(value, value)]
    if group_by == "risk":
        value = control.risk_name or CONTROL_GROUP_UNKNOWN_RISK
        return [
            CollectionGroupEntry(
                value,
                value,
                {
                    "risk_type": control.risk_type or "",
                    "risk_department_name": control.risk_department_name or "",
                    "risk_owner_name": control.risk_owner_name or "",
                },
            )
        ]
    return []


def _selected_facet_value(value: Any) -> set[str]:
    if value is None or value == "":
        return set()
    return {str(getattr(value, "value", value))}


async def _build_control_facets(
    db: AsyncSession,
    *,
    scoped_ids,
    filters: dict[str, Any],
    monitoring_context,
    risk_visibility,
) -> dict[str, list[Any]]:
    """Aggregate permission-scoped Control facets without materializing Controls."""

    facet_keys = ("status", "department", "process", "category", "monitoring_status")
    counts: dict[str, Counter[str]] = {key: Counter() for key in facet_keys}
    catalogs: dict[str, dict[str, tuple[str, dict[str, Any]]]] = {key: {} for key in counts}

    status_value = Control.status
    direct_queries = [
        select(
            literal("status").label("facet_key"),
            func.cast(status_value, String).label("value"),
            func.cast(status_value, String).label("label"),
            func.count(func.distinct(Control.id)).label("count"),
        )
        .select_from(Control)
        .join(scoped_ids, scoped_ids.c.id == Control.id)
        .group_by(status_value),
        select(
            literal("department").label("facet_key"),
            func.cast(Control.department_id, String).label("value"),
            func.coalesce(Department.name, "Unknown department").label("label"),
            func.count(func.distinct(Control.id)).label("count"),
        )
        .select_from(Control)
        .join(scoped_ids, scoped_ids.c.id == Control.id)
        .outerjoin(Department, Department.id == Control.department_id)
        .where(Control.department_id.is_not(None))
        .group_by(Control.department_id, Department.name),
    ]

    for facet_key, risk_column in (("process", Risk.process), ("category", Risk.category)):
        linked_query = (
            select(
                literal(facet_key).label("facet_key"),
                func.cast(risk_column, String).label("value"),
                func.cast(risk_column, String).label("label"),
                func.count(func.distinct(ControlRiskLink.control_id)).label("count"),
            )
            .select_from(ControlRiskLink)
            .join(scoped_ids, scoped_ids.c.id == ControlRiskLink.control_id)
            .join(Risk, Risk.id == ControlRiskLink.risk_id)
            .where(risk_column.is_not(None), risk_column != "")
            .group_by(risk_column)
        )
        if risk_visibility is not None:
            linked_query = linked_query.where(risk_visibility)
        direct_queries.append(linked_query)

    for row in (await db.execute(union_all(*direct_queries))).all():
        value = str(row.value)
        counts[row.facet_key][value] = int(row._mapping["count"] or 0)
        catalogs[row.facet_key][value] = (str(row.label), {})

    monitoring_queries = []
    for monitoring_status in ControlMonitoringStatus:
        matched_ids = apply_control_monitoring_status_filter(
            select(Control.id)
            .select_from(Control)
            .join(scoped_ids, scoped_ids.c.id == Control.id),
            monitoring_status=monitoring_status,
            today=monitoring_context.today,
            execution_stale_days=monitoring_context.control_config.execution_stale_days,
        ).subquery()
        monitoring_queries.append(
            select(
                literal(monitoring_status.value).label("value"),
                func.count().label("count"),
            ).select_from(matched_ids)
        )
    for row in (await db.execute(union_all(*monitoring_queries))).all():
        value = str(row.value)
        counts["monitoring_status"][value] = int(row._mapping["count"] or 0)
        catalogs["monitoring_status"][value] = (value, {})

    catalogs["status"].update({value.value: (value.value, {}) for value in ControlStatusEnum})
    catalogs["monitoring_status"].update({value.value: (value.value, {}) for value in ControlMonitoringStatus})
    selected_by_key = {
        "status": _selected_facet_value(filters.get("status")),
        "department": _selected_facet_value(filters.get("department_id")),
        "process": _selected_facet_value(filters.get("process")),
        "category": _selected_facet_value(filters.get("category")),
        "monitoring_status": _selected_facet_value(filters.get("monitoring_status")),
    }
    return {key: build_facet_options(catalogs[key], counts[key], selected=selected_by_key[key]) for key in counts}


def count_distinct_control_if(condition):
    return func.count(func.distinct(case((condition, Control.id))))


async def visible_control_risk_context(db: AsyncSession, filtered_ids, current_user: User):
    risk_visibility = await risk_visibility_clause(db, current_user)
    query = (
        select(
            ControlRiskLink.control_id.label("control_id"),
            Risk.id.label("risk_id"),
            Risk.name.label("risk_name"),
            Risk.process.label("risk_process"),
            Risk.risk_type.label("risk_type"),
            Department.name.label("risk_department_name"),
            literal("").label("risk_owner_name"),
        )
        .select_from(ControlRiskLink)
        .join(filtered_ids, filtered_ids.c.id == ControlRiskLink.control_id)
        .join(Risk, Risk.id == ControlRiskLink.risk_id)
        .outerjoin(Department, Department.id == Risk.department_id)
    )
    if risk_visibility is not None:
        query = query.where(risk_visibility)
    return query.subquery()


def visible_control_vendor_context(filtered_ids, current_user: User, *, can_read_vendors: bool):
    return visible_vendor_link_context(
        filtered_ids=filtered_ids,
        current_user=current_user,
        can_read_vendors=can_read_vendors,
        link_model=VendorControlLink,
        entity_id_column=VendorControlLink.control_id,
        entity_id_label="control_id",
        vendor_id_column=VendorControlLink.vendor_id,
    )


async def load_control_sql_groups(
    db: AsyncSession,
    filtered_ids,
    group_by: str,
    *,
    current_user: User,
    can_read_vendors: bool,
) -> list[CollectionGroupRead]:
    active_expr = and_(Control.status == ControlStatusEnum.active.value, Control.live())
    highlighted_expr = Control.risk_level >= 4
    meta_expr = None
    risk_context = None
    vendor_context = None

    if group_by == "category":
        value_expr = func.coalesce(Control.control_form, CONTROL_GROUP_UNCATEGORIZED)
        label_expr = value_expr
        from_clause = Control
    elif group_by == "department":
        value_expr = func.coalesce(Department.name, CONTROL_GROUP_UNKNOWN_DEPARTMENT)
        label_expr = value_expr
        from_clause = Control
    elif group_by == "process":
        risk_context = await visible_control_risk_context(db, filtered_ids, current_user)
        value_expr = func.coalesce(func.nullif(risk_context.c.risk_process, ""), CONTROL_GROUP_NO_PROCESS)
        label_expr = value_expr
        from_clause = Control
    elif group_by in {"risk_type", "type"}:
        risk_context = await visible_control_risk_context(db, filtered_ids, current_user)
        value_expr = func.coalesce(func.nullif(risk_context.c.risk_type, ""), CONTROL_GROUP_UNKNOWN_RISK_TYPE)
        label_expr = value_expr
        from_clause = Control
    elif group_by == "risk":
        risk_context = await visible_control_risk_context(db, filtered_ids, current_user)
        value_expr = func.coalesce(func.nullif(risk_context.c.risk_name, ""), CONTROL_GROUP_UNKNOWN_RISK)
        label_expr = value_expr
        meta_expr = {
            "risk_type": func.coalesce(risk_context.c.risk_type, ""),
            "risk_department_name": func.coalesce(risk_context.c.risk_department_name, ""),
            "risk_owner_name": func.coalesce(risk_context.c.risk_owner_name, ""),
        }
        from_clause = Control
    elif group_by == "vendor":
        vendor_context = visible_control_vendor_context(
            filtered_ids,
            current_user,
            can_read_vendors=can_read_vendors,
        )
        value_expr = func.coalesce(
            literal("vendor:") + func.cast(vendor_context.c.vendor_id, String),
            CONTROL_GROUP_UNLINKED_VENDOR,
        )
        label_expr = func.coalesce(vendor_context.c.vendor_name, CONTROL_GROUP_UNLINKED_VENDOR)
        from_clause = Control
    else:
        return []

    selected_columns = [
        value_expr.label("value"),
        label_expr.label("label"),
        func.count(func.distinct(Control.id)).label("count"),
        count_distinct_control_if(active_expr).label("active_count"),
        count_distinct_control_if(highlighted_expr).label("highlighted_count"),
    ]
    if isinstance(meta_expr, dict):
        selected_columns.extend(expr.label(key) for key, expr in meta_expr.items())

    query = select(*selected_columns).select_from(from_clause).join(filtered_ids, filtered_ids.c.id == Control.id)
    if group_by == "department":
        query = query.outerjoin(Department, Department.id == Control.department_id)
    elif risk_context is not None:
        query = query.outerjoin(risk_context, risk_context.c.control_id == Control.id)
    elif vendor_context is not None:
        query = query.outerjoin(vendor_context, vendor_context.c.control_id == Control.id)

    group_columns = [value_expr, label_expr]
    if isinstance(meta_expr, dict):
        group_columns.extend(meta_expr.values())

    groups = []
    for row in (await db.execute(query.group_by(*group_columns).order_by(func.lower(label_expr)))).all():
        meta = {key: getattr(row, key, "") for key in meta_expr} if isinstance(meta_expr, dict) else {}
        groups.append(
            CollectionGroupRead(
                value=str(row.value),
                label=str(row.label),
                count=row._mapping["count"],
                active_count=row.active_count,
                highlighted_count=row.highlighted_count,
                meta=meta,
            )
        )
    return groups


def control_group_filter(group_by: str, group_value: str, *, risk_context=None, vendor_context=None):
    if group_by == "category":
        return func.coalesce(Control.control_form, CONTROL_GROUP_UNCATEGORIZED) == group_value
    if group_by == "department":
        return func.coalesce(Department.name, CONTROL_GROUP_UNKNOWN_DEPARTMENT) == group_value
    if group_by == "process" and risk_context is not None:
        matching = select(risk_context.c.control_id).where(
            func.coalesce(func.nullif(risk_context.c.risk_process, ""), CONTROL_GROUP_NO_PROCESS) == group_value
        )
        if group_value == CONTROL_GROUP_NO_PROCESS:
            visible_values = select(risk_context.c.control_id).where(
                risk_context.c.risk_process.is_not(None),
                risk_context.c.risk_process != "",
            )
            return or_(Control.id.in_(matching), ~Control.id.in_(visible_values))
        return Control.id.in_(matching)
    if group_by in {"risk_type", "type"} and risk_context is not None:
        matching = select(risk_context.c.control_id).where(
            func.coalesce(func.nullif(risk_context.c.risk_type, ""), CONTROL_GROUP_UNKNOWN_RISK_TYPE) == group_value
        )
        if group_value == CONTROL_GROUP_UNKNOWN_RISK_TYPE:
            visible_values = select(risk_context.c.control_id).where(
                risk_context.c.risk_type.is_not(None),
                risk_context.c.risk_type != "",
            )
            return or_(Control.id.in_(matching), ~Control.id.in_(visible_values))
        return Control.id.in_(matching)
    if group_by == "risk" and risk_context is not None:
        matching = select(risk_context.c.control_id).where(
            func.coalesce(func.nullif(risk_context.c.risk_name, ""), CONTROL_GROUP_UNKNOWN_RISK) == group_value
        )
        if group_value == CONTROL_GROUP_UNKNOWN_RISK:
            visible_values = select(risk_context.c.control_id).where(
                risk_context.c.risk_name.is_not(None),
                risk_context.c.risk_name != "",
            )
            return or_(Control.id.in_(matching), ~Control.id.in_(visible_values))
        return Control.id.in_(matching)
    if group_by == "vendor" and group_value.startswith("vendor:"):
        vendor_id = parse_prefixed_group_value(group_value, prefix="vendor")
        if vendor_id is None:
            return false()
        if vendor_context is None:
            return false()
        return Control.id.in_(select(vendor_context.c.control_id).where(vendor_context.c.vendor_id == vendor_id))
    if group_by == "vendor" and group_value == CONTROL_GROUP_UNLINKED_VENDOR and vendor_context is not None:
        return ~Control.id.in_(select(vendor_context.c.control_id))
    return None


def plan_control_listing(
    *,
    db: AsyncSession,
    filtered_ids,
    current_user: User,
    can_read_vendors: bool,
    ordered_query: Any,
    capabilities: dict[str, bool] | None,
    serialize_items: SerializeItems[Control, ControlSummary],
    total: int,
    get_group_entries: Callable[[ControlSummary, str], list[CollectionGroupEntry]],
    facets: dict[str, list[Any]],
) -> RegisterListingPlan[Control, ControlSummary]:
    async def load_sql_groups(group_by: str):
        return await load_control_sql_groups(
            db,
            filtered_ids,
            group_by,
            current_user=current_user,
            can_read_vendors=can_read_vendors,
        )

    async def build_sql_group_filter(group_by: str, group_value: str | None):
        risk_context = (
            await visible_control_risk_context(db, filtered_ids, current_user)
            if group_by in {"process", "risk_type", "type", "risk"}
            else None
        )
        vendor_context = (
            visible_control_vendor_context(filtered_ids, current_user, can_read_vendors=can_read_vendors)
            if group_by == "vendor"
            else None
        )
        return control_group_filter(
            group_by,
            group_value or "",
            risk_context=risk_context,
            vendor_context=vendor_context,
        )

    def build_in_memory_grouped_page(all_items, query):
        return build_grouped_collection_page(
            all_items,
            query,
            get_entries=get_group_entries,
            is_active=lambda control: control.status == ControlStatusEnum.active and not control.is_archived,
            is_highlighted=lambda control: control.risk_level >= 4,
        )

    return build_register_listing_plan(
        ordered_query=ordered_query,
        capabilities=capabilities,
        serialize_items=serialize_items,
        total=total,
        sql_group_keys=CONTROL_SQL_GROUPS,
        load_sql_groups=load_sql_groups,
        build_sql_group_filter=build_sql_group_filter,
        build_in_memory_grouped_page=build_in_memory_grouped_page,
        facets=facets,
    )


async def build_control_listing_plan(
    *,
    db: AsyncSession,
    current_user: User,
    criteria: ControlListingCriteria,
) -> RegisterListingPlan[Control, ControlSummary]:
    filter_values = criteria.filters
    if criteria.query.group_by is not None and criteria.query.group_by not in CONTROL_SQL_GROUPS:
        raise ValidationError("Invalid Control group_by value")
    if criteria.query.group_value is not None and criteria.query.group_by is None:
        raise ValidationError("Control group_value requires group_by")
    department_id = coerce_optional_int("department_id", filter_values.get("department_id"))
    status_value = filter_values.get("status")
    lifecycle, consumed_legacy_archived_status = resolve_register_lifecycle(filter_values)
    status = (
        None
        if consumed_legacy_archived_status
        else coerce_optional_enum(ControlStatusEnum, status_value, "status")
    )
    control_form = coerce_optional_enum(ControlFormEnum, filter_values.get("control_form"), "control_form")
    search = coerce_optional_string("search", filter_values.get("search"))
    process = coerce_optional_string("process", filter_values.get("process"))
    category = coerce_optional_string("category", filter_values.get("category"))
    monitoring_status = coerce_optional_enum(
        ControlMonitoringStatus,
        filter_values.get("monitoring_status"),
        "monitoring_status",
    )

    base_query = select(Control)
    base_query = await apply_control_department_scoping(db, base_query, current_user, department_id)

    base_query = apply_control_lifecycle(base_query, lifecycle)
    if status:
        base_query = base_query.where(Control.status == status.value)

    if control_form is not None:
        base_query = base_query.where(Control.control_form == control_form.value)

    risk_dept = aliased(Department)
    base_query = base_query.outerjoin(Control.department)
    base_query = base_query.outerjoin(Control.risk_links).outerjoin(ControlRiskLink.risk)
    base_query = base_query.outerjoin(risk_dept, Risk.department_id == risk_dept.id)
    linked_risk_visibility = await risk_visibility_clause(db, current_user)

    if search:
        if len(search) > 200:
            raise ValidationError("Search query must be at most 200 characters", status_code=422)
        escaped_search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        search_pattern = f"%{escaped_search}%"
        base_query = base_query.where(
            or_(
                Control.name.ilike(search_pattern, escape="\\"),
                Control.description.ilike(search_pattern, escape="\\"),
                Department.name.ilike(search_pattern, escape="\\"),
                and_(
                    linked_risk_visibility if linked_risk_visibility is not None else true(),
                    or_(
                        Risk.name.ilike(search_pattern, escape="\\"),
                        Risk.description.ilike(search_pattern, escape="\\"),
                        Risk.risk_id_code.ilike(search_pattern, escape="\\"),
                        risk_dept.name.ilike(search_pattern, escape="\\"),
                    ),
                ),
            )
        )

    base_query = base_query.distinct()
    base_query = apply_control_process_category_filters(
        base_query,
        process,
        category,
        risk_visibility=linked_risk_visibility,
    )

    query_options = (
        selectinload(Control.department),
        selectinload(Control.control_owner),
        selectinload(Control.executions),
        selectinload(Control.risk_links)
        .selectinload(ControlRiskLink.risk)
        .options(selectinload(Risk.owner), selectinload(Risk.department)),
        selectinload(Control.vendor_links).selectinload(VendorControlLink.vendor),
    )
    now = utc_now()
    monitoring_context = await load_monitoring_response_context(db, now=now, today=now.date())
    facet_scope_query = await apply_control_department_scoping(
        db,
        select(Control.id),
        current_user,
        department_id,
    )
    facet_scope_query = apply_control_lifecycle(facet_scope_query, lifecycle)
    facets = await _build_control_facets(
        db,
        scoped_ids=facet_scope_query.subquery(),
        filters=(
            {**filter_values, "status": None}
            if consumed_legacy_archived_status
            else filter_values
        ),
        monitoring_context=monitoring_context,
        risk_visibility=linked_risk_visibility,
    )

    filtered_query = base_query
    if monitoring_status is not None:
        filtered_query = apply_control_monitoring_status_filter(
            filtered_query,
            monitoring_status=monitoring_status,
            today=now.date(),
            execution_stale_days=monitoring_context.control_config.execution_stale_days,
        )

    total = (await db.execute(select(func.count()).select_from(filtered_query.subquery()))).scalar() or 0
    can_read_vendors = check_permission(current_user, "vendors", "read")
    collection_capabilities = {
        "can_create": check_permission(current_user, "controls", "write"),
        "can_export": check_permission(current_user, "reports", "read"),
        "can_view_vendor_contexts": can_read_vendors,
    }
    process_group_entries_by_control_id: dict[int, list[CollectionGroupEntry]] = {}
    risk_group_entries_by_control_id: dict[int, list[CollectionGroupEntry]] = {}

    def risk_group_entry(risk: Risk) -> CollectionGroupEntry:
        value = risk.name or CONTROL_GROUP_UNKNOWN_RISK
        return CollectionGroupEntry(
            value,
            value,
            {
                "risk_type": risk.risk_type or "",
                "risk_department_name": risk.department.name if risk.department else "",
                "risk_owner_name": risk.owner.name if risk.owner else "",
            },
        )

    async def serialize_controls(controls: list[Control]) -> list[ControlSummary]:
        control_ids = {control.id for control in controls}
        approvals_by_control = await pending_approvals_for_resources(
            db,
            resource_type=ApprovalResourceType.CONTROL,
            resource_ids=control_ids,
        )
        privileged_requirements = await control_privileged_approval_requirements(db, control_ids)
        candidate_risk_ids = {
            link.risk_id
            for control in controls
            for link in control.risk_links
            if getattr(link, "risk_id", None) is not None
        }
        readable_risk_ids = await visible_risk_ids(db, current_user, candidate_risk_ids)
        items = []
        for control in controls:
            monitoring_fields = build_control_monitoring_fields(control, monitoring_context)
            capabilities = await control_capabilities(
                db,
                current_user=current_user,
                control=control,
                preloaded_approvals=approvals_by_control.get(control.id, []),
                can_read_override=True,
                is_owner_override=control.control_owner_id == current_user.id,
                requires_privileged_approval=privileged_requirements.get(control.id, False),
            )
            visible_linked_risks = [
                link.risk
                for link in control.risk_links
                if getattr(link, "risk", None) is not None and link.risk.id in readable_risk_ids
            ]
            first_risk = visible_linked_risks[0] if visible_linked_risks else None
            process_entries: list[CollectionGroupEntry] = []
            seen_processes: set[str] = set()
            for risk in visible_linked_risks:
                if risk.process and risk.process not in seen_processes:
                    normalized = group_value(risk.process)
                    process_entries.append(CollectionGroupEntry(normalized, normalized))
                    seen_processes.add(risk.process)
            if not process_entries:
                process_entries = [CollectionGroupEntry(CONTROL_GROUP_NO_PROCESS, CONTROL_GROUP_NO_PROCESS)]
            process_group_entries_by_control_id[control.id] = process_entries
            risk_group_entries_by_control_id[control.id] = (
                [risk_group_entry(risk) for risk in visible_linked_risks]
                if visible_linked_risks
                else [CollectionGroupEntry(CONTROL_GROUP_UNKNOWN_RISK, CONTROL_GROUP_UNKNOWN_RISK)]
            )

            items.append(
                ControlSummary(
                    id=control.id,
                    name=control.name,
                    description=control.description,
                    department_id=control.department_id,
                    department_name=control.department.name if control.department else None,
                    frequency=normalize_control_frequency(control.frequency),
                    risk_level=control.risk_level,
                    status=ControlStatusEnum(control.status),
                    is_archived=control.is_archived,
                    control_form=ControlFormEnum(control.control_form),
                    control_owner_name=control.control_owner.name if control.control_owner else None,
                    risk_type=first_risk.risk_type if first_risk else None,
                    risk_id_code=first_risk.risk_id_code if first_risk else None,
                    risk_description=first_risk.description if first_risk else None,
                    risk_name=first_risk.name if first_risk else None,
                    risk_owner_name=first_risk.owner.name if (first_risk and first_risk.owner) else None,
                    risk_department_name=first_risk.department.name if (first_risk and first_risk.department) else None,
                    linked_vendors=[
                        LinkedVendorRead(
                            id=link.vendor.id,
                            name=link.vendor.name,
                            is_archived=link.vendor.is_archived,
                        )
                        for link in getattr(control, "vendor_links", []) or []
                        if getattr(link, "vendor", None) is not None
                        and can_read_vendors
                        and can_read_vendor(link.vendor, current_user)
                    ],
                    capabilities=capabilities,
                    **monitoring_fields,
                )
            )
        return items

    def get_control_group_entries(control: ControlSummary, group_by: str) -> list[CollectionGroupEntry]:
        if group_by == "process":
            return process_group_entries_by_control_id.get(
                control.id,
                [CollectionGroupEntry(CONTROL_GROUP_NO_PROCESS, CONTROL_GROUP_NO_PROCESS)],
            )
        if group_by == "risk":
            return risk_group_entries_by_control_id.get(
                control.id,
                [CollectionGroupEntry(CONTROL_GROUP_UNKNOWN_RISK, CONTROL_GROUP_UNKNOWN_RISK)],
            )
        return control_group_entries(control, group_by)

    sortable_fields = {
        "name": Control.name,
        "status": Control.status,
        "frequency": Control.frequency,
        "risk_level": Control.risk_level,
        "control_form": Control.control_form,
        "department": Department.name,
    }
    sort_field = criteria.query.sort.field if criteria.query.sort else None
    if sort_field is not None and sort_field not in sortable_fields:
        raise ValidationError("Invalid Control sort field")
    sort_column = sortable_fields[sort_field] if sort_field else Control.name
    sort_direction = criteria.query.sort.direction if criteria.query.sort else "asc"
    order_by = desc(sort_column) if sort_direction == "desc" else asc(sort_column)
    id_order = desc(Control.id) if sort_direction == "desc" else asc(Control.id)
    selected_query = filtered_query
    if sort_field == "department":
        # PostgreSQL requires every ORDER BY expression to be projected by a
        # DISTINCT query. ``scalars()`` still yields Control from column zero.
        selected_query = selected_query.add_columns(Department.name.label("_department_sort"))
    ordered_query = selected_query.options(*query_options).order_by(order_by, id_order)
    filtered_ids = filtered_query.with_only_columns(Control.id).order_by(None).subquery()

    return plan_control_listing(
        db=db,
        filtered_ids=filtered_ids,
        current_user=current_user,
        can_read_vendors=can_read_vendors,
        ordered_query=ordered_query,
        capabilities=collection_capabilities,
        serialize_items=serialize_controls,
        total=total,
        get_group_entries=get_control_group_entries,
        facets=facets,
    )
