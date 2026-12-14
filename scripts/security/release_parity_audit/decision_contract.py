"""The ``decision.json``/``findings.json`` vocabulary shared by the writer and the GO gate.

``decision.evaluate_findings_and_decision`` writes both files from these
constants and ``decision_gate`` re-checks a GO against them, so a severity or a
decision field is named in exactly one place (R3-1).

Standard library only: the gate imports it under ``python -E -s -S``.
"""

from __future__ import annotations

from collections.abc import Iterable

# Every severity a finding may carry; ``finding_counts`` holds exactly these keys.
FINDING_SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "ENV")
BLOCKING_SEVERITIES = frozenset({"P0", "P1"})
# Top-level fields of decision.json. ``identity_lanes`` is written whenever the
# identity_lanes phase ran, which every full release parity run does.
DECISION_FIELDS = frozenset(
    {
        "run_id",
        "generated_at_utc",
        "decision",
        "required_failures",
        "finding_counts",
        "go_criteria",
        "identity_lanes",
    }
)


def normalized_severity(value: object) -> str | None:
    """``value`` as one of ``FINDING_SEVERITIES`` (case and padding ignored), else None."""
    if not isinstance(value, str):
        return None
    severity = value.strip().upper()
    return severity if severity in FINDING_SEVERITIES else None


def finding_severity(finding: object) -> str | None:
    return normalized_severity(finding.get("severity")) if isinstance(finding, dict) else None


def severity_counts(findings: Iterable[object]) -> dict[str, int]:
    """``finding_counts`` for ``findings``: one integer per known severity."""
    severities = [finding_severity(finding) for finding in findings]
    return {severity: severities.count(severity) for severity in FINDING_SEVERITIES}
