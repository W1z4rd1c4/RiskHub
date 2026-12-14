"""Enforce a full release parity run's GO decision from its artifact directory.

Workflows run this with ``if: always()`` after the audit step, so the decision,
the P0/P1 finding ids and their one-line reasons reach the job log and step
summary even when the audit failed or its artifact cannot be downloaded
(R1-CI-4). Only GO exits 0, and only when nothing else in the evidence
contradicts it (R3-1): ``findings.json`` holds no finding at all, and
``decision.json`` carries only the fields the writer emits, with
``required_failures`` 0, every ``finding_counts`` entry 0 and identity lanes
whose matrix is complete with no blocking lane. A missing or malformed decision,
a missing counter, a finding whose severity is not one of
``decision_contract.FINDING_SEVERITIES`` (compared case-insensitively), or a JSON
object that repeats a key (the later value would otherwise silently win), fails
closed.

Standard library only: the gate runs with the runner's plain ``python3``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from release_parity_audit.decision_contract import (
    BLOCKING_SEVERITIES,
    DECISION_FIELDS,
    FINDING_SEVERITIES,
    finding_severity,
    severity_counts,
)
from release_parity_audit.reporting import release_decision_summary_lines, summary_markdown
from release_parity_audit.strict_json import DuplicateKeyError, loads_unique


def _read_json(path: Path) -> tuple[object | None, str | None]:
    try:
        return loads_unique(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, f"{path.name} was not written"
    except DuplicateKeyError as exc:
        return None, f"{path.name} repeats key {exc.key!r}"
    except (OSError, UnicodeError, ValueError) as exc:
        return None, f"{path.name} is unreadable ({type(exc).__name__})"


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _go_contradictions(decision: dict[str, object], findings: list[object]) -> list[str]:
    """Why a GO ``decision`` is contradicted by its own fields or by ``findings``."""
    errors: list[str] = []
    counts = severity_counts(findings)
    blocking = sum(counts[severity] for severity in BLOCKING_SEVERITIES)
    if blocking:
        errors.append(f"decision GO contradicts {blocking} P0/P1 finding(s) in findings.json")
    other = sum(counts.values()) - blocking
    if other:
        errors.append(f"decision GO contradicts {other} P2/ENV finding(s) in findings.json")
    unexpected = sorted(set(decision) - DECISION_FIELDS)
    if unexpected:
        errors.append("decision GO carries unexpected field(s): " + ", ".join(unexpected))
    required_failures = decision.get("required_failures")
    if not _is_count(required_failures) or required_failures != 0:
        errors.append("decision GO needs required_failures 0")
    finding_counts = decision.get("finding_counts")
    if (
        not isinstance(finding_counts, dict)
        or set(finding_counts) != set(FINDING_SEVERITIES)
        or any(not _is_count(value) or value != 0 for value in finding_counts.values())
    ):
        errors.append("decision GO needs finding_counts of 0 for exactly " + ", ".join(FINDING_SEVERITIES))
    lanes = decision.get("identity_lanes")
    if (
        not isinstance(lanes, dict)
        or lanes.get("blocking_lanes") != []
        or lanes.get("matrix_complete") is not True
        or lanes.get("release_acceptable") is not True
    ):
        errors.append(
            "decision GO needs identity_lanes with no blocking_lanes, matrix_complete true "
            "and release_acceptable true"
        )
    return errors


def gate_lines(artifact_root: Path) -> tuple[list[str], bool]:
    """Summary lines for the run in ``artifact_root`` and whether it is GO."""
    decision, decision_error = _read_json(artifact_root / "decision.json")
    findings, findings_error = _read_json(artifact_root / "findings.json")
    errors = [error for error in (decision_error, findings_error) if error]
    if decision_error is None and not isinstance(decision, dict):
        errors.append("decision.json is not a JSON object")
    if findings_error is None and not isinstance(findings, list):
        errors.append("findings.json is not a JSON array")
    if errors:
        decision = {"decision": "MISSING" if decision_error else "INVALID"}
    if not errors and isinstance(findings, list):
        unknown = sum(1 for item in findings if finding_severity(item) is None)
        if unknown:
            errors.append(
                f"findings.json carries {unknown} finding(s) with an unknown severity "
                f"(expected one of {', '.join(FINDING_SEVERITIES)})"
            )
    if not errors and isinstance(decision, dict) and decision.get("decision") == "GO" and isinstance(findings, list):
        errors.extend(_go_contradictions(decision, findings))
    lines = release_decision_summary_lines(decision, findings)
    lines.extend(f"Evidence error: {error}" for error in errors)
    is_go = not errors and isinstance(decision, dict) and decision.get("decision") == "GO"
    return lines, is_go


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument(
        "--step-summary",
        default="",
        help="Append the summary as Markdown here (for example $GITHUB_STEP_SUMMARY); empty skips it.",
    )
    args = parser.parse_args(argv)

    lines, is_go = gate_lines(args.artifact_root)
    print("\n".join(lines))
    if args.step_summary.strip():
        with Path(args.step_summary).open("a", encoding="utf-8") as stream:
            stream.write(summary_markdown(lines, title="Release parity decision"))
    if not is_go:
        print(f"Release blocked: parity decision is {lines[0].split(': ', 1)[1]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
