"""Validate the RiskHub workflow inventory and reconcile an isolated release evidence bundle."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from fastapi.routing import APIRoute, iter_route_contexts

from app.api.v1.router import api_router
from app.integrations.mcp.catalog import MODES, Operation, operations

JOURNEYS = Path(__file__).resolve().parents[2] / "docs" / "security" / "mcp-journeys.csv"
SURFACES = ("web", "chatgpt", "codex")
BRANCHES = ("expected", "boundary")
TICKETS = frozenset(map(str, range(356, 404)))
COMPARABLE = ("actor", "profile", "environment", "state", "difference", "result", "effects")
# PUT remains a compatibility alias for the PATCH implementation.
ALIASES = {("PUT", "/kris/{kri_id}"): ("update_kri", "replace_kri")}


@dataclass(frozen=True)
class Journey:
    story: str
    journey: str
    actor: str
    expected: str
    boundary: str


def journeys() -> list[Journey]:
    with JOURNEYS.open(encoding="utf-8", newline="") as stream:
        return [Journey(**row) for row in csv.DictReader(stream)]


def inventory_errors(entries: Iterable[Operation], stories: list[Journey]) -> list[str]:
    routes = [
        ((method, route.path), route.original_route.name)
        for route in iter_route_contexts(api_router.routes)
        if isinstance(route.original_route, APIRoute)
        for method in route.methods or ()
        if method not in {"HEAD", "OPTIONS"}
    ]
    mounted = Counter(key for key, _ in routes)
    names = dict(routes)
    mapped: Counter[tuple[str, str]] = Counter()
    seen: set[str] = set()
    errors = []
    for op in entries:
        mapped[op.method, op.path] += 1
        if op.key in seen or op.mode not in MODES or op.ticket not in TICKETS:
            errors.append(f"Invalid operation {op.key}")
        key = op.method, op.path
        if names.get(key) != op.action and ALIASES.get(key) != (names.get(key), op.action):
            errors.append(f"Action does not match endpoint {op.key}")
        if (
            op.module == "health" or any(word in op.action for word in ("mock_login", "demo_login"))
        ) and op.mode != "internal":
            errors.append(f"Internal operation exposed {op.key}")
        seen.add(op.key)
        if op.mode in {"read", "export"} and op.method != "GET":
            errors.append(f"Unsafe read mapping {op.key}")
    for method, path in sorted(mounted.keys() | mapped.keys()):
        if mounted[method, path] != 1 or mapped[method, path] != 1:
            errors.append(f"Unmatched or duplicate operation {method} {path}")
    if Counter(row.story for row in stories) != Counter(map(str, range(1, 65))):
        errors.append("Expected one journey per numbered story in issue 355")
    for row in stories:
        if not all(s.strip() for s in (row.actor, row.journey, row.expected, row.boundary)):
            errors.append(f"Missing actor or comparison for story {row.story}")
    return errors


def required_cases(entries: Iterable[Operation], stories: Iterable[Journey]) -> set[str]:
    """The minimum checks. Reviewers must expand the applicable permission and state branches."""
    keys = [f"story-{row.story}" for row in stories]
    keys.extend(op.key for op in entries if op.mode != "internal")
    return {f"{key}/{branch}" for key in keys for branch in BRANCHES}


def evidence_errors(cases: set[str], revision: str, observations: list[dict[str, str]]) -> list[str]:
    """Require comparable observations on every surface, including expected refusals."""
    errors: list[str] = []
    comparisons: dict[tuple[str, str], dict[str, dict[str, str]]] = {(case, "baseline"): {} for case in cases}
    for pos, row in enumerate(observations, start=1):
        if not isinstance(row, dict) or not all(isinstance(v, str) and v.strip() for v in row.values()):
            errors.append(f"Invalid entry {pos}")
            continue
        case, surface = row.get("case", ""), row.get("surface", "")
        if case not in cases or surface not in SURFACES:
            errors.append(f"Unexpected entry {pos}")
            continue
        if row.get("revision") != revision or row.get("status") != "verified":
            errors.append(f"Stale or open entry {pos}")
            continue
        if not {*COMPARABLE, "version", "evidence"} <= row.keys():
            errors.append(f"Missing comparison details at entry {pos}")
            continue
        group = comparisons.setdefault((case, row.get("variant", "baseline")), {})
        if surface in group:
            errors.append(f"Duplicate entry {pos}")
        else:
            group[surface] = row
    for (case, variant), group in sorted(comparisons.items()):
        for surface in SURFACES:
            if surface not in group:
                errors.append(f"Open comparison {case} ({variant}) on {surface}")
        for key in COMPARABLE:
            if len({row[key] for row in group.values()}) > 1:
                errors.append(f"Inconsistent {key} for {case} ({variant})")
        if len({row["evidence"] for row in group.values()}) != len(group):
            errors.append(f"Missing independent evidence for {case} ({variant})")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--revision", help="Full candidate commit SHA")
    parser.add_argument("--cases", action="store_true", help="Print required case names")
    args = parser.parse_args()
    entries, stories = operations(), journeys()
    errors = inventory_errors(entries, stories)
    cases = required_cases(entries, stories)
    if args.cases:
        print("\n".join(sorted(cases)))
    if args.evidence or args.revision:
        if not args.evidence or not re.fullmatch(r"[a-f0-9]{40}", args.revision or ""):
            parser.error("Provide --evidence and the full --revision together")
        observations = json.loads(args.evidence.read_text(encoding="utf-8"))
        if not isinstance(observations, list):
            parser.error("Expected an array of comparison records")
        errors.extend(evidence_errors(cases, args.revision, observations))
    if errors:
        print("\n".join(errors[:20]))
        print(f"{len(errors)} coverage errors")
        return 1
    print(f"{len(entries)} operations, {len(stories)} stories, {len(cases)} minimum cases")
    if not args.evidence:
        print("Inventory only. Live client verification remains open.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
