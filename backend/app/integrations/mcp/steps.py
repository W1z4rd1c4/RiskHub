"""Reviewed semantic changes. Only application-validated business inputs may enter a plan."""

from __future__ import annotations

import re
from functools import cache
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .binding import Unavailable, contract, inline_schema, location
from .catalog import Operation, operations
from .reads import SECRET_KEYS

APPROVALS = {
    "approvals.create_approval_request",
    "approvals.approve_request",
    "approvals.reject_request",
    "approvals.cancel_request",
}
BUSINESS_CHANGES = {
    "controls.create_control",
    "controls.delete_control",
    "controls.update_control",
    "controls.log_execution",
    "controls.restore_control",
    "controls.link_control_to_risk",
    "controls.unlink_control_from_risk",
    "executions.create_execution",
    "issues.create_issue",
    "issues.create_contextual_issue",
    "issues.update_issue",
    "issues.approve_exception",
    "issues.assign_issue",
    "issues.close_issue",
    "issues.add_issue_link",
    "issues.delete_issue_link",
    "issues.request_exception",
    "issues.revoke_exception",
    "issues.start_remediation",
    "issues.update_remediation_progress",
    "kris.create_kri",
    "kris.delete_kri",
    "kris.update_kri",
    "kris.replace_kri",
    "kris.correct_history_entry",
    "kris.restore_kri",
    "kris.record_kri_value",
    "risk_questionnaires.create_questionnaire_clarification",
    "risk_questionnaires.respond_to_questionnaire_clarification",
    "risk_questionnaires.update_questionnaire_draft",
    "risk_questionnaires.open_questionnaire",
    "risk_questionnaires.submit_questionnaire",
    "risk_questionnaires.send_questionnaire_for_risk",
    "riskhub_questionnaires.batch_send_questionnaires",
    "risks.create_risk",
    "risks.delete_risk",
    "risks.update_risk",
    "risks.create_risk_asset_link",
    "risks.delete_risk_asset_link",
    "risks.link_risk_to_control",
    "risks.unlink_risk_from_control",
    "risks.create_risk_process_link",
    "risks.delete_risk_process_link",
    "risks.restore_risk",
}
REGISTER_CHANGES = {
    "assets.archive_asset",
    "assets.create_asset",
    "assets.create_asset_asset_link",
    "assets.create_asset_process_link",
    "assets.create_asset_vendor_link",
    "assets.delete_asset_asset_link",
    "assets.delete_asset_process_link",
    "assets.delete_asset_vendor_link",
    "assets.restore_asset",
    "assets.update_asset",
    "assets.update_asset_process_link_route",
    "notifications.mark_all_as_read",
    "notifications.mark_as_read",
    "notifications.mark_as_unread",
    "notifications.put_notification_preferences",
    "notifications.trigger_kri_deadline_check",
    "preferences.update_preferences",
    "processes.archive_process",
    "processes.create_process",
    "processes.create_process_vendor_link",
    "processes.delete_process_vendor_link",
    "processes.restore_process",
    "processes.update_process",
    "risks.create_risk_threat_link",
    "risks.delete_risk_threat_link",
    "threats.archive_threat",
    "threats.create_threat",
    "threats.create_threat_risk_link",
    "threats.delete_threat_risk_link",
    "threats.restore_threat",
    "threats.update_threat",
    "vendor_contracts.archive_vendor_contract",
    "vendor_contracts.create_vendor_contract",
    "vendor_contracts.restore_vendor_contract",
    "vendor_contracts.update_vendor_contract",
    "vendor_links.link_vendor_to_control",
    "vendor_links.link_vendor_to_kri",
    "vendor_links.link_vendor_to_risk",
    "vendor_links.unlink_vendor_from_control",
    "vendor_links.unlink_vendor_from_kri",
    "vendor_links.unlink_vendor_from_risk",
    "vendor_sub_outsourcing.archive_vendor_sub_outsourcing",
    "vendor_sub_outsourcing.create_vendor_sub_outsourcing",
    "vendor_sub_outsourcing.restore_vendor_sub_outsourcing",
    "vendor_sub_outsourcing.update_vendor_sub_outsourcing",
    "vendors.archive_vendor",
    "vendors.create_vendor",
    "vendors.restore_vendor",
    "vendors.update_vendor",
}
MANAGEMENT = {
    "admin.configure_ai_integration",
    "admin.restrict_ai_access",
    "admin.disconnect_ai_connection",
    "admin.fix_orphan_mappings",
    "orphaned_items.resolve_orphan",
    "orphaned_items.scan_orphaned_items",
    "admin.update_log_config",
    "admin.capture_quarterly_snapshot",
    "directory.import_directory_user",
    "admin.check_directory_user_status",
    "admin.check_all_directory_users",
    "users.invite",
    "users.resend",
    "users.cancel",
    "users.request_reset",
    "access.update_access_user",
    "admin.revoke_user_session",
    "riskhub.update_approval_scenario",
    "riskhub.update_config",
    "riskhub.create_department",
    "riskhub.delete_department",
    "riskhub.update_department",
    "riskhub.restore_department",
    "riskhub.create_risk_type",
    "riskhub.delete_risk_type",
    "riskhub.update_risk_type",
    "riskhub.restore_risk_type",
    "riskhub.create_role",
    "riskhub.delete_role",
    "riskhub.update_role",
    "riskhub.restore_role",
    "users.update_user",
}
CHANGES = {*BUSINESS_CHANGES, *APPROVALS, *REGISTER_CHANGES, *MANAGEMENT}


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: str = Field(pattern=r"^[a-z_]+\.[a-z_]+$", max_length=128)
    parameters: dict = Field(default_factory=dict)
    values: dict | list | None = None
    depends_on: list[int] = Field(default_factory=list, max_length=25)


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    steps: list[Step] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def check_dependencies(self) -> PlanInput:
        for i, step in enumerate(self.steps, start=1):
            if len(set(step.depends_on)) != len(step.depends_on) or any(j < 1 or j >= i for j in step.depends_on):
                raise ValueError("Dependencies must reference distinct earlier steps.")
        return self


@cache
def change_actions() -> dict[str, Operation]:
    return {op.key: op for op in operations() if op.mode == "change" and op.key in CHANGES}


def _safe_key(key: str) -> bool:
    return key.lower() not in SECRET_KEYS and not re.search(
        r"(?:^|_)(?:password|secret|token|mfa_code|recovery_code|client_secret|otp)(?:_|$)", key, re.I
    )


def _validate(value: Any, schema: dict, depth: int = 0) -> None:
    if depth > 16:
        raise Unavailable
    alternatives = schema.get("anyOf") or schema.get("oneOf")
    if alternatives:
        for branch in alternatives:
            try:
                _validate(value, branch, depth + 1)
                return
            except Unavailable:
                continue
        raise Unavailable
    if "enum" in schema and value not in schema["enum"]:
        raise Unavailable
    if "const" in schema and value != schema["const"]:
        raise Unavailable
    kind = schema.get("type")
    if kind == "null" and value is not None:
        raise Unavailable
    if kind == "boolean" and type(value) is not bool:
        raise Unavailable
    if kind == "string" and not isinstance(value, str):
        raise Unavailable
    if kind == "number" and type(value) not in (int, float):
        raise Unavailable
    if kind == "integer" and (type(value) is not int or not -(2**63) <= value < 2**63):
        raise Unavailable
    if kind == "object" and not isinstance(value, dict):
        raise Unavailable
    if kind == "array" and not isinstance(value, list):
        raise Unavailable
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", False if "properties" in schema else True)
        if set(schema.get("required", [])) - value.keys():
            raise Unavailable
        for key, item in value.items():
            if not _safe_key(key) or (key not in properties and extra is False):
                raise Unavailable
            _validate(item, properties.get(key, extra if isinstance(extra, dict) else {}), depth + 1)
    if isinstance(value, list):
        if len(value) > 500:
            raise Unavailable
        for item in value:
            _validate(item, schema.get("items", {}), depth + 1)
    if isinstance(value, str) and ("\x00" in value or len(value) > 65536):
        raise Unavailable


@cache
def describe(op: Operation) -> dict:
    item = contract(op)
    values = inline_schema(item["body"])
    if op.key == "admin.configure_ai_integration":
        values["properties"].pop("candidate", None)
        values["properties"]["action"] = {"type": "string", "const": "disable"}
        values["additionalProperties"] = False
    if op.key == "admin.fix_orphan_mappings":
        # Planning is already a dry run and execution must match it.
        values["properties"].pop("dry_run", None)
        values["properties"]["resolutions"]["maxItems"] = 25
    if op.key == "users.update_user":
        # A legacy web schema includes credentials. Passwords and proof
        # material belong only on the trusted identity screens.
        values["properties"].pop("password", None)
        values["additionalProperties"] = False
    return {
        "operation": op.key,
        "parameters": item["parameters"],
        "values": values,
        "values_required": item["required_body"],
    }


def validate(step: Step) -> Operation:
    op = change_actions().get(step.operation)
    if not op:
        raise Unavailable
    location(op, step.parameters)
    if op.key == "risks.update_risk" and isinstance(step.values, dict):
        from app.models import Risk

        required = {column.name for column in Risk.__table__.columns if not column.nullable}
        if any(step.values[key] is None for key in required.intersection(step.values)):
            raise Unavailable
    form = describe(op)
    if step.values is not None:
        if not form["values"]:
            raise Unavailable
        _validate(step.values, form["values"])
    elif form["values_required"]:
        raise Unavailable
    if op.key in ("approvals.approve_request", "approvals.reject_request") and (
        not isinstance(step.values, dict) or not str(step.values.get("resolution_notes") or "").strip()
    ):
        raise Unavailable
    return op
