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
from app.models import ApprovalRequest, Notification, OutboxEvent, Risk, RiskQuestionnaire, User
from app.models.plugin import PluginEvent
from app.schemas.admin import LogConfig
from app.services.notification_visibility import visible_notification_clause
from app.services.plugin_access import attenuate, baseline, constrained_actor
from app.services.risk_levels import risk_score_change_set
from app.services.transaction_boundary import commit_service_boundary

from . import business, directory, installation, managed, native, personal, platform, registers, responsibilities
from .authority import load_session_user, verify_actor_for_commit
from .binding import Bound, DeferredInvalidation, Unavailable, WebResult, dispatch, isolated_unit, read_row
from .catalog import Operation
from .interactive import Invocation
from .material import digest, private_reference
from .reads import available_reads, check_limits, sanitize
from .records import DETAILS, RESOURCES, Target
from .steps import MANAGEMENT, Step, change_actions, validate

# Only single-record core mutations whose services never acquire Wave 4A
# advisory locks or higher-rank parent locks may pre-lock their primary row on
# release. All register, link, and approval mutations defer locking to the
# dispatched service's canonical lock hierarchy.
_LOCK_PRIMARY_ON_RELEASE = frozenset(
    {
        "risks.update_risk",
        "risks.delete_risk",
        "risks.restore_risk",
        "risk_questionnaires.send_questionnaire_for_risk",
        "controls.update_control",
        "controls.delete_control",
        "controls.restore_control",
        "controls.log_execution",
        "executions.create_execution",
        "issues.update_issue",
        "issues.assign_issue",
        "issues.close_issue",
        "issues.start_remediation",
        "issues.update_remediation_progress",
        "issues.request_exception",
        "issues.approve_exception",
        "issues.revoke_exception",
        "kris.record_kri_value",
        "kris.correct_history_entry",
        "kris.delete_kri",
        "kris.restore_kri",
        "risk_questionnaires.update_questionnaire_draft",
        "risk_questionnaires.open_questionnaire",
        "risk_questionnaires.submit_questionnaire",
        "risk_questionnaires.create_questionnaire_clarification",
        "risk_questionnaires.respond_to_questionnaire_clarification",
    }
)


@dataclass
class Changes:
    counts: Counter[str] = field(default_factory=Counter)
    delivery_terms: set[tuple[str, str, float]] = field(default_factory=set)
    questionnaires: dict[int, int] = field(default_factory=dict)
    recipients: set[int] = field(default_factory=set)
    routing: set[str] = field(default_factory=set)
    audits: list[tuple[str, dict]] = field(default_factory=list)

    def capture(self, session, flush_context, instances) -> None:
        for action, rows in [("create", session.new), ("update", session.dirty), ("remove", session.deleted)]:
            for row in rows:
                if action == "update" and not session.is_modified(row, include_collections=False):
                    continue
                self.counts[f"{action}.{row.__tablename__}"] += 1
                if isinstance(row, PluginEvent) and action == "create" and "linked_surface" in session.info:
                    row.surface = session.info["linked_surface"]
                    row.connection = row.connection or session.info["acting_link"]
                if isinstance(row, RiskQuestionnaire) and action == "create":
                    self.questionnaires[row.risk_id] = row.assigned_to_user_id
                    self.delivery_terms.add(
                        (row.template_key, row.template_version, (row.due_at - row.sent_at).total_seconds() / 86400)
                    )
                    self.recipients.add(row.assigned_to_user_id)
                if isinstance(row, Notification) and row.user_id and action == "create":
                    self.recipients.add(row.user_id)
                if isinstance(row, OutboxEvent):
                    self.routing.add(row.event_type)
                    for key in ("owner_user_id", "requested_by_id", "assigned_to_user_id", "recipient_id"):
                        recipient = (row.payload or {}).get(key)
                        if type(recipient) is int:
                            self.recipients.add(recipient)
                if isinstance(row, ApprovalRequest):
                    if row.primary_approver_id:
                        self.recipients.add(row.primary_approver_id)
                    if row.scenario_key:
                        self.routing.add(row.scenario_key)
                    self.routing.update(row.scenario_approver_roles or ())


@dataclass
class Outcome:
    preview: dict
    version: str
    target: dict
    result: dict
    audits: list[tuple[str, dict]]

    rotation: LogConfig | None = None
    prior_rotation: dict[str, int] | None = None
    invalidations: tuple[DeferredInvalidation, ...] = ()

    def seal(self) -> str:
        return digest([self.preview, self.version, self.target])


async def read_resource(db: AsyncSession, target: Target, *, lock: bool = False) -> dict:
    entity = DETAILS.get(target.action)
    if not entity:
        raise Unavailable
    return await read_row(db, entity.model, target.parameters[entity.identifier], lock=lock)


async def subject(db: AsyncSession, context: Invocation, *, project: bool = False) -> User:
    account = await load_session_user(db, user_id=context.actor.id)
    if not account:
        raise Unavailable
    reduced = attenuate(context.link.baseline, baseline(account, context.policy.blocked))
    actor = constrained_actor(account, reduced, project=project)
    if not actor:
        raise Unavailable
    return actor


async def _preview_inbox_selection(db: AsyncSession, actor: User, target: Target) -> dict:
    key = target.parameters.get("notification_id")
    visible = await visible_notification_clause(db, actor)
    stmt = select(Notification).where(visible)
    if key is None:
        stmt = stmt.where(Notification.is_read.is_(False))
    else:
        stmt = stmt.where(Notification.id == key)
    items = list(await db.scalars(stmt.order_by(Notification.id).execution_options(populate_existing=True)))
    if key is not None and not items:
        raise Unavailable
    selected = [
        (item.id, item.type.value, item.title, item.created_at, item.resource_type, item.resource_id, item.is_read)
        for item in items
    ]
    if key is not None:
        return {"title": items[0].title, "is_read": items[0].is_read, "selected": jsonable_encoder(selected)}
    db.info["reviewed_inbox"] = {row.id for row in items}
    return {"selected": jsonable_encoder(selected), "unread_count": len(items)}


async def inspect_target(db: AsyncSession, context: Invocation, actor: User, target: Target) -> dict:
    op = available_reads().get(target.action)
    if not op:
        raise Unavailable
    check_limits(context, op)
    if op.key == installation.CONNECTIONS and target.parameters.get("selected") == "connection":
        return await installation.connection(db, context, actor, target)
    if "selected" in target.parameters:
        return await managed.project(db, context, actor, target)
    if op.key == personal.INBOX:
        if db.info.get("linked_release"):
            return await personal.selection(db, actor, target)
        return await _preview_inbox_selection(db, actor, target)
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
    # Prove visibility first, then capture pre-state. Only single-record core
    # operations lock on release; previews and Wave 4A governed/register/link
    # operations never take pre-dispatch row locks here.
    if target.action in personal.TARGETS:
        current = await inspect_target(db, context, actor, target)
        return current, {}, digest(current)
    if target.action == business.NEW:
        return {}, {}, digest(target.locator())
    await verify_visibility(db, context, target.locator())
    lock_primary = bool(db.info.get("linked_release")) and step.operation in _LOCK_PRIMARY_ON_RELEASE
    scores = {}
    if target.action == "risks.get_risk":
        risk_stmt = select(Risk).where(Risk.id == target.parameters["risk_id"])
        if lock_primary:
            risk_stmt = risk_stmt.with_for_update()
        risk = await db.scalar(risk_stmt.execution_options(populate_existing=True))
        if not risk:
            raise Unavailable
        if step.operation == "risks.update_risk" and isinstance(step.values, dict):
            try:
                scores = risk_score_change_set(risk, step.values)
            except (TypeError, ValueError) as exc:
                raise Unavailable from exc
        version = digest(jsonable_encoder(risk.updated_at))
    elif target.action == "approvals.get_approval_request":
        # Select plain columns without locking so governed approval dispatch
        # retains canonical name/envelope/impact/department/resource lock order.
        request = (
            (
                await db.execute(
                    select(ApprovalRequest.__table__).where(ApprovalRequest.id == target.parameters["approval_id"])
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
        resource = RESOURCES.get(request["resource_type"].value)
        if resource and request["resource_id"] is not None:
            # Equal timestamps alone cannot establish that the target is unchanged.
            resource_version = await read_row(db, resource.model, request["resource_id"], lock=False)
        version = digest(jsonable_encoder([dict(request), resource_version]))
    else:
        version = digest(await read_resource(db, target, lock=lock_primary))
    before = await inspect_target(db, context, actor, target)
    if step.operation == "approvals.approve_request":
        # The approval itself is authorized by the web queue. Also apply
        # integration restrictions on the mutation the decision would make.
        check_approval_limits(context, before.get("resource_type"), before.get("action_type"))
        if governed := before.get("governed_mutation"):
            registers.check_governed(context, governed)
        if before.get("resource_type") == "kri":
            pending = before.get("pending_changes") or {}
            if "history_entry_id" in pending:
                check_limits(context, change_actions()["kris.correct_history_entry"])
                check_limits(context, available_reads()["kris.get_kri_history"])
            if "period_end" in pending and "current_value" in pending:
                check_limits(context, change_actions()["kris.record_kri_value"])
    return before, scores, digest([version, before])


def check_approval_limits(context: Invocation, kind: str | None, verb: str | None) -> None:
    resource = RESOURCES.get(kind or "")
    action = {"edit": "update", "delete": "delete", "create": "create"}.get(verb or "")
    if verb == "delete" and resource and resource.module in registers.REGISTER_MODULES:
        action = "archive"
    if resource is None or not action:
        raise Unavailable
    op = change_actions().get(f"{resource.module}.{action}_{kind}")
    if not op:
        raise Unavailable
    check_limits(context, op)


def _decision(step: Step, web: WebResult) -> str:
    status = web.payload.get("status") if isinstance(web.payload, dict) else None
    if status == "pending_privileged" and step.operation.startswith("approvals."):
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
    if step.operation in {personal.READ, personal.UNREAD, "preferences.update_preferences"}:
        return outcome == "applied"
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
    field = field.removesuffix("_user")
    item = source.get(field)
    if source.get(key) == value and isinstance(item, dict) and item.get("name"):
        return item["name"]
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
        for attribute in ("requested_by", "resolved_by", "owner", "owner_user", "assigned_to_user", "primary_approver"):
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
    versions: dict,
    related: list[str],
) -> dict:
    state = _decision(step, web)
    after = web.payload if isinstance(web.payload, dict) else {}
    values = step.values if isinstance(step.values, dict) else {}
    changed = business.describe_changes(step, before, after, state, versions)
    if op.key == "risks.update_risk":
        if not values or all(before.get(key) == value for key, value in values.items()):
            raise Unavailable
        for key, pair in scores.items():
            changed[key] = {"before": pair["old"], "after": pair["new"]}
    if effects.delivery_terms:
        # The questionnaire service sets a deadline relative to the actual
        # send time. Bind the exact interval and template rather than a clock tick.
        if len(effects.delivery_terms) != 1:
            raise Unavailable
        template, revision, interval = next(iter(effects.delivery_terms))
        changed.pop("due_at", None)
        changed["due_days_after_sending"] = {"before": None, "after": interval}
        changed["template"] = {"before": None, "after": f"{template} · {revision}"}
    for impact in versions.get("related_classification", ()):
        changed.setdefault("related_classification", {"before": [], "after": []})
        for side in ("before", "after"):
            changed["related_classification"][side].append({"name": impact["name"], **impact[side]})
    if related:
        removing = op.method == "DELETE"
        changed["related_records"] = {"before": related if removing else None, "after": None if removing else related}
    for key, pair in changed.items():
        pair["before"] = _viewer_label(context, actor, key, pair["before"], before)
        pair["after"] = _viewer_label(context, actor, key, pair["after"], after)
    proposal = None
    if "proposal" in versions:
        proposal = _viewer_label(context, actor, "proposal", versions["proposal"], {})
    if op.module == "approvals" and op.key != "approvals.create_approval_request":
        proposal = _viewer_label(
            context,
            actor,
            "proposal",
            {
                "action": before.get("action_type"),
                "reason": before.get("reason"),
                "requested_by": before.get("requested_by_name"),
                "changes": before.get("governed_mutation") or before.get("pending_changes"),
            },
            before,
        )
    label = business.title(step, before, after)
    if versions.get("child_label"):
        label = f"{label} · {versions['child_label']}"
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
            and set(effects.counts) <= {"create.activity_logs", "update.risks", "update.users", "update.notifications"}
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
        # Resolving a proposal refreshes the requester and can expire ORM
        # relationships on the same user. Keep the checked context independent
        # of that refresh without holding a pre-dispatch FOR UPDATE on User.
        actor = await subject(unit, context, project=op.module == "approvals")
        if op.key in MANAGEMENT:
            unit.info["deferred_audits"] = observed.audits
            sql_event.listen(unit.sync_session, "before_flush", observed.capture)
            outcome = await administrative(unit, context, actor, step, op, observed)
            return await finish(unit, context, outcome, expected, operation=op.key)
        target = business.business_target(step)
        before, scores, version = await snapshot(unit, context, actor, target, step)
        if op.key == "approvals.create_approval_request":
            fields = business.data_for(step)
            check_approval_limits(context, fields.get("resource_type"), fields.get("action_type", "delete"))
        additional, versions = await business.related_targets(unit, step, before)
        if op.module in registers.REGISTER_MODULES:
            await registers.inspect_inputs(unit, context, actor, step, versions)
        if "measurement" in versions:
            # Even a pending correction must not disclose a historical value
            # through a preview if the history projection is unavailable.
            period = versions["measurement"]["period_end"]
            history = await inspect_target(
                unit,
                context,
                actor,
                Target(
                    "kris.get_kri_history",
                    {
                        "kri_id": step.parameters["kri_id"],
                        "from_date": period,
                        "to_date": period,
                    },
                ),
            )
            visible = next((x for x in history["items"] if x["id"] == step.parameters["entry_id"]), None)
            if not visible:
                raise Unavailable
            versions["measurement"] = visible
        labels = []
        classifications = []
        for item in additional:
            await verify_visibility(unit, context, item.locator())
            record = await read_resource(unit, item, lock=False)
            projected = await inspect_target(unit, context, actor, item)
            label = DETAILS[item.action].title(projected)
            if not label:
                raise Unavailable
            if item.action in {"vendors.get_vendor", "assets.get_asset", "processes.get_process"}:
                classifications.append((item, label, registers.classification(projected)))
            if item.action == "vendors.get_vendor" and op.module == "kris":
                versions.setdefault("vendor_labels", {})[item.parameters["vendor_id"]] = label
            else:
                labels.append(label)
            versions.setdefault("linked", []).append(record)
        unit.info["deferred_audits"] = observed.audits
        sql_event.listen(unit.sync_session, "before_flush", observed.capture)
        result = await dispatch(Bound(op, actor, unit, context.settings), step.parameters, step.values)
        await unit.flush()
        if op.key == personal.ALL and unit.info.get("updated_inbox") != unit.info.get("reviewed_inbox"):
            raise Unavailable
        payload = result.payload if isinstance(result.payload, dict) else {}
        # A service may still have the former relationship in its identity
        # map after reassignment. Project the saved state as a fresh web read.
        if op.module == "issues" and "remediation_plan" in payload:
            projected = await verify_visibility(unit, context, RESOURCES["issue"].target(payload.get("id")).locator())
            result = WebResult(result.status, projected, result.media_type)
            payload = projected
        if op.module in registers.REGISTER_MODULES or op.key in registers.GOVERNED.values():
            if _decision(step, result) == "pending":
                proposal = await verify_visibility(
                    unit,
                    context,
                    Target("approvals.get_approval_request", {"approval_id": payload["approval_id"]}).locator(),
                )
                if governed := proposal.get("governed_mutation"):
                    registers.check_governed(context, governed)
                versions["proposal"] = registers.protected_projection(proposal)
            else:
                saved = business.result_target(step, target, payload, "applied")
                current = await verify_visibility(unit, context, saved.locator())
                versions["classification"] = registers.classification(current)
                for item, name, prior in classifications:
                    current = await verify_visibility(unit, context, item.locator())
                    resulting = registers.classification(current)
                    changed_keys = sorted(key for key in resulting if prior.get(key) != resulting[key])
                    if changed_keys:
                        versions.setdefault("related_classification", []).append(
                            {
                                "name": name,
                                "before": {key: prior.get(key) for key in changed_keys},
                                "after": {key: resulting[key] for key in changed_keys},
                            }
                        )
        targets = []
        if op.key == business.BATCH:
            if (
                not observed.questionnaires
                or len(observed.questionnaires) > 100
                or payload.get("errors")
                or payload.get("skipped_no_owner")
                or payload.get("skipped_open_exists")
                or payload.get("created_count") != len(observed.questionnaires)
            ):
                raise Unavailable
            for key, recipient in sorted(observed.questionnaires.items()):
                selected = RESOURCES["risk"].target(key)
                current = await inspect_target(unit, context, actor, selected)
                if current.get("owner_id") != recipient or not current.get("owner"):
                    raise Unavailable
                labels.append(f"{current['risk_id_code']} · {current['name']} → {current['owner']['name']}")
                targets.append(selected.locator())
        preview = summarize(op, step, before, scores, result, observed, actor, context, versions, labels)
        if not targets:
            targets.append(business.result_target(step, target, payload, preview["outcome"]).locator())
        receipt = {"outcome": preview["outcome"], "targets": targets}
        if op.key == business.BATCH:
            receipt["created_count"] = len(targets)
        if isinstance(result.payload, dict):
            approval = result.payload.get("id" if op.module == "approvals" else "approval_id")
            if type(approval) is int:
                receipt["approval_id"] = approval
        # Names can coincide. Bind the actual identities independently of display labels.
        version = digest([version, versions, sorted(observed.recipients), sorted(observed.questionnaires.items())])
        outcome = Outcome(
            preview,
            version,
            target.locator(),
            receipt,
            observed.audits,
            invalidations=tuple(unit.info.get("deferred_invalidations", ())),
        )
        return await finish(unit, context, outcome, expected, operation=op.key)


async def finish(
    unit: AsyncSession,
    context: Invocation,
    outcome: Outcome,
    expected: str | None,
    *,
    operation: str = "",
) -> Outcome:
    if expected is None:
        await unit.rollback()
    elif expected != outcome.seal() or utc_now().timestamp() >= context.access_expires:
        raise Unavailable
    else:
        await verify_actor_for_commit(
            unit,
            settings=context.settings,
            policy=context.policy,
            registration=context.registration,
            user_id=context.actor.id,
            connection_id=context.link.id,
            generation=context.link.generation,
            expected_baseline=context.link.baseline,
            terminal=operation in installation.TERMINAL,
        )
        # Release the savepoint only. The caller still owns the atomic
        # business effect, receipt, audit, and request proof transaction.
        await commit_service_boundary(unit, boundary="plugin.release_step")
        if utc_now().timestamp() >= context.access_expires:
            raise Unavailable
    return outcome


async def administrative(
    unit: AsyncSession, context: Invocation, actor: User, step: Step, op: Operation, observed: Changes
) -> Outcome:
    if op.key in installation.ACTIONS:
        unit.info.update(linked_surface=context.surface, acting_link=context.link.id)
        review = await installation.prepare(unit, context, actor, step)
    elif op.key in responsibilities.ACTIONS:
        review = await responsibilities.prepare(unit, context, actor, step)
    elif op.key in platform.ACTIONS:
        review = await platform.prepare(unit, context, actor, step)
    elif op.key in directory.ACTIONS:
        review = await directory.prepare(unit, context, actor, step)
    elif op.key == "users.invite":
        review = await managed.invitation(unit, context, actor, step)
    elif op.key in managed.ACCOUNT | native.LIFECYCLE:
        review = await managed.account(unit, context, actor, step)
    else:
        review = await managed.configuration(unit, context, actor, step)
    result = await dispatch(Bound(op, actor, unit, context.settings), step.parameters, step.values)
    await unit.flush()
    saved = review.target
    if "new" in saved.parameters:
        field = "user_id" if op.key in {"users.invite", directory.IMPORT} else "id"
        if not isinstance(result.payload, dict) or type(result.payload.get(field)) is not int:
            raise Unavailable
        saved = managed.selection(saved.action, "id", result.payload[field])
    current = await verify_visibility(unit, context, saved.locator())
    if op.key == "riskhub.update_approval_scenario":
        # Normalization can supply a privileged fallback absent from the input.
        added = set(current["approver_roles"]) - set(review.before["approver_roles"])
        if actor.role.name in added:
            raise Unavailable
    # HTTP 202 also acknowledges a queued email. Only the governance
    # workflow can return a pending approval from administration.
    state = _decision(step, result) if op.key == responsibilities.RESOLVE else "applied"
    receipt: dict[str, Any] = {"outcome": state, "targets": [saved.locator()]}
    if op.key in installation.ACTIONS:
        changed = installation.changes(step, review, current)
    elif op.key in responsibilities.ACTIONS:
        if step.operation == responsibilities.SCAN:
            # Preview deliberately omits scheduler telemetry. A confirmed
            # scan has one manual job independent of the number of records.
            for key in list(observed.counts):
                if key.endswith(".scheduler_job_runs"):
                    del observed.counts[key]
            observed.counts["create.scheduler_job_runs"] = 1
        changed = await responsibilities.changes(
            unit, context, actor, step, review, current, result.payload, state == "pending"
        )
        if state == "pending":
            approval = result.payload.get("approval_id")
            if type(approval) is not int:
                raise Unavailable
            receipt["approval_id"] = approval
    elif op.key in platform.ACTIONS:
        changed = await platform.changes(unit, step, review, current, result.payload)
    elif op.key in directory.ACTIONS:
        changed = directory.changes(actor, step, review, current, result.payload)
    elif op.key in native.LIFECYCLE:
        changed = await managed.message(unit, context, actor, step, review, current, observed.counts)
    else:
        changed = managed.difference(review, current, step)
    version = digest([review.versions, review.before, sorted(observed.recipients)])
    preview = {
        "operation": op.key,
        "target": review.label,
        "code": review.before.get("code"),
        "changes": changed,
        "outcome": state,
        "confirmation_required": True,
        "depends_on": step.depends_on,
        "effects": dict(sorted(observed.counts.items())),
        "recipients": [current["email"]]
        if op.key in native.SEND
        else [_recipient(context, actor, k, (review.before, current)) for k in sorted(observed.recipients)],
        "routing": sorted(observed.routing),
        "requires_privileged_approval": bool(state == "pending" and result.payload.get("requires_privileged_approval")),
        "proposal": None,
    }
    prior_rotation = (
        dict(unit.info["prior_log_rotation"])
        if step.operation == platform.ROTATE and isinstance(unit.info.get("prior_log_rotation"), dict)
        else None
    )
    return Outcome(
        preview,
        version,
        review.target.locator(),
        receipt,
        observed.audits,
        rotation=LogConfig.model_validate(current) if step.operation == platform.ROTATE else None,
        prior_rotation=prior_rotation,
        invalidations=tuple(unit.info.get("deferred_invalidations", ())),
    )
