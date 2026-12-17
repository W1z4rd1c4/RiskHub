"""Resolve business targets and linked evidence before running the authorized web operation."""

from __future__ import annotations

from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.models import IssueLink, KRIValueHistory, RiskAssetLink, RiskProcessLink, RiskQuestionnaireClarification

from .binding import Unavailable
from .material import digest
from .records import DETAILS, MODULES, RESOURCES, Target
from .steps import Step

INSERTS = {
    "risks.create_risk": "risk",
    "controls.create_control": "control",
    "issues.create_issue": "issue",
    "issues.create_contextual_issue": "issue",
    "kris.create_kri": "kri",
}
BATCH = "riskhub_questionnaires.batch_send_questionnaires"
NEW = "proposed"


def data_for(step: Step) -> dict:
    return step.values if isinstance(step.values, dict) else {}


def business_target(step: Step) -> Target:
    values = data_for(step)
    op = step.operation
    if op in INSERTS or op == BATCH:
        return Target(NEW, {"operation": op, "identity": digest(values)})
    if op == "executions.create_execution":
        return RESOURCES["control"].target(values.get("control_id"))
    if op == "risk_questionnaires.send_questionnaire_for_risk":
        return RESOURCES["risk"].target(step.parameters["risk_id"])
    if op == "approvals.create_approval_request":
        resource = RESOURCES.get(values.get("resource_type", ""))
        if not resource:
            raise Unavailable
        return resource.target(values.get("resource_id"))
    if op.startswith("approvals."):
        return Target("approvals.get_approval_request", {"approval_id": step.parameters["approval_id"]})
    module = op.split(".", 1)[0]
    primary = MODULES.get(module)
    if not primary:
        raise Unavailable
    return primary.target(step.parameters.get(primary.identifier), archived=op == "kris.restore_kri")


async def locked_row(db: AsyncSession, model: type[Base], identifier: int, **relations: int) -> dict:
    table = model.__table__
    query = select(table).where(table.c.id == identifier)
    for field, value in relations.items():
        query = query.where(table.c[field] == value)
    row = (await db.execute(query.with_for_update())).mappings().one_or_none()
    if not row:
        raise Unavailable
    return jsonable_encoder(dict(row))


async def lock_resource(db: AsyncSession, target: Target) -> dict:
    entity = DETAILS.get(target.action)
    if not entity:
        raise Unavailable
    return await locked_row(db, entity.model, target.parameters[entity.identifier])


async def related_targets(db: AsyncSession, step: Step, before: dict) -> tuple[list[Target], dict]:
    """Resolve named sources only. A link ID must belong to this parent."""
    op = step.operation
    fields = {**step.parameters, **data_for(step)}
    related: list[Target] = []
    versions: dict[str, Any] = {}

    def add(kind: str, identifier: Any):
        entity = RESOURCES.get(kind)
        if not entity:
            raise Unavailable
        target = entity.target(identifier)
        if target not in related:
            related.append(target)

    if op in {"controls.link_control_to_risk", "controls.unlink_control_from_risk", "kris.create_kri"}:
        add("risk", fields.get("risk_id"))
    if op in {"risks.link_risk_to_control", "risks.unlink_risk_from_control"}:
        add("control", fields.get("control_id"))
    if op in {"risks.create_risk_asset_link", "risks.create_risk_process_link"}:
        kind = "asset" if "asset" in op else "process"
        add(kind, fields.get(kind + "_id"))
    if op in {"risks.delete_risk_asset_link", "risks.delete_risk_process_link"}:
        kind = "asset" if "asset" in op else "process"
        model = RiskAssetLink if kind == "asset" else RiskProcessLink
        link = await locked_row(db, model, fields["link_id"], risk_id=fields["risk_id"])
        versions["link"] = link
        add(kind, link[kind + "_id"])
    if op.startswith("kris."):
        if "linked_vendor_ids" in fields:
            for current in before.get("linked_vendors", []):
                add("vendor", current.get("id"))
        for key in ("linked_vendor_ids", "ensure_parent_risk_vendor_ids"):
            for vendor in fields.get(key) or []:
                add("vendor", vendor)
    if op == "kris.correct_history_entry":
        versions["measurement"] = await locked_row(db, KRIValueHistory, fields["entry_id"], kri_id=fields["kri_id"])
    if op == "issues.create_contextual_issue":
        add(fields.get("entity_type", ""), fields.get("entity_id"))
    if op in {"issues.update_issue", "issues.create_issue"} and {"source_type", "source_id"}.intersection(fields):
        source = {**before, **fields}
        entity = {"control_execution": "execution", "kri_breach": "kri"}.get(source.get("source_type", ""))
        if entity and source.get("source_id") is not None:
            add(entity, source["source_id"])
    if op in {"issues.add_issue_link", "issues.delete_issue_link"}:
        if op == "issues.delete_issue_link":
            fields = await locked_row(db, IssueLink, fields["link_id"], issue_id=fields["issue_id"])
            versions["link"] = fields
        for kind in ("risk", "control", "execution", "kri", "vendor"):
            if fields.get(kind + "_id"):
                add(kind, fields[kind + "_id"])
        if not related:
            raise Unavailable
    if op == "risk_questionnaires.respond_to_questionnaire_clarification":
        versions["clarification"] = await locked_row(
            db, RiskQuestionnaireClarification, fields["clarification_id"], questionnaire_id=fields["questionnaire_id"]
        )
    # Stable lock order and bounded review material for a single action.
    if len(related) > 100:
        raise Unavailable
    return sorted(related, key=lambda item: (item.action, tuple(item.parameters.values()))), versions


def result_target(step: Step, primary: Target, payload: dict, state: str) -> Target:
    if state == "pending" and payload.get("approval_id") and primary.action == NEW:
        return Target("approvals.get_approval_request", {"approval_id": payload["approval_id"]})
    if step.operation in INSERTS:
        return RESOURCES[INSERTS[step.operation]].target(payload.get("id"))
    if step.operation == "kris.delete_kri":
        return RESOURCES["kri"].target(step.parameters["kri_id"], archived=True)
    return primary


def _issue_values(row: dict) -> dict:
    plan = row.get("remediation_plan") or {}
    return {
        **row,
        "remediation_status": plan.get("status"),
        **{k: plan[k] for k in ("progress_percent", "blocker_reason", "completion_notes", "target_date") if k in plan},
    }


def describe_changes(step: Step, before: dict, after: dict, state: str, versions: dict) -> dict:
    """Summarize business deltas without treating generated IDs and audit timestamps as proposals."""
    op = step.operation
    values = data_for(step)
    previous = before
    if op == "kris.correct_history_entry":
        previous = versions["measurement"]
    if op in {"issues.approve_exception", "issues.revoke_exception", "issues.request_exception"}:
        previous = next((x for x in before.get("exceptions", []) if x.get("id") == after.get("id")), {})
    if op in {
        "controls.log_execution",
        "executions.create_execution",
        "issues.add_issue_link",
        "risk_questionnaires.send_questionnaire_for_risk",
        "risk_questionnaires.create_questionnaire_clarification",
    }:
        previous = {}
    if op == "risk_questionnaires.respond_to_questionnaire_clarification":
        previous = versions["clarification"]
    if "remediation_plan" in before and "remediation_plan" in after:
        previous = _issue_values(before)
    proposed = values.copy()
    if op == BATCH:
        proposed.pop("risk_ids", None)
    if step.parameters.get("reason") is not None:
        proposed["reason"] = step.parameters["reason"]
    for key in ("risk_id", "control_id", "kri_id", "execution_id", "entity_id", "asset_id", "process_id", "vendor_id"):
        if key in proposed and (op.startswith(("risks.", "issues.", "controls.", "executions.")) or op in INSERTS):
            proposed.pop(key)
    if state == "applied":
        applied = _issue_values(after) if "remediation_plan" in after else after
        for key in proposed.keys() & applied.keys():
            proposed[key] = applied[key]
        for key in (
            "status",
            "is_archived",
            "progress_percent",
            "remediation_status",
            "current_value",
            "gross_score",
            "net_score",
            "required_period_end",
            "last_period_end",
            "breach_status",
            "result",
            "frequency",
            "is_priority",
            "risk_id_code",
            "severity",
            "due_at",
            "expires_at",
        ):
            if key in applied and applied[key] != previous.get(key):
                proposed[key] = applied[key]
    if op in {"risks.delete_risk", "kris.delete_kri", "controls.delete_control"}:
        proposed["is_archived"] = True
    if op in {"risks.restore_risk", "kris.restore_kri", "controls.restore_control"}:
        proposed["is_archived"] = False
    if op.startswith("approvals."):
        proposed.pop("resource_id", None)
        proposed["status"] = after.get("status")
    if op.startswith("kris."):
        labels = versions.get("vendor_labels", {})
        for key in ("linked_vendor_ids", "ensure_parent_risk_vendor_ids"):
            if key in proposed:
                previous = {**previous, key: [labels[row["id"]] for row in before.get("linked_vendors", [])]}
                proposed[key] = [labels[i] for i in values.get(key) or []]
    if op == "kris.record_kri_value":
        previous = {**before, "value": before.get("current_value")}
    if op == "risk_questionnaires.update_questionnaire_draft" or op == "risk_questionnaires.submit_questionnaire":
        previous = {**before, "answers": before.get("answers") or before.get("draft_answers")}
    return {key: {"before": previous.get(key), "after": value} for key, value in proposed.items()}


def title(step: Step, before: dict, after: dict) -> str:
    if step.operation in INSERTS:
        entity = RESOURCES[INSERTS[step.operation]]
        return entity.title(after) or entity.title(data_for(step)) or step.operation
    for key in ("name", "title", "metric_name", "risk_name", "resource_name", "risk_id_code", "l1_process"):
        if before.get(key):
            return str(before[key])
    return step.operation
