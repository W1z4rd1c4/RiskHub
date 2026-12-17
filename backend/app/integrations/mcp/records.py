"""Known business resources, their protected read projections and web destinations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.models import (
    Asset,
    Control,
    ControlExecution,
    Department,
    Issue,
    KeyRiskIndicator,
    Process,
    Risk,
    RiskQuestionnaire,
    Threat,
    Vendor,
)

from .binding import Unavailable
from .catalog import Operation


@dataclass(frozen=True)
class Target:
    action: str
    parameters: dict

    def locator(self) -> dict:
        return {"action": self.action, "parameters": self.parameters}


@dataclass(frozen=True)
class Resource:
    model: type[Base]
    detail: str
    identifier: str
    label: str
    module: str
    code: str | None = None

    def target(self, identifier: Any, *, archived: bool = False) -> Target:
        if type(identifier) is not int or identifier <= 0:
            raise Unavailable
        params = {self.identifier: identifier}
        if archived and self.module == "kris":
            params["include_archived"] = True
        return Target(self.detail, params)

    def title(self, row: dict) -> str | None:
        name = row.get(self.label)
        if not name and self.code:
            name = row.get(self.code)
        return str(name) if name else None

    def citation(self, row: dict, origin: str) -> dict | None:
        name = self.title(row)
        # Due and overdue KRI rows are summaries with a distinct key.
        identifier = row.get("id", row.get("kri_id") if self.module == "kris" else None)
        if not name or type(identifier) is not int or identifier <= 0:
            return None
        if self.module == "risk_questionnaires":
            url = origin + "/approvals?tab=risk_assessment"
        elif self.module == "executions":
            parent = row.get("control_id")
            if type(parent) is not int or parent <= 0:
                return None
            url = origin + f"/controls/{parent}"
        else:
            url = origin + f"/{self.module}/{identifier}"
        return {"label": name, "code": row.get(self.code) if self.code else None, "url": url}


RESOURCES = {
    "risk": Resource(Risk, "risks.get_risk", "risk_id", "name", "risks", "risk_id_code"),
    "control": Resource(Control, "controls.get_control", "control_id", "name", "controls"),
    "execution": Resource(ControlExecution, "executions.read_execution", "id", "control_name", "executions"),
    "issue": Resource(Issue, "issues.get_issue", "issue_id", "title", "issues"),
    "kri": Resource(KeyRiskIndicator, "kris.get_kri", "kri_id", "metric_name", "kris"),
    "questionnaire": Resource(
        RiskQuestionnaire,
        "risk_questionnaires.get_questionnaire",
        "questionnaire_id",
        "risk_name",
        "risk_questionnaires",
    ),
    "department": Resource(Department, "departments.get_department", "department_id", "name", "departments", "code"),
    "asset": Resource(Asset, "assets.get_asset", "asset_id", "name", "assets"),
    "process": Resource(Process, "processes.get_process", "process_id", "l1_process", "processes", "f_code"),
    "threat": Resource(Threat, "threats.get_threat", "threat_id", "name", "threats"),
    "vendor": Resource(Vendor, "vendors.get_vendor", "vendor_id", "name", "vendors"),
}

DETAILS = {resource.detail: resource for resource in RESOURCES.values()}
MODULES = {resource.module: resource for resource in RESOURCES.values()}
LISTS = {
    "risks.list_risks",
    "controls.list_controls",
    "kris.list_kris",
    "kris.list_breaches",
    "kris.list_due_soon_kris",
    "kris.list_overdue_kris",
    "issues.list_issues",
    "departments.list_departments",
    "executions.read_executions",
    "risk_questionnaires.get_questionnaire_inbox",
    "risk_questionnaires.list_questionnaires_for_risk",
    "assets.list_assets",
    "processes.list_processes",
    "threats.list_threats",
    "vendors.list_vendors",
}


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


def rows(data: Any) -> list[dict]:
    items = data.get("items", [data]) if isinstance(data, dict) else data
    return [row for row in items if isinstance(row, dict)] if isinstance(items, list) else []


def record_links(op: Operation, data: Any, origin: str) -> list[dict]:
    if op.module == "dashboard" or op.key == "ict_register.get_committee_overview":
        path = {
            "get_committee_summary": "/?view=risk-committee",
            "get_quarterly_comparison": "/?view=risk-committee",
            "get_available_periods": "/?view=risk-committee",
            "get_committee_overview": "/?view=ict-committee",
        }
        return [
            {
                "label": op.action.removeprefix("get_").replace("_", " ").capitalize(),
                "url": origin + path.get(op.action, "/"),
            }
        ]
    if op.key not in LISTS and op.key not in DETAILS:
        return []
    resource = MODULES[op.module]
    return [link for row in rows(data) if (link := resource.citation(row, origin))]
