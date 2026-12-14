from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from release_parity_audit.audit import ReleaseParityAudit
from release_parity_audit.decision import release_decision_exit_code
from release_parity_audit.identity_lanes import DEFAULT_NEGATIVE_NETWORK_RESULTS, IDENTITY_LANE_IDS
from release_parity_audit.reporting import (
    identity_lane_summary_lines,
    identity_lane_summary_markdown,
    release_decision_summary_lines,
    summary_markdown,
)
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
        help="Print a secret-free per-lane status summary to stdout (a full run always prints its decision).",
    )
    parser.add_argument(
        "--lane-summary-file",
        type=summary_file_path,
        default=None,
        help="Append the same summary as Markdown to this file (for example $GITHUB_STEP_SUMMARY).",
    )


def summary_file_path(value: str) -> Path:
    """Reject an empty or directory path before the audit runs (R1-CI-4).

    `env -i` wrappers can expand "$GITHUB_STEP_SUMMARY" to ""; Path("") is ".", and
    appending to it only failed with IsADirectoryError after the whole audit.
    """
    if not value.strip():
        raise argparse.ArgumentTypeError(
            "--lane-summary-file needs a file path; got an empty value "
            "(an `env -i` shell may have dropped GITHUB_STEP_SUMMARY)"
        )
    path = Path(value)
    if path.is_dir():
        raise argparse.ArgumentTypeError(f"--lane-summary-file {value!r} is a directory")
    return path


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


def _emit_summaries(args: argparse.Namespace, audit: Any, *, lanes_only: bool) -> None:
    """Lane evidence when asked; a full run's decision and P0/P1 findings always, last."""
    want_lanes = getattr(args, "lane_summary", False)
    summary_file = getattr(args, "lane_summary_file", None)
    markdown: list[str] = []
    if want_lanes or summary_file is not None:
        lane_lines = identity_lane_summary_lines(getattr(audit, "identity_lanes", None))
        if want_lanes:
            print("\n".join(lane_lines))
        markdown.append(identity_lane_summary_markdown(lane_lines))
    if not lanes_only:
        decision_lines = release_decision_summary_lines(
            getattr(audit, "decision", None), getattr(audit, "findings", None)
        )
        print("\n".join(decision_lines))
        markdown.append(summary_markdown(decision_lines, title="Release parity decision"))
    if summary_file is not None and markdown:
        with Path(summary_file).open("a", encoding="utf-8") as stream:
            stream.write("".join(markdown))


def run_audit(args: argparse.Namespace, audit_factory: Callable[..., Any]) -> int:
    """Run one audit from parsed arguments and map its outcome to an exit code."""
    options = identity_lane_audit_options(args)
    audit = audit_factory(
        run_id=args.run_id, run_prod_readiness=not args.skip_prod_readiness, **options
    )
    audit.run()
    print(str(audit.artifact_root))
    _emit_summaries(args, audit, lanes_only=bool(options.get("identity_lanes_only")))
    if options.get("identity_lanes_only"):
        lanes = audit.identity_lanes or {}
        return 0 if lanes.get("selected_lanes_acceptable") else 1
    return release_decision_exit_code(audit.decision)


def main() -> int:
    return run_audit(parse_args(), ReleaseParityAudit)
