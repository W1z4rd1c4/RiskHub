"""Audit a candidate and optionally sign an approved private registration on an offline release machine."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import asdict
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.core.datetime_utils import utc_now
from app.integrations.mcp.qualification import PLUGIN_VERSION, Decision, Qualification
from app.integrations.mcp.registration import Registration, read_registration
from scripts.mcp_evidence import Bundle, reconcile
from scripts.mcp_matrix import CORE_CHECKS, INTERNAL, scenarios, validate_inventory

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from riskhub_tools import process


def candidate_revision() -> str:
    root = Path(__file__).resolve().parents[2]
    revision = process.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or process.check_output(
        ["git", "status", "--porcelain", "--untracked-files=normal"], cwd=root, text=True
    ):
        raise ValueError("A clean candidate checkout is required")
    return revision


def store_private(path: Path, payload: str) -> None:
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as target:
        target.write(payload + "\n")


def authorize(
    config: Registration,
    revision: str,
    signing_key: Ed25519PrivateKey,
    *,
    rehearsal: bool,
    bundle: Bundle | None,
    artifacts: Path | None,
) -> Registration:
    if signing_key.public_key().public_bytes_raw().hex() == config.interaction_key:
        raise ValueError("Use a separate release authority")
    if rehearsal:
        if bundle or any(
            item not in {"pending", "verified"} for checks in config.checks().values() for item in checks.values()
        ):
            raise ValueError("Use a separate synthetic installation")
    elif not (
        bundle
        and config.verified()
        and (config.chatgpt.version, config.codex.version) == (bundle.chatgpt, bundle.codex)
        and bundle.revision == revision
        and bundle.registration == config.operator_fingerprint()
        and not validate_inventory()
        and reconcile(scenarios(), revision, bundle, artifacts)["decision"] == "eligible"
    ):
        raise ValueError("The plugin is held")
    issued = int(utc_now().timestamp())
    decision = Decision(
        purpose="rehearsal" if rehearsal else "release",
        plugin="riskhub",
        version=PLUGIN_VERSION,
        revision=revision,
        chatgpt=config.chatgpt.version,
        codex=config.codex.version,
        evidence=hashlib.sha256(bundle.model_dump_json().encode()).hexdigest()
        if bundle
        else config.operator_fingerprint(),
        issued=issued,
        expires=issued + 86400 if rehearsal else 0,
        registration=config.operator_fingerprint(),
    )
    certificate = Qualification(decision=decision, signature=signing_key.sign(decision.payload()).hex())
    return config.model_copy(update={"qualification": certificate})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    info = parser.add_mutually_exclusive_group()
    info.add_argument("--registration-digest", type=Path, help="Print the unsigned registration fingerprint")
    info.add_argument("--inventory", action="store_true", help="List all required cases and exclusions")
    info.add_argument("--schema", action="store_true", help="Print the private evidence index schema")
    parser.add_argument("--evidence", type=Path, help="Sanitized evidence index")
    parser.add_argument("--artifacts", type=Path, help="Private evidence files named by SHA-256")
    parser.add_argument("--report", type=Path, help="Write a new sanitized comparison report")
    parser.add_argument("--require", action="store_true", help="Return failure on integration holdback")
    parser.add_argument("--registration", type=Path)
    parser.add_argument("--signing-key", type=Path, help="Protected release Ed25519 private key in PEM format")
    parser.add_argument("--output", type=Path, help="New protected registration with signed decision")
    parser.add_argument(
        "--rehearsal", action="store_true", help="Permit an isolated synthetic installation for one day"
    )
    args = parser.parse_args()
    if (args.inventory or args.schema or args.registration_digest) and any(
        (
            args.require,
            args.registration,
            args.signing_key,
            args.output,
            args.evidence,
            args.artifacts,
            args.rehearsal,
            args.report,
        )
    ):
        parser.error("Use an information command on its own")
    if args.registration_digest:
        try:
            print(read_registration(str(args.registration_digest)).operator_fingerprint())
        except (ValueError, OSError):
            parser.error("Check the protected registration")
        return 0
    if args.schema:
        print(json.dumps(Bundle.model_json_schema(), indent=2))
        return 0
    if errors := validate_inventory():
        print(f"Hold. {len(errors)} inventory errors. Reconcile the candidate inventory.")
        return 1
    cases = scenarios()
    if args.inventory:
        print(
            json.dumps(
                {"cases": [asdict(case) for case in cases.values()], "internal": INTERNAL, "checks": CORE_CHECKS},
                indent=2,
            )
        )
        return 0
    if bool(args.evidence) != bool(args.artifacts):
        parser.error("Provide the evidence index and artifacts together")
    signing = any((args.registration, args.signing_key, args.output, args.rehearsal))
    if signing and not all((args.registration, args.signing_key, args.output)):
        parser.error("Provide --registration, --signing-key and --output together")
    if args.rehearsal and (args.require or args.evidence):
        parser.error("A rehearsal cannot qualify a release")
    try:
        revision = candidate_revision()
        bundle = Bundle.model_validate_json(args.evidence.read_bytes()) if args.evidence else None
        report = reconcile(cases, revision, bundle, args.artifacts)
        if args.report:
            store_private(args.report, json.dumps(report, indent=2))
        print(
            f"{revision} {report['decision']} · {report['complete_groups']}/{report['required_groups']} complete"
            f" · {len(report['open_checks'])} open checks"
        )
        if signing:
            registration = read_registration(str(args.registration))
            if not args.signing_key.is_file() or args.signing_key.stat().st_mode & 0o077:
                raise ValueError("The signing key must be private")
            key = serialization.load_pem_private_key(args.signing_key.read_bytes(), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError("An Ed25519 key is required")
            signed = authorize(
                registration,
                revision,
                key,
                rehearsal=args.rehearsal,
                bundle=bundle,
                artifacts=args.artifacts,
            )
            store_private(args.output, signed.model_dump_json())
        return int(args.require and report["decision"] != "eligible")
    except (ValueError, TypeError, OSError, process.SubprocessError):
        parser.error("Check the clean candidate, evidence, client versions, protected key and unused output paths")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
