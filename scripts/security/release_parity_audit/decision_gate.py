"""Enforce a full release parity run's GO decision from its artifact directory.

Workflows run this with ``if: always()`` after the audit step, so the decision,
the P0/P1 finding ids and their one-line reasons reach the job log and step
summary even when the audit failed or its artifact cannot be downloaded
(R1-CI-4). Only GO exits 0, and only when ``findings.json`` holds no P0/P1
finding; a missing or malformed decision, or a JSON object that repeats a key
(the later value would otherwise silently win), fails closed.

Standard library only: the gate runs with the runner's plain ``python3``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from release_parity_audit.reporting import release_decision_summary_lines, summary_markdown

BLOCKING_SEVERITIES = frozenset({"P0", "P1"})


class _DuplicateKey(ValueError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(key)
        result[key] = value
    return result


def _read_json(path: Path) -> tuple[object | None, str | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object), None
    except FileNotFoundError:
        return None, f"{path.name} was not written"
    except _DuplicateKey as exc:
        return None, f"{path.name} repeats key {exc.key!r}"
    except (OSError, UnicodeError, ValueError) as exc:
        return None, f"{path.name} is unreadable ({type(exc).__name__})"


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
    if not errors and isinstance(decision, dict) and decision.get("decision") == "GO" and isinstance(findings, list):
        blocking = [item for item in findings if isinstance(item, dict) and item.get("severity") in BLOCKING_SEVERITIES]
        if blocking:
            errors.append(f"decision GO contradicts {len(blocking)} P0/P1 finding(s) in findings.json")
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
