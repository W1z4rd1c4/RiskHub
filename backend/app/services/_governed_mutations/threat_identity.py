"""Strict immutable identity for Threat Steward accountability proposals."""

from __future__ import annotations

from uuid import UUID

from app.models import (
    ApprovalActionType,
    ApprovalResourceType,
    ApprovalStatus,
    GovernedMutationImpactLock,
    GovernedMutationProposal,
)
from app.schemas.threat import ThreatUpdate

from .fixed_accountability_policy import ACCOUNTABILITY_SCENARIO_KEY

THREAT_EDIT_KIND = "threat.edit"
_SAFE_FIELD = "threat_steward"
_RAW_FIELD = "threat_steward_user_id"
THREAT_BUSINESS_FIELDS = frozenset(
    {
        "name",
        "category",
        "description",
        "typical_weaknesses",
        "relevant_subject",
        "notes",
    }
)
THREAT_ALLOWED_RAW_FIELDS = THREAT_BUSINESS_FIELDS | {_RAW_FIELD}


def _canonical_uuid4(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError):
        return False
    return parsed.version == 4 and str(parsed) == value


def _positive_int(value: object) -> bool:
    return type(value) is int and value > 0


def _valid_threat_raw_delta(
    raw_before: object,
    raw_after: object,
) -> bool:
    if not (isinstance(raw_before, dict) and isinstance(raw_after, dict)):
        return False
    raw_keys = set(raw_before)
    if (
        raw_keys != set(raw_after)
        or _RAW_FIELD not in raw_keys
        or not raw_keys.issubset(THREAT_ALLOWED_RAW_FIELDS)
    ):
        return False
    if not (
        (raw_before[_RAW_FIELD] is None or _positive_int(raw_before[_RAW_FIELD]))
        and _positive_int(raw_after[_RAW_FIELD])
        and raw_before[_RAW_FIELD] != raw_after[_RAW_FIELD]
    ):
        return False
    extra_fields = raw_keys - {_RAW_FIELD}
    if not all(
        (raw_before[field] is None or isinstance(raw_before[field], str))
        and (raw_after[field] is None or isinstance(raw_after[field], str))
        and raw_before[field] != raw_after[field]
        for field in extra_fields
    ):
        return False
    if "name" in raw_after and not isinstance(raw_after["name"], str):
        return False
    try:
        replay = ThreatUpdate.model_validate(raw_after)
    except (TypeError, ValueError):
        return False
    normalized = replay.model_dump(exclude_unset=True, exclude={"request_reason"})
    return set(normalized) == raw_keys and normalized == raw_after


def strict_threat_mutation_kind(
    proposal: GovernedMutationProposal | None,
) -> str | None:
    if proposal is None or proposal.mutation_kind != THREAT_EDIT_KIND:
        return None
    if not (
        all(isinstance(value, dict) for value in (
            proposal.proposed_changes, proposal.before_snapshot, proposal.after_snapshot,
            proposal.base_versions, proposal.derived_impact_snapshot, proposal.scenario_snapshot,
        ))
        and isinstance(proposal.impacted_resources_snapshot, list)
    ):
        return None
    approval = proposal.approval_request
    scenario = proposal.scenario_snapshot
    raw_before = proposal.proposed_changes.get("before")
    raw_after = proposal.proposed_changes.get("after")
    if (
        not isinstance(raw_before, dict)
        or not isinstance(raw_after, dict)
        or not _valid_threat_raw_delta(raw_before, raw_after)
    ):
        return None
    extra_fields = set(raw_before) - {_RAW_FIELD}
    expected_safe_keys = extra_fields | {_SAFE_FIELD}
    impact = (
        proposal.impacted_resources_snapshot[0]
        if len(proposal.impacted_resources_snapshot) == 1
        else None
    )
    expected_pending = {
        field: {
            "old": proposal.before_snapshot.get(field),
            "new": proposal.after_snapshot.get(field),
        }
        for field in sorted(expected_safe_keys)
    }
    if not (
        approval is not None
        and _canonical_uuid4(proposal.proposal_id)
        and proposal.proposal_version == 1
        and proposal.schema_version == 1
        and proposal.primary_resource_type == "threat"
        and _positive_int(proposal.primary_resource_id)
        and isinstance(proposal.primary_resource_name, str)
        and bool(proposal.primary_resource_name.strip())
        and proposal.base_versions
        == {"threat": proposal.base_versions.get("threat")}
        and _positive_int(proposal.base_versions.get("threat"))
        and isinstance(scenario, dict)
        and set(scenario) == {"key", "requires_approval", "approver_roles"}
        and scenario.get("key") == ACCOUNTABILITY_SCENARIO_KEY
        and scenario.get("requires_approval") is True
        and isinstance(scenario.get("approver_roles"), list)
        and bool(scenario["approver_roles"])
        and set(proposal.before_snapshot) == expected_safe_keys
        and set(proposal.after_snapshot) == expected_safe_keys
        and isinstance(proposal.before_snapshot.get(_SAFE_FIELD), str)
        and isinstance(proposal.after_snapshot.get(_SAFE_FIELD), str)
        and proposal.before_snapshot[_SAFE_FIELD]
        != proposal.after_snapshot[_SAFE_FIELD]
        and all(
            proposal.before_snapshot[field] == raw_before[field]
            and proposal.after_snapshot[field] == raw_after[field]
            for field in extra_fields
        )
        and set(proposal.proposed_changes) == {"before", "after"}
        and proposal.derived_impact_snapshot == {"before": {}, "after": {}}
        and isinstance(impact, dict)
        and set(impact)
        == {
            "resource_type",
            "resource_id",
            "resource_name",
            "base_governance_version",
        }
        and impact.get("resource_type") == "threat"
        and impact.get("resource_id") == proposal.primary_resource_id
        and impact.get("resource_name") == proposal.primary_resource_name
        and impact.get("base_governance_version")
        == proposal.base_versions["threat"]
        and approval.resource_type == ApprovalResourceType.THREAT
        and approval.resource_id == proposal.primary_resource_id
        and approval.resource_name == proposal.primary_resource_name
        and approval.action_type == ApprovalActionType.EDIT
        and approval.requested_by_id == proposal.requested_by_id
        and approval.scenario_key == scenario["key"]
        and approval.scenario_approver_roles == scenario["approver_roles"]
        and approval.pending_changes == expected_pending
    ):
        return None
    return THREAT_EDIT_KIND


def valid_threat_governed_envelope(
    proposal: GovernedMutationProposal | None,
    locks: list[GovernedMutationImpactLock],
) -> bool:
    if proposal is None or strict_threat_mutation_kind(proposal) is None:
        return False
    approval = proposal.approval_request
    impact = proposal.impacted_resources_snapshot[0]
    threat_locks = [lock for lock in locks if lock.resource_type == "threat"]
    orphan_locks = [
        lock for lock in locks if lock.resource_type == "orphaned_item"
    ]
    raw_before = proposal.proposed_changes.get("before")
    orphan_lock_valid = not orphan_locks or bool(
        len(orphan_locks) == 1
        and orphan_locks[0].resource_id > 0
        and isinstance(raw_before, dict)
        and orphan_locks[0].base_governance_version
        == raw_before.get(_RAW_FIELD)
    )
    return bool(
        approval is not None
        and approval.status == ApprovalStatus.PENDING
        and len(threat_locks) == 1
        and len(locks) == len(threat_locks) + len(orphan_locks)
        and orphan_lock_valid
        and threat_locks[0].proposal_id == proposal.id
        and threat_locks[0].resource_type == impact["resource_type"]
        and threat_locks[0].resource_id == impact["resource_id"]
        and threat_locks[0].base_governance_version
        == impact["base_governance_version"]
        and all(
            lock.proposal_id == proposal.id
            and lock.released_at is None
            and lock.release_reason is None
            for lock in locks
        )
    )


__all__ = [
    "THREAT_EDIT_KIND",
    "strict_threat_mutation_kind",
    "valid_threat_governed_envelope",
]
