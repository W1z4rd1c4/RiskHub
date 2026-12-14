from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from release_parity_audit.audit import ReleaseParityAudit
from release_parity_audit.decision import release_decision_exit_code
from release_parity_audit.identity_lanes import DEFAULT_NEGATIVE_NETWORK_RESULTS, IDENTITY_LANE_IDS
from release_parity_audit.reporting import identity_lane_summary_lines, identity_lane_summary_markdown
from release_parity_audit.run_state import validate_run_id


def add_identity_lane_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--identity-lanes-only",
        action="store_true",
        help="Run only the identity deployment-method lane matrix (no runtime paths, no GO decision).",
    )
    parser.add_argument(
        "--identity-lane",
        action="append",
        choices=IDENTITY_LANE_IDS,
        help="Restrict --identity-lanes-only to this lane (repeatable).",
    )
    parser.add_argument(
        "--negative-network-results",
        type=Path,
        default=None,
        help=f"Directory holding <lane>.json negative-network results (default: {DEFAULT_NEGATIVE_NETWORK_RESULTS}).",
    )
    parser.add_argument(
        "--lane-summary",
        action="store_true",
        help="Print a secret-free per-lane status summary (and the decision of a full run) to stdout.",
    )
    parser.add_argument(
        "--lane-summary-file",
        type=Path,
        default=None,
        help="Append the same summary as Markdown to this file (for example $GITHUB_STEP_SUMMARY).",
    )


def validate_identity_lane_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.identity_lane and not args.identity_lanes_only:
        parser.error("--identity-lane requires --identity-lanes-only; a release run covers every lane")


def identity_lane_audit_options(args: argparse.Namespace) -> dict[str, Any]:
    """Constructor options for ReleaseParityAudit; empty for a default full run."""
    options: dict[str, Any] = {}
    if getattr(args, "identity_lanes_only", False):
        options["identity_lanes_only"] = True
    if getattr(args, "identity_lane", None):
        options["identity_lane_ids"] = list(args.identity_lane)
    if getattr(args, "negative_network_results", None) is not None:
        options["negative_network_results_dir"] = Path(args.negative_network_results)
    return options


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run release parity audit")
    parser.add_argument(
        "--run-id",
        type=validate_run_id,
        default=datetime.now(UTC).strftime("%Y%m%d-%H%M%S"),
        help="Run identifier suffix (default: UTC timestamp)",
    )
    parser.add_argument(
        "--skip-prod-readiness",
        action="store_true",
        help=(
            "Skip executing run_prod_readiness_audit_local.sh in isolated worktree and ingest latest existing "
            "artifact instead."
        ),
    )
    add_identity_lane_arguments(parser)
    args = parser.parse_args()
    validate_identity_lane_arguments(parser, args)
    return args


def _emit_lane_summary(args: argparse.Namespace, audit: Any, *, lanes_only: bool) -> None:
    want_stdout = getattr(args, "lane_summary", False)
    summary_file = getattr(args, "lane_summary_file", None)
    if not want_stdout and summary_file is None:
        return
    lines = identity_lane_summary_lines(
        getattr(audit, "identity_lanes", None),
        decision=None if lanes_only else getattr(audit, "decision", None),
        findings=None if lanes_only else getattr(audit, "findings", None),
    )
    if want_stdout:
        print("\n".join(lines))
    if summary_file is not None:
        with Path(summary_file).open("a", encoding="utf-8") as stream:
            stream.write(identity_lane_summary_markdown(lines))


def run_audit(args: argparse.Namespace, audit_factory: Callable[..., Any]) -> int:
    """Run one audit from parsed arguments and map its outcome to an exit code."""
    options = identity_lane_audit_options(args)
    audit = audit_factory(
        run_id=args.run_id, run_prod_readiness=not args.skip_prod_readiness, **options
    )
    audit.run()
    print(str(audit.artifact_root))
    _emit_lane_summary(args, audit, lanes_only=bool(options.get("identity_lanes_only")))
    if options.get("identity_lanes_only"):
        lanes = audit.identity_lanes or {}
        return 0 if lanes.get("selected_lanes_acceptable") else 1
    return release_decision_exit_code(audit.decision)


def main() -> int:
    return run_audit(parse_args(), ReleaseParityAudit)
