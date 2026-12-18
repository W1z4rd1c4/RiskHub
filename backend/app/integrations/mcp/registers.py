"""Named relationships and approved-state indicators in the ICT register."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AssetAssetLink,
    AssetVendorLink,
    Department,
    ProcessAssetLink,
    ProcessVendorLink,
    ThreatRiskLink,
    User,
    VendorContract,
    VendorSubOutsourcing,
)

from .binding import Bound, Unavailable, dispatch
from .interactive import Invocation
from .reads import available_reads, check_limits, sanitize
from .records import RESOURCES, Target, locked_row, rows
from .steps import Step, change_actions

INSERTS = {
    "assets.create_asset": "asset",
    "processes.create_process": "process",
    "vendors.create_vendor": "vendor",
    "threats.create_threat": "threat",
}
CHILDREN = {
    "vendor_contracts": ("vendor_contracts.list_vendor_contracts", "contract_id", "contract_reference", VendorContract),
    "vendor_sub_outsourcing": (
        "vendor_sub_outsourcing.list_vendor_sub_outsourcing",
        "entry_id",
        "sub_provider_name",
        VendorSubOutsourcing,
    ),
}
REGISTER_MODULES = {"processes", "assets", "threats", "vendors", "vendor_links", *CHILDREN}
CLASSIFICATIONS = (
    "tier",
    "cif",
    "criticality_class",
    "criticality_score",
    "resulting_criticality",
    "significance_outcome",
    "cif_chain",
    "cif_process_count",
    "max_criticality",
    "primary_process_criticality",
    "business_criticality",
    "score_criticality",
    "article8_classification",
    "contract_count",
    "main_contract_count",
    "direct_sub_provider_count",
    "spof",
    "linked_vendor_count",
    "linked_asset_count",
    "linked_process_count",
)


# Approval actions are a second way to apply a specific operation. Apply
# installation restrictions to the precise mutation and both of its ends.
GOVERNED = {
    **{
        f"{kind}.{verb}": f"{RESOURCES[kind].module}.{action}_{kind}"
        for kind in ("asset", "process", "vendor", "threat")
        for verb, action in (("edit", "update"), ("create", "create"), ("archive", "archive"))
    },
    **{
        f"vendor.{child}.{verb}": f"{module}.{action}_vendor_{child}"
        for child, module in (("contract", "vendor_contracts"), ("sub_outsourcing", "vendor_sub_outsourcing"))
        for verb, action in (("edit", "update"), ("create", "create"), ("archive", "archive"))
    },
    **{
        f"{owner}.link.{target}.{verb}": f"{module}.{action}_{pair}_link"
        for owner, target, module, pair in (
            ("asset", "asset", "assets", "asset_asset"),
            ("asset", "vendor", "assets", "asset_vendor"),
            ("asset", "risk", "risks", "risk_asset"),
            ("process", "asset", "assets", "asset_process"),
            ("process", "vendor", "processes", "process_vendor"),
            ("process", "risk", "risks", "risk_process"),
        )
        for verb, action in (("add", "create"), ("remove", "delete"))
    },
    **{
        f"vendor.link.{target}.{verb}": f"vendor_links.{action}_vendor_{direction}_{target}"
        for target in ("risk", "control", "kri")
        for verb, action, direction in (("add", "link", "to"), ("remove", "unlink", "from"))
    },
    "process.link.asset.update": "assets.update_asset_process_link_route",
}


def check_governed(context: Invocation, proposal: dict) -> None:
    name = proposal.get("mutation_kind")
    if not isinstance(name, str):
        raise Unavailable
    action = change_actions().get(GOVERNED.get(name, ""))
    if not action:
        raise Unavailable
    check_limits(context, action)
    participants = set(name.split(".")) & RESOURCES.keys()
    for entry in proposal.get("impacted_resources", ()):
        if entry.get("resource_type") in RESOURCES:
            participants.add(entry["resource_type"])
    for kind in participants:
        # Some resolvers can decide without a full register read. Only
        # enforce the explicit installation limits on their normal review.
        check_limits(context, available_reads()[RESOURCES[kind].detail])


def primary(step: Step) -> Target | None:
    module = step.operation.split(".")[0]
    if module in {*CHILDREN, "vendor_links"}:
        return RESOURCES["vendor"].target(step.parameters["vendor_id"])
    return None


async def relationships(db: AsyncSession, step: Step, add: Callable[[str, Any], None], versions: dict) -> None:
    op = step.operation
    fields = {**step.parameters, **(step.values if isinstance(step.values, dict) else {})}
    if op in {"risks.create_risk_threat_link", "threats.create_threat_risk_link"}:
        key = "threat" if op.startswith("risks.") else "risk"
        add(key, fields[key + "_id"])
    if op in {"risks.delete_risk_threat_link", "threats.delete_threat_risk_link"}:
        key, other = ("risk", "threat") if op.startswith("risks.") else ("threat", "risk")
        link = await locked_row(db, ThreatRiskLink, fields["link_id"], **{key + "_id": fields[key + "_id"]})
        versions["link"] = link
        add(other, link[other + "_id"])
    if op.startswith("vendor_links."):
        for key in ("risk", "control", "kri"):
            if key + "_id" in fields:
                add(key, fields[key + "_id"])
    if op in {"assets.create_asset_vendor_link", "processes.create_process_vendor_link"}:
        add("vendor", fields["vendor_id"])
    if op in {"assets.delete_asset_vendor_link", "processes.delete_process_vendor_link"}:
        model, parent = (AssetVendorLink, "asset_id") if op.startswith("assets.") else (ProcessVendorLink, "process_id")
        link = await locked_row(db, model, fields["link_id"], **{parent: fields[parent]})
        versions["link"] = link
        add("vendor", link["vendor_id"])
    if op in {
        "assets.create_asset_process_link",
        "assets.update_asset_process_link_route",
        "assets.delete_asset_process_link",
    }:
        add("process", fields["process_id"])
        if op != "assets.create_asset_process_link":
            link_id = await db.scalar(
                select(ProcessAssetLink.id)
                .where(
                    ProcessAssetLink.process_id == fields["process_id"], ProcessAssetLink.asset_id == fields["asset_id"]
                )
                .with_for_update()
            )
            if not link_id:
                raise Unavailable
            versions["link"] = await locked_row(db, ProcessAssetLink, link_id)
    if op in {"assets.create_asset_asset_link", "assets.delete_asset_asset_link"}:
        values = fields
        if op == "assets.delete_asset_asset_link":
            values = await locked_row(db, AssetAssetLink, fields["link_id"])
            versions["link"] = values
        pair = {values["dependent_asset_id"], values["supporting_asset_id"]}
        if fields["asset_id"] not in pair or len(pair) != 2:
            raise Unavailable
        add("asset", next(iter(pair - {fields["asset_id"]})))
        versions["primary_is_dependent"] = fields["asset_id"] == values["dependent_asset_id"]


def classification(row: dict) -> dict:
    derived = row.get("derived") or {}
    return {key: derived[key] for key in CLASSIFICATIONS if key in derived}


def protected_projection(response: dict) -> dict:
    """Only material already released to this requester by the approval endpoint."""
    data = response.get("governed_mutation")
    if not data:
        return response.get("pending_changes") or {}
    return {k: v for k, v in data.items() if k not in {"proposal_id", "proposal_version"}}


CANDIDATES = {
    "process_owner_user_id": "users.lookup_process_owners",
    "ict_owner_user_id": "users.lookup_asset_owners",
    "business_owner_user_id": "users.lookup_asset_owners",
    "outsourcing_owner_user_id": "users.lookup_vendor_owners",
    "threat_steward_user_id": "users.lookup_threat_stewards",
}
DEPARTMENTS = {
    "processes": "departments.lookup_process_owning_departments",
    "assets": "departments.lookup_asset_owning_departments",
    "vendors": "departments.lookup_vendor_owning_departments",
}


async def inspect_inputs(db: AsyncSession, context: Invocation, actor: User, step: Step, versions: dict) -> None:
    """Authorize each existing child and picker selection through purpose-specific views."""
    module = step.operation.split(".")[0]
    fields = step.values if isinstance(step.values, dict) else {}
    names: dict[str, str] = {}

    async def lookup(key: str, **parameters: Any) -> list[dict]:
        op = available_reads().get(key)
        if not op:
            raise Unavailable
        check_limits(context, op)
        response = await dispatch(Bound(op, actor, db, context.settings), parameters)
        return rows(sanitize(response.payload))

    for field in sorted(fields.keys() & (set(CANDIDATES) | {"owning_department_id", "department_id"})):
        identifier = fields[field]
        if identifier is None:
            continue
        if field in CANDIDATES:
            search = await db.scalar(select(User.name).where(User.id == identifier).with_for_update(read=True))
            operation = CANDIDATES[field]
        else:
            search = await db.scalar(
                select(Department.name).where(Department.id == identifier).with_for_update(read=True)
            )
            operation = DEPARTMENTS[module]
        if not search:
            raise Unavailable
        options = await lookup(operation, q=search, limit=100)
        candidate = next((x for x in options if x.get("id") == identifier), None)
        if not candidate:
            raise Unavailable
        names[field] = candidate["name"]
        versions.setdefault("choices", {})[field] = candidate

    async def child(kind: str, identifier: int) -> dict:
        op, _, _, model = CHILDREN[kind]
        vendor_id = step.parameters["vendor_id"]
        options = await lookup(op, vendor_id=vendor_id, include_archived=True)
        if not any(item["id"] == identifier for item in options):
            raise Unavailable
        versions.setdefault("children", []).append(await locked_row(db, model, identifier, vendor_id=vendor_id))
        current = await lookup(op, vendor_id=vendor_id, include_archived=True)
        row = next((item for item in current if item["id"] == identifier), None)
        if not row:
            raise Unavailable
        return row

    if module in CHILDREN:
        _, key, label, _ = CHILDREN[module]
        if key in step.parameters:
            row = await child(module, step.parameters[key])
            versions["child"] = row
            versions["child_label"] = row.get(label) or row.get("internal_contract_number")
        elif fields.get(label):
            versions["child_label"] = fields[label]
        for field, source in (("contract_id", "vendor_contracts"), ("predecessor_id", "vendor_sub_outsourcing")):
            if fields.get(field):
                selected = await child(source, fields[field])
                if selected.get(CHILDREN[source][2]):
                    names[field] = selected[CHILDREN[source][2]]
    versions["names"] = names


def changes(step: Step, previous: dict, after: dict, proposed: dict, versions: dict) -> dict:
    module, verb = step.operation.split(".")
    for key in (
        "dependent_asset_id",
        "supporting_asset_id",
        "risk_id",
        "control_id",
        "kri_id",
        "vendor_id",
        "process_id",
        "threat_id",
    ):
        proposed.pop(key, None)
    if verb.startswith(("archive_", "restore_")):
        proposed["is_archived"] = verb.startswith("archive_")
    prior_classification = classification(previous)
    if module in CHILDREN:
        previous = versions.get("child", {})
    if "link" in versions:
        previous = {**previous, **versions["link"]}
    if "primary_is_dependent" in versions:
        proposed["primary_is_dependent"] = versions["primary_is_dependent"]
    for field, label in versions["names"].items():
        proposed[field] = label
    delta = {key: {"before": previous.get(key), "after": value} for key, value in proposed.items()}
    for key, value in versions.get("classification", {}).items():
        prior = prior_classification.get(key)
        if prior != value:
            delta[key] = {"before": prior, "after": value}
    return delta
