"""Administrative changes over existing authorized web projections and lifecycle services."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models import ApprovalScenario, Department, GlobalConfig, RefreshToken, RiskTypeConfig, Role, User
from app.models.plugin import PluginConnection
from app.services._org_chart import acquire_org_chart_lock

from .binding import Bound, Unavailable, dispatch, read_row
from .business import data_for
from .interactive import Invocation
from .material import digest
from .reads import available_reads, check_limits, sanitize
from .records import Target
from .steps import Step

_RISK_THRESHOLD_KEYS = frozenset(
    {
        "critical_risk_min_net_score",
        "high_risk_min_net_score",
        "medium_risk_min_net_score",
    }
)


@dataclass
class Review:
    target: Target
    label: str
    before: dict
    versions: dict = field(default_factory=dict)
    scope: dict = field(default_factory=dict)


CATALOG = {
    "role": ("riskhub.list_roles", Role),
    "risk_type": ("riskhub.list_risk_types", RiskTypeConfig),
    "department": ("riskhub.list_departments_hub", Department),
    "config": ("riskhub.list_all_configs", GlobalConfig),
    "approval_scenario": ("riskhub.list_approval_scenarios", ApprovalScenario),
}
ROSTER = "access.list_access_users"
ACCOUNT = {"access.update_access_user", "users.update_user", "admin.revoke_user_session"}


async def view(db: AsyncSession, context: Invocation, actor: User, target: Target) -> Any:
    op = available_reads().get(target.action)
    if not op:
        raise Unavailable
    check_limits(context, op)
    result = await dispatch(Bound(op, actor, db, context.settings), target.parameters)
    return sanitize(result.payload)


def pick(items: Any, key: str, expected: Any) -> dict:
    if isinstance(items, dict):
        items = [row for group in items.values() if isinstance(group, list) for row in group]
    matches = [row for row in items if isinstance(row, dict) and row.get(key) == expected]
    if len(matches) != 1:
        raise Unavailable
    return matches[0]


def selection(action: str, key: str, value: str | int) -> Target:
    # Private, authenticated receipt locator. No caller-supplied query or path.
    return Target(action, {"selected": key, "value": value})


async def project(db: AsyncSession, context: Invocation, actor: User, target: Target) -> dict:
    params = (
        {}
        if target.action in {ROSTER, "riskhub.list_all_configs", "riskhub.list_approval_scenarios"}
        else {"include_inactive": True}
    )
    items = await view(db, context, actor, Target(target.action, params))
    if target.action == ROSTER and target.parameters["selected"] == "directory":
        indexed = {row["id"]: row for row in items}
        ids = target.parameters["value"]
        if not set(ids).issubset(indexed):
            raise Unavailable
        return {"people": [indexed[key] for key in ids]}
    return pick(items, target.parameters["selected"], target.parameters["value"])


async def account(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    uid = step.parameters["user_id"]
    fields = data_for(step)
    if uid == actor.id or fields.get("manager_id") == actor.id:
        raise Unavailable
    if not actor.department_id and uid == actor.manager_id and "department_id" in fields:
        raise Unavailable
    target = selection(ROSTER, "id", uid)
    await project(db, context, actor, target)
    release = bool(db.info.get("linked_release"))
    if release and db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('riskhub.identity.administration'))"))
    if release and step.operation == "admin.revoke_user_session":
        await db.execute(
            select(User.id)
            .where(User.id.in_(sorted({actor.id, uid})))
            .order_by(User.id)
            .with_for_update(of=User)
        )
    current = (
        await db.execute(select(User.id, User.updated_at, User.token_version, User.role_id).where(User.id == uid))
    ).one_or_none()
    if not current:
        raise Unavailable
    before = await project(db, context, actor, target)
    label = f"{before['name']} · {before['email']}"
    review = Review(target, label, before, versions={"account": [str(x) for x in current]})
    links = list(
        await db.scalars(
            select(PluginConnection.id)
            .where(
                PluginConnection.user_id == uid,
                PluginConnection.revoked_at.is_(None),
                PluginConnection.expires_at > utc_now(),
            )
            .order_by(PluginConnection.id)
        )
    )
    review.versions["links"] = links
    if step.operation in {"users.request_reset", "users.resend", "users.cancel"}:
        from app.models.local_auth import LocalAuthDelivery

        latest = await db.scalar(
            select(LocalAuthDelivery.id)
            .where(LocalAuthDelivery.user_id == uid)
            .order_by(LocalAuthDelivery.created_at.desc())
            .limit(1)
        )
        review.versions["previous_delivery"] = latest
        review.versions["identity"] = await view(db, context, actor, Target("users.status", {"user_id": uid}))
    if step.operation == "admin.revoke_user_session":
        sessions = await view(db, context, actor, Target("admin.get_active_sessions", {}))
        selected = [s for s in sessions if s["user_id"] == uid]
        count = sum(entry["active_sessions"] for entry in selected)
        active = list(
            await db.scalars(
                select(RefreshToken.id)
                .where(
                    RefreshToken.user_id == uid, RefreshToken.revoked_at.is_(None), RefreshToken.expires_at > utc_now()
                )
                .order_by(RefreshToken.id)
            )
        )
        if len(active) != count:
            raise Unavailable
        review.versions["sessions"] = active
        if not links and not count:
            raise Unavailable
        review.scope.update(active_sessions=count, connected_applications=len(links))
    return review


async def configuration(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    verb, kind = step.operation.split(".")[1].split("_", 1)
    listing, model = CATALOG[kind]
    values = data_for(step)
    if kind == "config":
        from .platform import ROTATION_KEYS

        if step.parameters["key"] in ROTATION_KEYS:
            raise Unavailable
    if kind == "role" and step.parameters.get("id") == actor.role_id:
        raise Unavailable
    if kind == "department" and values.get("manager_id") == actor.id:
        raise Unavailable
    if verb == "create":
        label = values.get("display_name") or values["name"]
        return Review(Target(listing, {"new": digest(values)}), label, {})
    key = "key" if "key" in step.parameters else "id"
    target = selection(listing, key, step.parameters[key])
    visible = await project(db, context, actor, target)
    release = bool(db.info.get("linked_release"))
    if release and kind == "department":
        await acquire_org_chart_lock(db)
    if release and kind == "config" and step.parameters["key"] in _RISK_THRESHOLD_KEYS:
        await db.execute(
            select(GlobalConfig.id)
            .where(GlobalConfig.key.in_(_RISK_THRESHOLD_KEYS))
            .order_by(GlobalConfig.key)
            .with_for_update()
        )
        stored = await read_row(db, model, visible["id"], lock=False)
    else:
        stored = await read_row(db, model, visible["id"], lock=release)
    current = await project(db, context, actor, target)
    if kind == "approval_scenario":
        added = set(values.get("approver_roles") or ()) - set(current.get("approver_roles") or ())
        if current["requires_approval"] and values.get("requires_approval") is False:
            # Relaxing independent approval would let the same connection
            # apply a change it could only propose. Keep this on the web.
            raise Unavailable
        if actor.role.name in added:
            raise Unavailable
    label = current.get("display_name") or current["name"]
    scope = {k: v for k, v in current.items() if k.endswith("_count") and type(v) is int}
    review = Review(target, label, current, versions={"row": stored}, scope=scope)
    if kind in {"role", "department"}:
        column = User.role_id if kind == "role" else User.department_id
        review.versions["members"] = list(
            await db.scalars(select(User.id).where(column == visible["id"]).order_by(User.id))
        )
    return review


def display(data: dict, key: str) -> Any:
    value = data.get(key)
    if key == "role_id" and value is not None:
        role = data.get("role") or {}
        return role.get("display_name") or role.get("name")
    if key in {"department_id", "manager_id"} and value is not None:
        return data.get(key.removesuffix("_id") + "_name")
    if key in {"permissions", "effective_permissions", "approver_roles"} and isinstance(value, list):
        return sorted(value)
    return value


def difference(review: Review, after: dict, step: Step) -> dict:
    fields = set(data_for(step))
    if step.operation == "admin.revoke_user_session":
        return {key: {"before": count, "after": 0} for key, count in review.scope.items() if count}
    if "permission_ids" in fields:
        fields.remove("permission_ids")
        fields.add("permissions")
    if step.operation.startswith(("riskhub.delete_", "riskhub.restore_")):
        fields.add("is_active")
    if step.operation in ACCOUNT:
        fields.update(
            {
                "effective_permissions",
                "access_scope",
                "local_suspended",
                "is_active",
                "department_id",
                "manager_id",
                "role_id",
            }
        )
    delta = {}
    for key in sorted(fields):
        value = data_for(step).get(key)
        if key == "reason":
            continue
        old, new = display(review.before, key), display(after, key)
        if value is not None and key.endswith("_id") and not new:
            raise Unavailable
        if key in after and old != new:
            delta[key] = {"before": old, "after": new}
    if not delta:
        raise Unavailable
    if reason := data_for(step).get("reason"):
        delta["reason"] = {"before": None, "after": reason}
    if review.scope:
        delta["affected_scope"] = {"before": None, "after": review.scope}
    return delta


async def invitation(db: AsyncSession, context: Invocation, actor: User, step: Step) -> Review:
    fields = data_for(step)
    if fields.get("manager_id") == actor.id:
        raise Unavailable
    # The invitation service enforces mode, status and the managed default
    # role. Derive the preview from the newly projected user, not defaults.
    await view(db, context, actor, Target(ROSTER, {}))
    return Review(Target(ROSTER, {"new": digest(str(fields["email"]).strip().casefold())}), fields["name"], {})


async def message(
    db: AsyncSession, context: Invocation, actor: User, step: Step, review: Review, current: dict, counts: dict
) -> dict:
    # Delivery is a database outbox effect. Neither the grant nor the
    # encrypted message is ever read by or copied to the adapter.
    send = step.operation != "users.cancel"
    if counts.get("create.local_auth_deliveries", 0) != int(send):
        raise Unavailable
    if not send and not counts.get("update.local_auth_grants", 0):
        prior = review.versions.get("identity", {})
        if prior.get("delivery_status") == "cancelled":
            raise Unavailable
    changes = {}
    if step.operation == "users.invite":
        for key in (
            "name",
            "email",
            "role_id",
            "department_id",
            "manager_id",
            "access_scope",
            "effective_permissions",
            "local_enrollment_state",
        ):
            value = display(current, key)
            if value is not None:
                changes[key] = {"before": None, "after": value}
    else:
        changes["reason"] = {"before": None, "after": data_for(step)["reason"]}
    result = await view(db, context, actor, Target("users.status", {"user_id": current["id"]}))
    state = result.get("delivery_status")
    if state != ("pending" if send else "cancelled"):
        raise Unavailable
    changes["delivery_status"] = {"before": review.versions.get("identity", {}).get("delivery_status"), "after": state}
    return changes
