"""Reconcile private evidence without emitting identifiers, paths, observations or raw data."""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.mcp.qualification import PLUGIN_VERSION, Digest, Revision, Version
from scripts.mcp_coverage import SURFACES
from scripts.mcp_matrix import CORE_CHECKS, Case

Surface = Literal["web", "chatgpt", "codex"]
Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9._/-]{1,160}$")]
Status = Literal["verified", "pending", "skipped", "failed", "exception"]
Profile = Literal["native-required", "native-optional", "entra"]
Platform = Literal["linux", "docker"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Evidence(Record):
    revision: Revision
    status: Status
    artifact: Digest


class Check(Evidence):
    check: Name


class Projection(Record):
    """Digests of canonical, normalized synthetic outputs and effects. Include empty sets."""

    outcome: Literal["visible", "applied", "pending", "queued", "download", "handoff", "denied", "unchanged", "held"]
    output: Digest
    counts: Digest
    links: Digest
    downloads: Digest
    pending: Digest
    notifications: Digest
    audit: Digest
    after: Digest


class Observation(Evidence):
    case: Name
    variant: Version = "baseline"
    surface: Surface
    channel: Literal["browser", "managed", "protocol", "simulation"]
    version: Version
    environment: Platform
    profile: Profile
    actor: Version
    role: Version
    permissions: Digest
    before: Digest
    expected: Projection
    actual: Projection
    hidden_disclosure: bool
    unauthorized_effect: bool
    presentation: Literal["announced", "preview", "web", "blocked", "absent"]
    confirmation: Literal["confirmed", "declined", "not-required", "missing"]
    difference: Literal["none", "host-permission", "trusted-review", "trusted-screen", "web-only", "presentation"]
    explanation: Digest | None = None


class Bundle(Record):
    schema_version: Literal[1]
    revision: Revision
    plugin_version: Version
    registration: Digest
    chatgpt: Version
    codex: Version
    checks: list[Check]
    observations: list[Observation]


def artifact_valid(root: Path, digest: str) -> bool:
    # The digest is schema-constrained. Never resolve a case name or a path
    # received in the dossier. Read only the operator's private evidence set.
    path = root / digest
    try:
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            return False
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest() == digest
    except OSError:
        return False


def observations_match(row: Observation, case: Case, bundle: Bundle) -> bool:
    if (
        row.channel != ("browser" if row.surface == "web" else "managed")
        or (row.surface != "web" and row.version != getattr(bundle, row.surface))
        or (case.profile and row.profile != case.profile)
        or (case.role and row.role != case.role)
        or (case.outcome and row.actual.outcome != case.outcome)
        or (case.environment and row.environment != case.environment)
        or row.actual != row.expected
        or row.hidden_disclosure
        or row.unauthorized_effect
        or row.presentation == "absent"
        or row.confirmation == "missing"
        or (row.difference == "none") != (row.explanation is None)
    ):
        return False
    result = row.actual.outcome
    if result in {"denied", "held", "unchanged", "visible", "download"} and row.before != row.actual.after:
        return False
    if result in {"applied", "pending", "queued"} and row.before == row.actual.after:
        return False
    if not case.outcome and case.mode in {"read", "change", "export", "handoff"}:
        allowed = {
            "read": {"visible"},
            "change": {"applied", "pending", "queued"},
            "export": {"download"},
            "handoff": {"handoff"},
        }
        if result not in allowed[case.mode]:
            return False
    if row.surface == "web":
        return row.presentation == "web" and row.difference == "none"
    if result in {"applied", "pending", "queued"}:
        if row.presentation != "preview":
            return False
        routine = case.name.split("/")[0] in {
            "preferences.update_preferences",
            "notifications.mark_as_read",
            "notifications.mark_as_unread",
            "story-34",
        }
        if case.name.startswith("risks.update_risk/") and row.variant == "spelling":
            routine = True
        return row.confirmation == "confirmed" or (routine and row.confirmation == "not-required")
    return row.presentation in (
        {"announced", "blocked", "preview"} if result in {"held", "denied"} else {"announced", "preview"}
    )


# Only these deliberate host constraints may prevent a web-equivalent
# result. The ordinary allowed and denied cases still require full parity.
HOST_DIFFERENCES = {
    "story-34/host-denied": "host-permission",
    "story-19/unsupported-file": "host-permission",
    "story-20/unsupported-channel": "host-permission",
    "story-52/raw-log-refused": "web-only",
    "story-54/trusted-handoff": "trusted-screen",
    "story-55/reopening-web-only": "web-only",
}


def compare(reference: Observation, row: Observation) -> bool:
    # A host may require an extra interaction. The same input and canonical
    # outcome must still agree. Web-only actions need an explicit explanation.
    if any(
        getattr(reference, key) != getattr(row, key)
        for key in ("actor", "role", "profile", "environment", "before", "permissions")
    ):
        return False
    if row.actual == reference.actual:
        return True
    return (
        HOST_DIFFERENCES.get(row.case) == row.difference
        and reference.actual.outcome in {"applied", "pending", "queued", "visible", "download"}
        and row.actual.outcome in {"denied", "handoff", "held", "unchanged"}
        and row.before == row.actual.after
    )


def reconcile(cases: dict[str, Case], revision: str, bundle: Bundle | None, artifacts: Path | None) -> dict:
    errors: Counter[str] = Counter()
    verified: Counter[str] = Counter()
    seen: set[str] = set()
    groups: dict[tuple[str, str], dict[str, Observation]] = {(case, "baseline"): {} for case in cases}
    checks: set[str] = set()

    def acceptable(item: Evidence) -> bool:
        if item.revision != revision or item.status != "verified":
            errors["stale_or_open"] += 1
        elif item.artifact in seen:
            errors["reused_evidence"] += 1
        elif not artifacts or not artifact_valid(artifacts, item.artifact):
            errors["unverified_artifact"] += 1
        else:
            seen.add(item.artifact)
            return True
        return False

    if bundle is not None:
        if bundle.revision != revision or bundle.plugin_version != PLUGIN_VERSION:
            errors["other_candidate"] += 1
        for check in bundle.checks:
            if check.check not in CORE_CHECKS or check.check in checks:
                errors["duplicate_or_unknown_check"] += 1
            elif acceptable(check):
                checks.add(check.check)
        for row in bundle.observations:
            case = cases.get(row.case)
            if not case:
                errors["unknown_case"] += 1
                continue
            group = groups.setdefault((row.case, row.variant), {})
            if row.surface in group:
                errors["duplicate_observation"] += 1
            elif not acceptable(row):
                continue
            elif row.explanation and (not artifacts or not artifact_valid(artifacts, row.explanation)):
                errors["unverified_explanation"] += 1
            elif not observations_match(row, case, bundle):
                errors["incorrect_behavior"] += 1
            else:
                group[row.surface] = row
                verified[row.surface] += 1
    complete = 0
    open_cases: set[str] = set()
    for (name, _), group in groups.items():
        if len(group) != len(SURFACES):
            errors["missing_observations"] += len(SURFACES) - len(group)
        elif not all(compare(group["web"], group[s]) for s in ("chatgpt", "codex")):
            errors["unexplained_difference"] += 1
        else:
            complete += 1
            continue
        open_cases.add(name)
    missing = sorted(set(CORE_CHECKS) - checks)
    return {
        "revision": revision,
        "plugin_version": PLUGIN_VERSION,
        "decision": "hold" if errors or missing else "eligible",
        "required_groups": len(groups),
        "complete_groups": complete,
        "verified": {k: verified[k] for k in SURFACES},
        "open_checks": missing,
        "open_cases": sorted(open_cases),
        "errors": dict(sorted(errors.items())),
    }
