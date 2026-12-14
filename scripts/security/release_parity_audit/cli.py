from __future__ import annotations

import argparse
from datetime import UTC, datetime

from release_parity_audit.audit import ReleaseParityAudit
from release_parity_audit.decision import release_decision_exit_code
from release_parity_audit.identity_lanes import (
    add_identity_lane_arguments,
    identity_lane_audit_options,
    validate_identity_lane_arguments,
)
from release_parity_audit.run_state import validate_run_id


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


def main() -> int:
    args = parse_args()
    options = identity_lane_audit_options(args)
    audit = ReleaseParityAudit(
        run_id=args.run_id, run_prod_readiness=not args.skip_prod_readiness, **options
    )
    audit.run()
    print(str(audit.artifact_root))
    if options.get("identity_lanes_only"):
        lanes = audit.identity_lanes or {}
        return 0 if lanes.get("selected_lanes_acceptable") else 1
    return release_decision_exit_code(audit.decision)
