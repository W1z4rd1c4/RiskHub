"""R1-CI-4: every full release parity run prints its decision and blocking findings.

Hosted parity artifacts can be impossible to download, so the decision, the
P0/P1 finding ids and one-line reasons must reach the job log and step summary.
"""

from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SECURITY_SCRIPTS = REPO_ROOT / "scripts" / "security"
if str(SECURITY_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SECURITY_SCRIPTS))

REPORTING = importlib.import_module("release_parity_audit.reporting")
CLI = importlib.import_module("release_parity_audit.cli")
GATE = importlib.import_module("release_parity_audit.decision_gate")
DECISION = importlib.import_module("release_parity_audit.decision")

SECRET = "phase500-test-entra-client-secret"
BLOCKING = [
    {
        "id": "P1-prod-readiness-evidence-invalid",
        "severity": "P1",
        "summary": "Production-readiness evidence is missing or invalid.",
        "run_rc": 1,
        "evidence_error": "production-readiness run status did not pass",
        "failed_required_commands": ["p2_deploy_cli_init"],
        "child_summary": {"note": SECRET},
    },
    {
        "id": "P1-identity-lane-custom-docker-required-fail",
        "severity": "P1",
        "summary": "Identity lane custom-docker-required is FAIL; it is not release evidence.",
        "lane_status": "FAIL",
        "blocking_checks": ["negative_network=FAIL: no internal_dependencies\nsecond line"],
    },
    {"id": "P2-node-major-mismatch", "severity": "P2", "summary": "not blocking"},
    {"id": "ENV-dev-sh-node-runtime-unavailable", "severity": "ENV", "summary": "host"},
]


def _decision(value: str = "NO-GO") -> dict[str, object]:
    return {
        "decision": value,
        "identity_lanes": {
            "statuses": {"entra-docker": "PASS", "custom-docker-required": "FAIL"},
            "matrix_complete": True,
            "release_acceptable": False,
        },
    }


def test_decision_summary_names_decision_blocking_ids_reasons_and_safe_details() -> None:
    lines = REPORTING.release_decision_summary_lines(_decision(), BLOCKING)
    text = "\n".join(lines)

    assert lines[0] == "Release parity decision: NO-GO"
    assert lines[1] == "Blocking findings (P0/P1): 2"
    assert (
        "- P1-prod-readiness-evidence-invalid: Production-readiness evidence is missing or invalid."
        in lines
    )
    assert "failed_required_commands=p2_deploy_cli_init" in text
    assert "evidence_error=production-readiness run status did not pass" in text
    assert "blocking_checks=negative_network=FAIL: no internal_dependencies second line" in text
    assert "Identity lanes: entra-docker=PASS, custom-docker-required=FAIL" in text
    # Only allowlisted scalar fields are echoed: nested payloads never are.
    assert SECRET not in text
    assert "P2-node-major-mismatch" not in text and "ENV-dev-sh" not in text
    assert all("\n" not in line for line in lines)


def test_decision_summary_is_bounded_and_reports_the_remainder() -> None:
    findings = [
        {"id": f"P0-finding-{index}", "severity": "P0", "summary": "x" * 900}
        for index in range(30)
    ]
    lines = REPORTING.release_decision_summary_lines({"decision": "NO-GO"}, findings, limit=5)
    finding_lines = [line for line in lines if line.startswith("- P0-finding-")]
    assert len(finding_lines) == 5
    assert all(len(line) <= 300 for line in lines)
    assert lines[-1] == "- ... and 25 more P0/P1 findings (see findings.json)"


def test_decision_summary_of_a_go_run_and_of_malformed_input() -> None:
    assert REPORTING.release_decision_summary_lines({"decision": "GO"}, []) == [
        "Release parity decision: GO",
        "Blocking findings (P0/P1): 0",
    ]
    lines = REPORTING.release_decision_summary_lines(None, None)
    assert lines[:2] == ["Release parity decision: UNKNOWN", "Blocking findings (P0/P1): 0"]


class _FullAudit:
    def __init__(self, root: Path, decision: str) -> None:
        self.artifact_root = root
        self.decision = _decision(decision)
        self.findings = BLOCKING
        self.identity_lanes = None

    def run(self) -> None:
        return None


@pytest.mark.parametrize(("decision", "expected_rc"), [("NO-GO", 1), ("GO", 0)])
def test_full_run_always_prints_its_decision_last(
    tmp_path: Path, capsys, decision: str, expected_rc: int
) -> None:
    args = argparse.Namespace(
        run_id="full", skip_prod_readiness=False, lane_summary=False, lane_summary_file=None
    )
    rc = CLI.run_audit(args, lambda **_: _FullAudit(tmp_path / "full", decision))
    out = capsys.readouterr().out.splitlines()
    assert rc == expected_rc
    assert out[0] == str(tmp_path / "full")
    assert out[1] == f"Release parity decision: {decision}"
    assert "- P1-identity-lane-custom-docker-required-fail: " + BLOCKING[1]["summary"] in out


def test_lane_summary_file_of_a_full_run_carries_the_decision(tmp_path: Path, capsys) -> None:
    summary_file = tmp_path / "summary.md"
    args = argparse.Namespace(
        run_id="full", skip_prod_readiness=False, lane_summary=True, lane_summary_file=summary_file
    )
    assert CLI.run_audit(args, lambda **_: _FullAudit(tmp_path / "full", "NO-GO")) == 1
    out = capsys.readouterr().out
    # The decision block is printed once, after the lane evidence.
    assert out.count("Release parity decision: NO-GO") == 1
    assert out.index("Identity lanes (ADR-019 section 5)") < out.index("Release parity decision")
    written = summary_file.read_text(encoding="utf-8")
    assert "### Identity lane evidence" in written
    assert "### Release parity decision" in written
    assert "P1-prod-readiness-evidence-invalid" in written


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_lane_summary_file_is_rejected_before_the_audit_runs(
    monkeypatch, capsys, value: str
) -> None:
    # riskhub-audit-shell runs `env -i`, so "$GITHUB_STEP_SUMMARY" can expand to "";
    # Path("") is ".", which used to raise IsADirectoryError after a 14-minute run.
    monkeypatch.setattr(CLI, "ReleaseParityAudit", lambda **_: pytest.fail("audit must not run"))
    monkeypatch.setattr(sys, "argv", ["parity", "--lane-summary", "--lane-summary-file", value])
    with pytest.raises(SystemExit) as raised:
        CLI.main()
    assert raised.value.code == 2
    assert "--lane-summary-file needs a file path" in capsys.readouterr().err


def test_directory_lane_summary_file_is_rejected(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["parity", "--lane-summary-file", str(tmp_path)])
    with pytest.raises(SystemExit) as raised:
        CLI.parse_args()
    assert raised.value.code == 2
    assert "is a directory" in capsys.readouterr().err


def _go_decision() -> dict[str, object]:
    """A GO decision.json as ``decision.evaluate_findings_and_decision`` writes it."""
    return {
        "run_id": "full",
        "generated_at_utc": "2026-12-14T00:00:00+00:00",
        "decision": "GO",
        "required_failures": 0,
        "finding_counts": {"P0": 0, "P1": 0, "P2": 0, "ENV": 0},
        "go_criteria": "No unresolved P0/P1 findings",
        "identity_lanes": {
            "statuses": {"entra-docker": "SKIPPED_BY_OWNER", "custom-docker-required": "PASS"},
            "blocking_lanes": [],
            "owner_skipped_lanes": ["entra-docker"],
            "owner_amendment": "#208 owner amendment 2026-09-26",
            "matrix_complete": True,
            "release_acceptable": True,
        },
    }


def _write_results(root: Path, decision: str | None, findings: object = BLOCKING) -> None:
    root.mkdir(parents=True)
    if decision is not None:
        payload = _go_decision() if decision == "GO" else _decision(decision)
        (root / "decision.json").write_text(json.dumps(payload), encoding="utf-8")
    (root / "findings.json").write_text(json.dumps(findings), encoding="utf-8")


def _gate_go(tmp_path: Path, decision: dict[str, object], findings: object) -> tuple[int, str]:
    root = tmp_path / "seeded"
    root.mkdir()
    (root / "decision.json").write_text(json.dumps(decision), encoding="utf-8")
    (root / "findings.json").write_text(json.dumps(findings), encoding="utf-8")
    lines, is_go = GATE.gate_lines(root)
    return (0 if is_go else 1), "\n".join(lines)


def _with(path: tuple[str, ...], value: object) -> dict[str, object]:
    decision = json.loads(json.dumps(_go_decision()))
    target = decision
    for key in path[:-1]:
        target = target[key]
    if value is _DROP:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return decision


_DROP = object()


@pytest.mark.parametrize(
    ("path", "value", "fragment"),
    [
        (("finding_counts",), {"P0": 2, "P1": 1, "P2": 0, "ENV": 0}, "finding_counts"),
        (("finding_counts", "P2"), 1, "finding_counts"),
        (("finding_counts", "ENV"), 1, "finding_counts"),
        (("finding_counts", "P1"), "0", "finding_counts"),
        (("finding_counts", "P0"), False, "finding_counts"),
        (("finding_counts", "p1"), 3, "finding_counts"),
        (("finding_counts", "P0"), _DROP, "finding_counts"),
        (("finding_counts",), _DROP, "finding_counts"),
        (("finding_counts",), [0, 0], "finding_counts"),
        (("required_failures",), 3, "required_failures"),
        (("required_failures",), True, "required_failures"),
        (("required_failures",), "0", "required_failures"),
        (("required_failures",), _DROP, "required_failures"),
        (("identity_lanes", "blocking_lanes"), ["custom-docker-required"], "identity_lanes"),
        (("identity_lanes", "blocking_lanes"), "custom-docker-required", "identity_lanes"),
        (("identity_lanes", "blocking_lanes"), _DROP, "identity_lanes"),
        (("identity_lanes", "matrix_complete"), False, "identity_lanes"),
        (("identity_lanes", "matrix_complete"), "true", "identity_lanes"),
        (("identity_lanes", "release_acceptable"), False, "identity_lanes"),
        (("identity_lanes", "release_acceptable"), 1, "identity_lanes"),
        (("identity_lanes",), _DROP, "identity_lanes"),
        (("identity_lanes",), [], "identity_lanes"),
        (("identity_lanes_blocking",), ["custom-docker-required"], "identity_lanes_blocking"),
    ],
)
def test_decision_gate_refuses_go_whose_own_fields_contradict_it(
    tmp_path: Path, path: tuple[str, ...], value: object, fragment: str
) -> None:
    """Seeded bypass (R3-1): GO is admitted only when every counter/list decision.json carries is clean."""
    rc, text = _gate_go(tmp_path, _with(path, value), [])
    assert rc == 1
    assert any(line.startswith("Evidence error: decision GO") and fragment in line for line in text.splitlines()), text


@pytest.mark.parametrize(
    ("finding", "fragment"),
    [
        ({"id": "P1-lowercase", "severity": "p1", "summary": "lower-case P1"}, "P0/P1 finding"),
        ({"id": "P0-padded", "severity": " P0 ", "summary": "padded P0"}, "P0/P1 finding"),
        ({"id": "P2-x", "severity": "P2", "summary": "conditional"}, "P2/ENV finding"),
        ({"id": "ENV-x", "severity": "env", "summary": "host"}, "P2/ENV finding"),
        ({"id": "P3-x", "severity": "P3", "summary": "unknown"}, "unknown severity"),
        ({"id": "no-severity", "summary": "missing"}, "unknown severity"),
        ({"id": "null", "severity": None}, "unknown severity"),
        ("P1-not-an-object", "unknown severity"),
    ],
)
def test_decision_gate_normalises_finding_severities_and_fails_closed_on_unknown(
    tmp_path: Path, finding: object, fragment: str
) -> None:
    """Seeded bypass (R3-1): a lower-case or unknown severity must not slip past GO."""
    rc, text = _gate_go(tmp_path, _go_decision(), [finding])
    assert rc == 1
    assert any(line.startswith("Evidence error: ") and fragment in line for line in text.splitlines()), text


def test_decision_summary_lists_a_lower_case_p1_as_blocking() -> None:
    lines = REPORTING.release_decision_summary_lines(
        {"decision": "NO-GO"}, [{"id": "P1-lowercase", "severity": "p1", "summary": "lower-case"}]
    )
    assert lines[1] == "Blocking findings (P0/P1): 1"
    assert "- P1-lowercase: lower-case" in lines


def test_decision_gate_refuses_unknown_severity_whatever_the_decision(tmp_path: Path) -> None:
    root = tmp_path / "unknown"
    _write_results(root, "NO-GO", findings=[{"id": "x", "severity": "CRITICAL"}])
    lines, is_go = GATE.gate_lines(root)
    assert not is_go
    assert any("unknown severity" in line for line in lines)


def test_decision_gate_prints_blocking_findings_and_fails_closed(tmp_path: Path, capsys) -> None:
    root = tmp_path / "release-parity-audit-1-1"
    _write_results(root, "NO-GO")
    step_summary = tmp_path / "step.md"
    step_summary.write_text("earlier\n", encoding="utf-8")

    assert GATE.main(["--artifact-root", str(root), "--step-summary", str(step_summary)]) == 1
    captured = capsys.readouterr()
    assert "Release parity decision: NO-GO" in captured.out
    assert "- P1-prod-readiness-evidence-invalid: " in captured.out
    assert "Release blocked: parity decision is NO-GO" in captured.err
    written = step_summary.read_text(encoding="utf-8")
    assert written.startswith("earlier\n### Release parity decision")
    assert SECRET not in captured.out + written


def test_decision_gate_admits_only_go(tmp_path: Path, capsys) -> None:
    root = tmp_path / "go"
    _write_results(root, "GO", findings=[])
    assert GATE.main(["--artifact-root", str(root), "--step-summary", ""]) == 0
    assert "Release parity decision: GO" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("decision_text", "findings_text"),
    [
        (None, "[]"),  # the audit crashed before its decision phase
        ("{not json", "[]"),
        (json.dumps(["GO"]), "[]"),
        (json.dumps({"decision": "GO"}), "{not json"),
    ],
)
def test_decision_gate_fails_closed_on_missing_or_malformed_evidence(
    tmp_path: Path, capsys, decision_text: str | None, findings_text: str
) -> None:
    root = tmp_path / "broken"
    root.mkdir()
    if decision_text is not None:
        (root / "decision.json").write_text(decision_text, encoding="utf-8")
    (root / "findings.json").write_text(findings_text, encoding="utf-8")
    assert GATE.main(["--artifact-root", str(root)]) == 1
    captured = capsys.readouterr()
    assert "Release parity decision:" in captured.out
    assert "Release blocked" in captured.err


@pytest.mark.parametrize(
    "blocking",
    [
        {"id": "P0-secret-in-image", "severity": "P0", "summary": "secret baked into image"},
        {"id": "P1-identity-lane-custom-docker-optional-fail", "severity": "P1", "summary": "lane FAIL"},
    ],
)
def test_decision_gate_refuses_go_that_contradicts_a_blocking_finding(tmp_path: Path, capsys, blocking) -> None:
    """Seeded bypass (R2P-2): decision.json says GO but findings.json still has a P0/P1."""
    root = tmp_path / "contradiction"
    _write_results(root, "GO", findings=[blocking])
    assert GATE.main(["--artifact-root", str(root)]) == 1
    captured = capsys.readouterr()
    assert f"- {blocking['id']}: " in captured.out
    assert "Evidence error: decision GO contradicts 1 P0/P1 finding(s)" in captured.out
    assert "Release blocked" in captured.err


@pytest.mark.parametrize(
    ("decision_text", "findings_text", "fragment"),
    [
        ('{"decision": "NO-GO", "decision": "GO"}', "[]", "decision.json repeats key 'decision'"),
        ('{"decision": "GO"}', '[{"id": "P2-x", "severity": "P1", "severity": "P2"}]',
         "findings.json repeats key 'severity'"),
    ],
)
def test_decision_gate_rejects_duplicate_json_keys(
    tmp_path: Path, capsys, decision_text: str, findings_text: str, fragment: str
) -> None:
    """Seeded bypass (R2P-2): a later duplicate key must not silently win."""
    root = tmp_path / "duplicates"
    root.mkdir()
    (root / "decision.json").write_text(decision_text, encoding="utf-8")
    (root / "findings.json").write_text(findings_text, encoding="utf-8")
    assert GATE.main(["--artifact-root", str(root)]) == 1
    assert fragment in capsys.readouterr().out


@pytest.mark.parametrize(
    ("decision", "findings", "expected_rc"),
    [("GO", [], 0), ("NO-GO", BLOCKING, 1), (None, [], 1)],
)
def test_decision_gate_runs_on_a_plain_interpreter_without_site_packages(
    tmp_path: Path, decision: str | None, findings: object, expected_rc: int
) -> None:
    """The gate's stdlib-only claim: it runs with ``-S`` (no site-packages), as on a bare runner."""
    root = tmp_path / "plain"
    _write_results(root, decision, findings=findings)
    result = subprocess.run(
        [sys.executable, "-E", "-s", "-S", "-m", "release_parity_audit.decision_gate", "--artifact-root", str(root)],
        cwd=SECURITY_SCRIPTS,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == expected_rc, result.stderr
    assert "Release parity decision: " + (decision or "MISSING") in result.stdout
    assert "Traceback" not in result.stderr


def test_decision_summary_detail_fields_are_exactly_the_reviewed_allowlist() -> None:
    """R2P-8: adding a field to the printed allowlist is a reviewed change, never silent."""
    assert REPORTING._FINDING_DETAIL_FIELDS == (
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


@pytest.mark.parametrize(
    "field", ["command", "stderr_tail", "stdout_tail", "env", "details", "secret_value", "reason"]
)
def test_secret_in_a_non_allowlisted_finding_field_is_never_printed(field: str) -> None:
    """R2P-8 seeded leak: only allowlisted scalar fields reach the job log."""
    finding = {"id": "P1-seeded-leak", "severity": "P1", "summary": "seeded", "run_rc": 1, field: SECRET}
    text = "\n".join(REPORTING.release_decision_summary_lines(_decision("NO-GO"), [finding]))
    assert "P1-seeded-leak" in text and "run_rc=1" in text
    assert SECRET not in text


def test_prod_readiness_findings_name_the_failed_required_commands(tmp_path: Path) -> None:
    copied = tmp_path / "prod-readiness-audit-x"
    (copied / "reports").mkdir(parents=True)
    (copied / "reports" / "command-matrix.json").write_text(
        json.dumps(
            [
                {"id": "meta_git_head", "required": True, "rc": 0},
                {"id": "p2_deploy_cli_init", "required": True, "rc": 1},
                {"id": "p2_preflight_invalid_host_range", "required": False, "rc": 1},
                {"id": "p3_cli_deploy", "required": True, "rc": 2},
            ]
        ),
        encoding="utf-8",
    )
    assert DECISION.prod_readiness_failed_required_commands({"copied_to": str(copied)}) == [
        "p2_deploy_cli_init",
        "p3_cli_deploy",
    ]
    assert DECISION.prod_readiness_failed_required_commands({}) == []
    (copied / "reports" / "command-matrix.json").write_text("{bad", encoding="utf-8")
    assert DECISION.prod_readiness_failed_required_commands({"copied_to": str(copied)}) == []


def _steps(workflow: str, job: str) -> list[dict[str, object]]:
    document = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / workflow).read_text())
    return document["jobs"][job]["steps"]


@pytest.mark.parametrize(
    ("workflow", "job"),
    [("release-readiness-audit.yml", "readiness-audit"), ("release.yml", "release-parity-gate")],
)
def test_full_audit_workflows_print_the_decision_even_when_the_audit_fails(
    workflow: str, job: str
) -> None:
    steps = _steps(workflow, job)
    audit = next(step for step in steps if step.get("name") == "Run full release parity audit")
    assert "--lane-summary" in str(audit["run"])
    # The audit step must not pass a step-summary path through riskhub-audit-shell's env -i.
    assert "--lane-summary-file" not in str(audit["run"])
    gate = next(step for step in steps if step.get("name") == "Enforce GO decision")
    assert gate.get("if") == "always()"
    run = str(gate["run"])
    assert "python3 -m release_parity_audit.decision_gate" in run
    assert '--artifact-root "tests/results/release-parity-audit-${RUN_ID}"' in run
    assert '--step-summary "${GITHUB_STEP_SUMMARY}"' in run
    assert steps.index(audit) < steps.index(gate)
