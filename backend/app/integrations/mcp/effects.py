"""Run authorized web operations in isolated savepoints and compare their exact effects."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import event as sql_event
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datetime_utils import utc_now
from app.models import ApprovalRequest, Notification, OutboxEvent, Risk, User
from app.services._auth_session_workflow.authority import lock_session_user
from app.services.plugin_access import attenuate, baseline, constrained_actor
from app.services.risk_levels import risk_score_change_set
from app.services.transaction_boundary import commit_service_boundary

from .binding import Bound, Unavailable, WebResult, dispatch, isolated_unit
from .catalog import Operation
from .interactive import Invocation
from .material import digest, private_reference
from .reads import available_reads, check_limits, sanitize
from .steps import Step, validate


@dataclass
class Changes:
    counts: Counter[str] = field(default_factory=Counter)
    recipients: set[int] = field(default_factory=set)
    routing: set[str] = field(default_factory=set)
    audits: list[tuple[str, dict]] = field(default_factory=list)

    def capture(self, session, flush_context, instances) -> None:
        for action, rows in [("create", session.new), ("update", session.dirty), ("remove", session.deleted)]:
            for row in rows:
                if action == "update" and not session.is_modified(row, include_collections=False):
                    continue
                self.counts[f"{action}.{row.__tablename__}"] += 1
                if isinstance(row, Notification) and row.user_id:
                    self.recipients.add(row.user_id)
                if isinstance(row, OutboxEvent):
                    self.routing.add(row.event_type)
                if isinstance(row, ApprovalRequest):
                    if row.primary_approver_id:
                        self.recipients.add(row.primary_approver_id)
                    if row.scenario_key:
                        self.routing.add(row.scenario_key)
                    self.routing.update(row.scenario_approver_roles or ())


@dataclass(frozen=True)
class Target:
    action: str
    parameters: dict

    def locator(self) -> dict:
        return {"action": self.action, "parameters": self.parameters}


@dataclass
class Outcome:
    preview: dict
    version: str
    target: dict
    result: dict
    audits: list[tuple[str, dict]]

    def seal(self) -> str:
        return digest([self.preview, self.version, self.target])


def target_for(step: Step) -> Target:
    if step.operation == "risks.update_risk":
        return Target("risks.get_risk", step.parameters)
    if step.operation == "approvals.create_approval_request":
        if not isinstance(step.values, dict) or step.values.get("resource_type") != "risk":
            raise Unavailable
        return Target("risks.get_risk", {"risk_id": step.values["resource_id"]})
    if step.operation.startswith("approvals."):
        return Target("approvals.get_approval_request", step.parameters)
    raise Unavailable


async def subject(db: AsyncSession, context: Invocation) -> User:
    account = await lock_session_user(db, user_id=context.actor.id)
    if not account:
        raise Unavailable
    reduced = attenuate(context.link.baseline, baseline(account, context.policy.blocked))
    actor = constrained_actor(account, reduced)
    if not actor:
        raise Unavailable
    return actor


async def inspect_target(db: AsyncSession, context: Invocation, actor: User, target: Target) -> dict:
    op = available_reads().get(target.action)
    if not op:
        raise Unavailable
    check_limits(context, op)
    response = await dispatch(Bound(op, actor, db, context.settings), target.parameters)
    if not isinstance(response.payload, dict):
        raise Unavailable
    return sanitize(response.payload)


async def verify_visibility(db: AsyncSession, context: Invocation, locator: dict) -> dict:
    async with isolated_unit(db) as reader:
        actor = await subject(reader, context)
        return await inspect_target(reader, context, actor, Target(**locator))


async def snapshot(
    db: AsyncSession, context: Invocation, actor: User, target: Target, step: Step
) -> tuple[dict, dict, str]:
    # Prove visibility first, then lock and re-read. Internal versions are
    # fingerprint inputs, never a source of additional model-visible fields.
    await verify_visibility(db, context, target.locator())
    scores = {}
    if target.action == "risks.get_risk":
        risk = await db.scalar(
            select(Risk)
            .where(Risk.id == target.parameters["risk_id"])
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if not risk:
            raise Unavailable
        if step.operation == "risks.update_risk" and isinstance(step.values, dict):
            try:
                scores = risk_score_change_set(risk, step.values)
            except (TypeError, ValueError) as exc:
                raise Unavailable from exc
        version = digest(jsonable_encoder(risk.updated_at))
    else:
        # Select plain locked columns. Reloading an approval with populate_existing
        # can expire the requester's role on the same ORM identity as this actor.
        request = (
            (
                await db.execute(
                    select(ApprovalRequest.__table__)
                    .where(ApprovalRequest.id == target.parameters["approval_id"])
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if not request:
            raise Unavailable
        if step.operation in {"approvals.approve_request", "approvals.reject_request"} and (
            request["requested_by_id"] == actor.id
        ):
            raise Unavailable
        resource_version = None
        if request["resource_type"].value == "risk":
            record = (
                (await db.execute(select(Risk.__table__).where(Risk.id == request["resource_id"]).with_for_update()))
                .mappings()
                .one_or_none()
            )
            # Some adapters store timestamps at second precision. Equal
            # timestamps alone cannot prove that the underlying target is unchanged.
            resource_version = dict(record) if record is not None else None
        version = digest(jsonable_encoder([dict(request), resource_version]))
    before = await inspect_target(db, context, actor, target)
    return before, scores, digest([version, before])


def _decision(step: Step, web: WebResult) -> str:
    status = web.payload.get("status") if isinstance(web.payload, dict) else None
    if status == "pending_privileged":
        return "escalated"
    if (
        web.status == 202
        or status == "approval_required"
        or (status == "pending" and step.operation.startswith("approvals."))
    ):
        return "pending"
    if step.operation.startswith("approvals."):
        if status not in {"approved", "cancelled", "rejected", "expired"}:
            raise Unavailable
        return status
    return "applied"


def _routine(step: Step, before: dict, outcome: str) -> bool:
    if step.operation != "risks.update_risk" or before.get("is_priority") or outcome != "applied":
        return False
    values = step.values
    if not isinstance(values, dict) or len(values) != 1 or not values.keys() <= {"description", "name"}:
        return False
    key = next(iter(values))
    old, new = before.get(key), values[key]
    if not isinstance(old, str) or not isinstance(new, str) or old == new:
        return False
    # Limit the no-extra-confirmation path to a small local text correction.
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    old_end, new_end = len(old), len(new)
    while min(old_end, new_end) > start and old[old_end - 1] == new[new_end - 1]:
        old_end -= 1
        new_end -= 1
    # Do not treat replacing an entire word, a number, punctuation, an
    # identifier or a value with invisible characters as a spelling fix.
    if not (old[start:old_end] + new[start:new_end]).isalpha():
        return False
    if max(old_end - start, new_end - start) > 2:
        return False
    prefix = re.search(r"[^\W\d_]+$", old[:start])
    suffix = re.match(r"[^\W\d_]+", old[old_end:])
    return len(prefix[0] if prefix else "") + len(suffix[0] if suffix else "") >= 3


def _viewer_label(context: Invocation, actor: User, key: str, value: Any, source: dict) -> Any:
    """Use only names the web response has already authorized for this person."""
    if isinstance(value, dict):
        return {
            k: _viewer_label(context, actor, k if k not in {"old", "new", "before", "after"} else key, v, value)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_viewer_label(context, actor, key.removesuffix("s"), v, source) for v in value]
    if type(value) is not int or (key != "id" and not key.endswith("_id")):
        return value
    field = key.removesuffix("_id")
    item = source.get(field)
    if isinstance(item, dict) and item.get("id") == value and item.get("name"):
        return item["name"]
    if source.get(key) == value and source.get(field + "_name"):
        return source[field + "_name"]
    if key in {"owner_id", "user_id", "requested_by_id", "resolved_by_id"} and value == actor.id:
        return actor.name
    return private_reference(context.settings, context.link.id + ":" + field, value)


def _recipient(context: Invocation, actor: User, key: int, records: tuple[dict, dict]) -> str:
    if key == actor.id:
        return actor.name
    for data in records:
        for attribute in ("requested_by", "resolved_by", "owner", "primary_approver"):
            person = data.get(attribute)
            if isinstance(person, dict) and person.get("id") == key and person.get("name"):
                return str(person["name"])
            if data.get(attribute + "_id") == key and data.get(attribute + "_name"):
                return str(data[attribute + "_name"])
    return private_reference(context.settings, context.link.id, key)


def summarize(
    op: Operation,
    step: Step,
    before: dict,
    scores: dict,
    web: WebResult,
    effects: Changes,
    actor: User,
    context: Invocation,
) -> dict:
    state = _decision(step, web)
    after = web.payload if isinstance(web.payload, dict) else {}
    values = step.values if isinstance(step.values, dict) else {}
    changed = {key: {"before": before.get(key), "after": value} for key, value in values.items()}
    if op.key == "risks.update_risk":
        if not values or all(before.get(key) == value for key, value in values.items()):
            raise Unavailable
        if state == "applied":
            changed = {
                key: {"before": before.get(key), "after": after.get(key, value)} for key, value in values.items()
            }
        for key, pair in scores.items():
            changed[key] = {"before": pair["old"], "after": pair["new"]}
    if op.module == "approvals":
        changed["status"] = {
            "before": before.get("status") if "approval_id" in step.parameters else None,
            "after": after.get("status"),
        }
    if op.key == "approvals.create_approval_request":
        changed.pop("resource_id", None)
    for key, pair in changed.items():
        pair["before"] = _viewer_label(context, actor, key, pair["before"], before)
        pair["after"] = _viewer_label(context, actor, key, pair["after"], after)
    proposal = None
    if op.module == "approvals" and op.key != "approvals.create_approval_request":
        proposal = _viewer_label(
            context,
            actor,
            "proposal",
            {
                "action": before.get("action_type"),
                "reason": before.get("reason"),
                "requested_by": before.get("requested_by_name"),
                "changes": before.get("pending_changes") or before.get("governed_mutation"),
            },
            before,
        )
    label = before.get("name") or before.get("resource_name") or before.get("risk_id_code") or op.key
    return {
        "operation": op.key,
        "target": label,
        "code": before.get("risk_id_code"),
        "changes": changed,
        "outcome": state,
        "confirmation_required": not (
            _routine(step, before, state)
            and not effects.recipients
            and not effects.routing
            and set(effects.counts) <= {"create.activity_logs", "update.risks"}
        ),
        "depends_on": step.depends_on,
        "effects": dict(sorted(effects.counts.items())),
        "recipients": [_recipient(context, actor, key, (before, after)) for key in sorted(effects.recipients)],
        "routing": sorted(effects.routing),
        "requires_privileged_approval": bool(
            after.get("requires_privileged_approval")
            or (after.get("capabilities") or {}).get("requires_privileged_resolution")
            or state == "escalated"
        ),
        "proposal": proposal,
    }


async def evaluate(db: AsyncSession, context: Invocation, step: Step, *, expected: str | None = None) -> Outcome:
    op = validate(step)
    check_limits(context, op)
    observed = Changes()
    async with isolated_unit(db, release=expected is not None) as unit:
        actor = await subject(unit, context)
        target = target_for(step)
        before, scores, version = await snapshot(unit, context, actor, target, step)
        unit.info["deferred_audits"] = observed.audits
        sql_event.listen(unit.sync_session, "before_flush", observed.capture)
        result = await dispatch(Bound(op, actor, unit, context.settings), step.parameters, step.values)
        await unit.flush()
        preview = summarize(op, step, before, scores, result, observed, actor, context)
        receipt = {"outcome": preview["outcome"]}
        if isinstance(result.payload, dict):
            approval = result.payload.get("id" if op.module == "approvals" else "approval_id")
            if type(approval) is int:
                receipt["approval_id"] = approval
        # Names can coincide. Bind the actual identities independently of display labels.
        version = digest([version, sorted(observed.recipients)])
        outcome = Outcome(preview, version, target.locator(), receipt, observed.audits)
        if expected is None:
            await unit.rollback()
        elif expected != outcome.seal() or utc_now().timestamp() >= context.access_expires:
            raise Unavailable
        else:
            # Release the savepoint only. The caller still owns the atomic
            # business effect, receipt, audit, and request proof transaction.
            await commit_service_boundary(unit, boundary="plugin.release_step")
            if utc_now().timestamp() >= context.access_expires:
                raise Unavailable
        return outcome
