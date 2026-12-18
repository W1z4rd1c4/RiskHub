"""Preserve governed reassignment and the separate platform mapping authority."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Department, OrphanedItem, User

from .binding import Unavailable, read_row
from .interactive import Invocation
from .managed import ROSTER, Review, pick, view
from .material import private_reference
from .reads import check_limits
from .records import RESOURCES, Target, rows
from .registers import DEPARTMENTS
from .steps import Step, change_actions

REPAIR = "admin.fix_orphan_mappings"
RESOLVE = "orphaned_items.resolve_orphan"
SCAN = "orphaned_items.scan_orphaned_items"
ACTIONS = {REPAIR, RESOLVE, SCAN}
DETAIL = "orphaned_items.get_orphan_detail"
PENDING = Target("orphaned_items.list_orphaned_items", {})
PICKER = {
    "process": "users.lookup_process_owners",
    "asset": "users.lookup_asset_owners",
    "threat": "users.lookup_threat_stewards",
    "vendor": "users.lookup_vendor_owners",
}


def restricted(context: Invocation, kind: str) -> None:
    resource = RESOURCES.get(kind)
    if not resource:
        raise Unavailable
    op = change_actions().get(f"{resource.module}.update_{kind}")
    if not op:
        raise Unavailable
    check_limits(context, op)


async def _candidate(db: AsyncSession, context: Invocation, actor: User, kind: str, uid: int, *, admin: bool) -> dict:
    name = await db.scalar(select(User.name).where(User.id == uid, User.is_active.is_(True)))
    if not name or uid == actor.id:
        raise Unavailable
    if admin:
        source = Target(ROSTER, {})
    elif kind in PICKER:
        source = Target(PICKER[kind], {"q": name, "limit": 100})
    else:
        source = Target("users.lookup_users", {"ids": [uid]})
    candidate = pick(rows(await view(db, context, actor, source)), "id", uid)
    if not candidate.get("is_active", True):
        raise Unavailable
    return candidate


async def _row(db: AsyncSession, context: Invocation, actor: User, fields: dict, *, admin: bool) -> tuple[dict, dict]:
    # Pre-dispatch reads stay unlocked so the dispatched orphan resolution
    # service owns the canonical Wave 4A lock order (identity -> Department ->
    # Process/Asset/Vendor/Threat -> OrphanedItem, or sorted OrphanedItem batch).
    orphan = await read_row(db, OrphanedItem, fields["orphan_id"], lock=False)
    kind = orphan["item_type"]
    restricted(context, kind)
    if orphan["status"] != "pending" or (admin and kind not in {"risk", "control", "kri"}):
        raise Unavailable
    entity = RESOURCES[kind]
    version = {"orphan": orphan, "record": await read_row(db, entity.model, orphan["item_id"], lock=False)}
    proposed = {"item_type": kind}
    if admin:
        # Mapping diagnostics never imply permission to open a business record.
        proposed["reference"] = private_reference(context.settings, context.link.id + ":orphan", orphan["id"])
    if orphan.get("responsibility_role"):
        proposed["responsibility_role"] = orphan["responsibility_role"]
    department = fields.get("department_id")
    if uid := fields.get("new_owner_id"):
        chosen = await _candidate(db, context, actor, kind, uid, admin=admin)
        version["candidate"] = chosen
        proposed["new_owner"] = chosen["name"] + " · " + chosen["email"]
        if kind in {"risk", "control"}:
            department = department or chosen.get("department_id")
    if department:
        name = await db.scalar(
            select(Department.name).where(Department.id == department, Department.is_active.is_(True))
        )
        if not name:
            raise Unavailable
        if entity.module in DEPARTMENTS:
            choices = await view(db, context, actor, Target(DEPARTMENTS[entity.module], {"q": name, "limit": 100}))
            selected = pick(rows(choices), "id", department)
        else:
            selected = await view(db, context, actor, RESOURCES["department"].target(department))
        proposed["department"] = selected["name"]
        version["department"] = selected
    if risk := fields.get("target_risk_id"):
        check_limits(context, change_actions()["risks.update_risk"])
        version["risk"] = await read_row(db, RESOURCES["risk"].model, risk, lock=False)
        if admin:
            proposed["target_risk"] = private_reference(context.settings, context.link.id + ":risk", risk)
        else:
            record = await view(db, context, actor, RESOURCES["risk"].target(risk))
            proposed["target_risk"] = record["name"]
    return version, proposed


async def prepare(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    if step.operation == SCAN:
        db.info["preview_job"] = not db.info["linked_release"]
        target = Target("orphaned_items.get_orphan_stats", {})
        before = await view(db, context, actor, target)
        pending = await view(db, context, actor, PENDING)
        for kind in ("risk", "control"):
            restricted(context, kind)
        return Review(target, "Uncategorised", before, {"previous": sorted(p["id"] for p in pending)})
    if not isinstance(step.values, dict):
        raise Unavailable
    if step.operation == REPAIR:
        target = Target("admin.get_orphan_stats", {})
        before = await view(db, context, actor, target)
        raw_resolutions = step.values["resolutions"]
        if step.values.get("dry_run") or len(raw_resolutions) > 25:
            # The entire plan operation is already a validation-only preview.
            raise Unavailable
        resolutions = sorted(raw_resolutions, key=lambda r: r["orphan_id"])
        if len({r["orphan_id"] for r in resolutions}) != len(resolutions):
            raise Unavailable
        pairs = [await _row(db, context, actor, r, admin=True) for r in resolutions]
        return Review(target, "Mapping", before, {"rows": [v for v, _ in pairs]}, {"mappings": [p for _, p in pairs]})
    target = Target(DETAIL, step.parameters)
    detail = await view(db, context, actor, target)
    version, changes = await _row(db, context, actor, step.parameters | step.values, admin=False)
    if detail["id"] != version["orphan"]["id"] or detail["status"] != "pending":
        raise Unavailable
    if step.values.get("request_reason"):
        changes["request_reason"] = step.values["request_reason"]
    return Review(target, detail["item_name"], detail, version, changes)


async def changes(
    db: AsyncSession,
    context: Invocation,
    actor: User,
    step: Step,
    review: Review,
    current: dict,
    response: dict,
    pending: bool,
) -> dict:
    if step.operation == SCAN:
        prior = set(review.versions["previous"])
        added = sorted(
            (p for p in await view(db, context, actor, PENDING) if p["id"] not in prior),
            key=lambda p: (p["item_type"], p["item_id"]),
        )
        if len(added) != response["flagged"]:
            raise Unavailable
        review.versions["items"] = [[r["item_type"], r["item_id"]] for r in added]
        return {
            "flagged": {"before": None, "after": [r["item_name"] for r in added]},
            "total_count": {"before": review.before["total_count"], "after": current["total_count"]},
        }
    if step.operation == REPAIR:
        if response["dry_run"] or response["resolved_count"] != len(review.scope["mappings"]):
            raise Unavailable
        ordered_results = sorted(response["results"], key=lambda item: item["orphan_id"])
        for item, stored in zip(ordered_results, review.versions["rows"], strict=True):
            if item["orphan_id"] != stored["orphan"]["id"] or not item["applied"]:
                raise Unavailable
            if (await read_row(db, OrphanedItem, item["orphan_id"], lock=False))["status"] != "resolved":
                raise Unavailable
    elif current["status"] != ("pending" if pending else "resolved"):
        raise Unavailable
    before = {"new_owner": review.before.get("previous_owner_name"), "department": review.before.get("department_name")}
    return {key: {"before": before.get(key), "after": value} for key, value in review.scope.items()}
