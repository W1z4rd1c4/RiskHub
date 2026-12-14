from __future__ import annotations

from pathlib import Path
from typing import Any

from release_parity_audit.decision_contract import BLOCKING_SEVERITIES, finding_severity
from release_parity_audit.types import CommandResult


def build_run_status(
    *,
    run_id: str,
    generated_at_utc: str,
    decision: dict[str, Any],
    required_failures: int,
    artifact_root: Path,
    matrix_path: Path,
    identity_lanes: dict[str, Any] | None = None,
    scope: str = "full_release_parity",
) -> dict[str, Any]:
    status: dict[str, Any] = {
        "run_id": run_id,
        "generated_at_utc": generated_at_utc,
        "status": "complete",
        "scope": scope,
        "decision": decision.get("decision", "UNKNOWN"),
        "required_failures": required_failures,
        "artifact_root": str(artifact_root),
        "matrix": str(matrix_path),
    }
    if identity_lanes is not None:
        status["identity_lanes"] = dict(identity_lanes.get("statuses", {}))
        status["identity_lanes_blocking"] = list(identity_lanes.get("blocking_lanes", []))
        status["identity_lanes_matrix_complete"] = identity_lanes.get("matrix_complete")
    return status


def identity_lane_report_lines(identity_lanes: dict[str, Any], evidence_path: Path) -> list[str]:
    """Per-lane status table that release notes can cite verbatim."""
    lines = [
        "## Identity Deployment-Method Lanes",
        "",
        f"- Contract: {identity_lanes.get('contract')} (one method per installation, never mixed).",
        f"- Owner omissions: {identity_lanes.get('owner_amendment')}: real Entra tenant journeys and "
        "Linux runtime journeys are `SKIPPED_BY_OWNER`, which is not PASS and not verified support.",
        f"- Matrix complete: `{identity_lanes.get('matrix_complete')}`; release acceptable: "
        f"`{identity_lanes.get('release_acceptable')}`",
        f"- Negative-network results: `{identity_lanes.get('negative_network_results_dir')}` "
        f"(`{identity_lanes.get('negative_network_schema')}`)",
        f"- Lane evidence: `{evidence_path}`",
        "",
        "| Lane | Status | Mandatory | Blocks release | Non-passing checks |",
        "| --- | --- | --- | --- | --- |",
    ]
    for lane in identity_lanes.get("lanes", []):
        non_passing = [
            f"{check['id']}={check['status']}"
            for check in lane.get("checks", [])
            if check.get("status") != "PASS"
        ]
        lines.append(
            f"| `{lane['id']}` | {lane['status']} | {'yes' if lane.get('mandatory') else 'no'} | "
            f"{'yes' if lane.get('blocks_release') else 'no'} | {', '.join(non_passing) or '-'} |"
        )
    return lines


_SUMMARY_REASON_LIMIT = 240
# Negative-network result fields echoed into job logs (all non-secret evidence).
_NEGATIVE_NETWORK_SUMMARY_FIELDS: tuple[tuple[str, str], ...] = (
    ("schema", "schema"),
    ("status", "status_reported"),
    ("candidate_git_sha", "candidate_git_sha"),
    ("mfa_policy", "mfa_policy"),
    ("microsoft_attempts", "microsoft_identity_connection_attempts"),
    ("exit_code", "exit_code"),
    ("observed_events", "observed_events"),
)


def _one_line(value: object, limit: int = _SUMMARY_REASON_LIMIT) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _joined(value: object) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{key}={_joined(item)}" for key, item in value.items()) or "-"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "-"
    return "-" if value is None else str(value)


def _negative_network_summary_lines(details: dict[str, Any]) -> list[str]:
    fields = " ".join(f"{label}={details.get(key)}" for label, key in _NEGATIVE_NETWORK_SUMMARY_FIELDS)
    return [
        f"      result: {fields}",
        f"      blocked_hosts: {_joined(details.get('blocked_hosts'))}",
        f"      journeys: {_joined(details.get('journeys'))}",
        f"      images: {_joined(details.get('images'))}",
        f"      image_ids: {_joined(details.get('image_ids'))}",
        f"      boundary: {_joined(details.get('boundary'))}",
    ]


_DECISION_SUMMARY_LIMIT = 25
# Finding fields echoed into job logs: scalar ids, codes and harness messages only.
# Nested payloads (child summaries, evidence paths, diffs) are never printed.
_FINDING_DETAIL_FIELDS = (
    "lane_status",
    "startup_path_id",
    "context_id",
    "evidence_name",
    "package",
    "container",
    "run_rc",
    "command_rc",
    "launch_rc",
    "required_failures",
    "open_high_critical_count",
    "failed_required_commands",
    "evidence_error",
    "identity_error",
    "blocking_checks",
)


def _finding_detail(finding: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in _FINDING_DETAIL_FIELDS:
        value = finding.get(key)
        if isinstance(value, list) and all(isinstance(item, str | int) for item in value):
            value = "; ".join(str(item) for item in value)
        if isinstance(value, str | int) and not isinstance(value, bool) and str(value) != "":
            parts.append(f"{key}={value}")
    return _one_line(" ".join(parts))


def release_decision_summary_lines(
    decision: object,
    findings: object,
    *,
    limit: int = _DECISION_SUMMARY_LIMIT,
) -> list[str]:
    """The decision, each P0/P1 finding id with a one-line reason, and lane statuses.

    Secret-free by construction: only finding ids, summaries and the allowlisted
    scalar fields above are printed (R1-CI-4).
    """
    payload = decision if isinstance(decision, dict) else {}
    items = findings if isinstance(findings, list) else []
    blocking = [item for item in items if finding_severity(item) in BLOCKING_SEVERITIES]
    lines = [
        f"Release parity decision: {_one_line(payload.get('decision', 'UNKNOWN'), 40)}",
        f"Blocking findings (P0/P1): {len(blocking)}",
    ]
    for finding in blocking[:limit]:
        reason = _one_line(finding.get("summary", ""))
        lines.append(f"- {_one_line(finding.get('id'), 120)}" + (f": {reason}" if reason else ""))
        detail = _finding_detail(finding)
        if detail:
            lines.append(f"    {detail}")
    if len(blocking) > limit:
        lines.append(f"- ... and {len(blocking) - limit} more P0/P1 findings (see findings.json)")
    lanes = payload.get("identity_lanes")
    statuses = lanes.get("statuses") if isinstance(lanes, dict) else None
    if isinstance(statuses, dict) and statuses:
        lines.append(
            "Identity lanes: "
            + _one_line(", ".join(f"{lane}={status}" for lane, status in statuses.items()), 400)
        )
    return lines


def summary_markdown(lines: list[str], *, title: str) -> str:
    """Lines as a GitHub step-summary section (fences in values are defused)."""
    fence = "`" * 3
    body = "\n".join(line.replace(fence, "` ` `") for line in lines)
    return f"### {title}\n\n{fence}text\n{body}\n{fence}\n"


def identity_lane_summary_lines(identity_lanes: dict[str, Any] | None) -> list[str]:
    """Concise, secret-free lane evidence for job logs: statuses, checks and native results.

    Only statuses, check ids, single-line reasons of non-passing checks and the
    negative-network result fields are printed; secret values and file contents never are.
    """
    lanes = identity_lanes or {}
    lines = [
        "Identity lanes (ADR-019 section 5): "
        f"candidate={lanes.get('candidate_git_sha')} matrix_complete={lanes.get('matrix_complete')} "
        f"release_acceptable={lanes.get('release_acceptable')}"
    ]
    if not lanes.get("lanes"):
        lines.append("  no identity lane evidence was recorded")
    for lane in lanes.get("lanes", []):
        lines.append(
            f"- {lane.get('id')}: {lane.get('status')} "
            f"(mandatory={lane.get('mandatory')}, blocks_release={lane.get('blocks_release')})"
        )
        for check in lane.get("checks", []):
            status = check.get("status")
            reason = "" if status == "PASS" else f" - {_one_line(check.get('reason', ''))}"
            lines.append(f"    {check.get('id')}: {status}{reason}")
            if check.get("id") == "negative_network" and check.get("details"):
                lines.extend(_negative_network_summary_lines(dict(check["details"])))
    return lines


def identity_lane_summary_markdown(lines: list[str]) -> str:
    """The lane summary as a GitHub step-summary section."""
    return summary_markdown(lines, title="Identity lane evidence")


def build_identity_lanes_report(
    *,
    run_id: str,
    baseline: dict[str, Any],
    identity_lanes: dict[str, Any],
    evidence_path: Path,
) -> str:
    lines = [
        f"# Release Parity Identity Lanes ({run_id})",
        "",
        "- Scope: identity deployment-method lanes only; this run makes no release GO decision.",
        f"- Baseline branch: `{baseline.get('git_branch')}`",
        f"- Baseline git SHA: `{baseline.get('git_sha')}`",
        "",
        *identity_lane_report_lines(identity_lanes, evidence_path),
    ]
    return "\n".join(lines) + "\n"


def build_report(
    *,
    run_id: str,
    decision: dict[str, Any],
    required_failures: int,
    baseline: dict[str, Any],
    findings: list[dict[str, Any]],
    artifact_root: Path,
    fingerprints_dir: Path,
    deps_dir: Path,
    ui_dir: Path,
    identity_lanes: dict[str, Any] | None = None,
) -> str:
    report_lines = [
        f"# Release Parity Audit ({run_id})",
        "",
        "## Result",
        f"- Decision: **{decision.get('decision', 'UNKNOWN')}**",
        f"- Required command failures: `{required_failures}`",
        f"- Baseline branch: `{baseline.get('git_branch')}`",
        f"- Baseline git SHA: `{baseline.get('git_sha')}`",
        "",
        "## Parity Matrix",
        f"- Startup inventory: `{artifact_root / 'startup-paths.json'}`",
        f"- Runtime fingerprints: `{fingerprints_dir / 'runtime.json'}`",
        f"- Toolchain fingerprint: `{fingerprints_dir / 'toolchain.json'}`",
        f"- Startup preflight: `{fingerprints_dir / 'startup-preflight.json'}`",
        f"- Launch-failure analysis: `{fingerprints_dir / 'launch-failure-analysis.json'}`",
        f"- Dependency diffs: `{deps_dir / 'diffs.json'}`",
        f"- UI parity: `{ui_dir / 'parity.json'}`",
        f"- Command matrix: `{artifact_root / 'matrix.json'}`",
        f"- Run status: `{artifact_root / 'run_status.json'}`",
        "",
    ]
    if identity_lanes is not None:
        report_lines.extend(
            identity_lane_report_lines(identity_lanes, fingerprints_dir / "identity-lanes.json")
        )
        report_lines.append("")
    report_lines.append("## Findings")
    if not findings:
        report_lines.append("- No unexpected parity mismatches were detected.")
    else:
        for finding in findings:
            report_lines.append(f"- `{finding['id']}` [{finding['severity']}] {finding['summary']}")
            if finding["severity"] in BLOCKING_SEVERITIES:
                report_lines.append("  - Release impact: blocks GO.")
            elif finding["severity"] == "ENV":
                report_lines.append(
                    "  - Release impact: invalidates this host as release evidence until rerun on a clean "
                    "environment."
                )

    report_lines.extend(["", "## Remediation Queue"])
    remediation = [finding for finding in findings if finding["severity"] in {"P1", "P2", "P0"}]
    if not remediation:
        report_lines.append("- None.")
    else:
        for idx, finding in enumerate(remediation, start=1):
            report_lines.append(f"{idx}. `{finding['id']}` ({finding['severity']})")
            report_lines.extend(_remediation_lines(finding))

    report_lines.extend(
        [
            "",
            "## Evidence Map",
            "- `scripts/dev.sh:295`, `scripts/dev.sh:313`",
            "- `scripts/dev.sh:231`, `scripts/dev.sh:233`",
            "- `backend/requirements.txt:1`, `backend/requirements-runtime.txt:1`, `backend/requirements-db.txt:1`",
            "- `backend/Dockerfile:7`, `backend/Dockerfile:25`",
            "- `frontend/Dockerfile:7`, `frontend/Dockerfile:16`",
            "- `.github/workflows/e2e.yml:39`, `.github/workflows/e2e.yml:45`, `.github/workflows/e2e.yml:55`",
            "- `backend/app/api/v1/endpoints/auth/config.py:13`, `frontend/src/pages/LoginPage.tsx:327`",
            "- `backend/app/core/config.py:15`, `backend/app/api/v1/endpoints/health.py:61`",
            (
                "- `scripts/security/run_prod_readiness_audit_local.sh:246`, "
                "`docs/security/reports/prod-readiness-deep-audit-2026-02-22.md:17`"
            ),
        ]
    )

    return "\n".join(report_lines) + "\n"


def matrix_payload(command_results: list[CommandResult]) -> list[dict[str, Any]]:
    return [entry.to_json() for entry in command_results]


def _remediation_lines(finding: dict[str, Any]) -> list[str]:
    if str(finding["id"]).startswith("P1-identity-lane-"):
        return [
            "   - Fix: make the lane's own-method render/admission/regression checks pass, or supply the "
            "missing per-lane evidence (for native Docker lanes: the negative-network result file).",
            "   - Guard: a skipped or blocked lane is never PASS; only owner-authorized skips in "
            "non-mandatory lanes may stand (ADR-019 section 5).",
        ]
    if finding["id"] == "P2-dev-frontend-nonreproducible-install":
        return [
            (
                "   - Fix: switch `scripts/dev.sh` frontend bootstrap from `npm install` to `npm ci` when "
                "lockfile is present."
            ),
            "   - Guard: add a script-contract test asserting lockfile-respecting install path.",
        ]
    if finding["id"] == "P2-node-major-mismatch":
        expected_major = finding.get("expected_node_major")
        if expected_major is None:
            fix = (
                "   - Fix: align host Node to CI/Docker baseline major from workflow config for release-critical "
                "validation runs."
            )
        else:
            fix = (
                "   - Fix: align host Node to CI/Docker baseline major "
                f"({expected_major}) for release-critical validation runs."
            )
        return [
            fix,
            "   - Guard: enforce `.nvmrc`/`.node-version` + preflight version check in startup scripts.",
        ]
    if finding["id"] == "P1-ui-parity-mismatch":
        return [
            "   - Fix: align auth/profile inputs and frontend build/runtime mode before comparing screenshots.",
            "   - Guard: add a deterministic UI parity smoke scenario with fixed auth mode and seed data.",
        ]
    if str(finding["id"]).startswith("P1-startup-path-failed-"):
        return [
            "   - Fix: repair startup path command and ensure it reaches healthy backend/frontend state.",
            "   - Guard: add script-level smoke checks for each startup entrypoint before release cut.",
        ]
    if finding["severity"] == "ENV":
        return [
            (
                "   - Fix: clean the host environment or provide the missing prerequisite, then rerun parity on a "
                "valid evidence host."
            ),
            (
                "   - Guard: preserve the startup preflight gate and launch-failure classification to prevent false "
                "product blockers."
            ),
        ]
    if finding["severity"] == "P1":
        return [
            "   - Fix: pin backend runtime dependencies for release reproducibility and rebuild release image.",
            "   - Guard: add backend dependency parity gate comparing local lock set vs image lock set.",
        ]
    if finding["severity"] == "P0":
        return [
            "   - Fix: ensure runtime and artifact baselines resolve to selected release commit.",
            "   - Guard: embed and verify git SHA in runtime health metadata.",
        ]
    return ["   - Fix: resolve mismatch and rerun parity audit."]
