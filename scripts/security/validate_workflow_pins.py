#!/usr/bin/env python3
"""Fail CI when security-sensitive workflows use mutable action or image refs.

It also rejects unsafe pull-request checkouts: any `allow-unsafe-pr-checkout`
input, and a `pull_request_target` or `workflow_run` trigger in a workflow that
references the untrusted pull-request head (those triggers run with the base
repository's secrets and write token).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

USES_RE = re.compile(r"^\s*-\s+uses:\s+([^\s]+)")
IMAGE_RE = re.compile(r"^\s*image:\s+([^\s]+)")
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
EXTERNAL_IMAGE_RE = re.compile(r"^[a-z0-9./_-]+:[^@\s'\"]+@sha256:[0-9a-f]{64}$")
SCANNER_IMAGE_NAMES = (
    "aquasec/trivy",
    "zricethezav/gitleaks",
    "gitleaks/gitleaks",
    "koalaman/shellcheck",
    "anchore/syft",
    "anchore/grype",
)
SCANNER_IMAGE_RE = re.compile(
    r"(?P<image>(?:docker\.io/)?(?:"
    + "|".join(re.escape(name) for name in SCANNER_IMAGE_NAMES)
    + r"):[A-Za-z0-9._-]+(?:@sha256:[0-9a-fA-F]{64})?)"
)
PINNED_SCANNER_IMAGE_RE = re.compile(
    r"^(?:docker\.io/)?(?:"
    + "|".join(re.escape(name) for name in SCANNER_IMAGE_NAMES)
    + r"):[^@\s'\"]+@sha256:[0-9a-f]{64}$"
)
UNSAFE_PR_CHECKOUT_INPUT_RE = re.compile(r"^\s*allow-unsafe-pr-checkout\s*:")
PRIVILEGED_PR_TRIGGERS = ("pull_request_target", "workflow_run")
_TRIGGER_NAMES = "|".join(PRIVILEGED_PR_TRIGGERS)
PRIVILEGED_PR_TRIGGER_RES = (
    # on:\n  pull_request_target:   /   on:\n  - workflow_run
    re.compile(rf"^\s*(?:-\s+)?['\"]?(?:{_TRIGGER_NAMES})['\"]?\s*(?::|$)"),
    # on: pull_request_target   /   on: [push, workflow_run]
    re.compile(rf"^\s*['\"]?on['\"]?\s*:.*\b(?:{_TRIGGER_NAMES})\b"),
)
UNTRUSTED_PR_HEAD_RE = re.compile(
    r"github\.event\.pull_request\.head\b"
    r"|github\.head_ref\b"
    r"|github\.event\.workflow_run\.head_"
    r"|github\.event\.workflow_run\.pull_requests\b"
    r"|refs/pull/"
)
DEFAULT_SECURITY_SCAN_PATHS = (
    Path("scripts/security/prod_readiness_audit/phases.py"),
    Path("scripts/security/run_public_repo_leak_audit.sh"),
    Path("scripts/Makefile"),
)


def _strip_quotes(value: str) -> str:
    return value.strip().strip("'").strip('"')


def _default_paths() -> list[Path]:
    paths = sorted(Path(".github/workflows").glob("*.yml"))
    paths.extend(sorted(Path(".github/workflows").glob("*.yaml")))
    paths.extend(sorted(Path(".github/actions").glob("**/action.yml")))
    paths.extend(sorted(Path(".github/actions").glob("**/action.yaml")))
    paths.extend(path for path in DEFAULT_SECURITY_SCAN_PATHS if path.exists())
    return paths


def _validate_scanner_images(path: Path, lineno: int, line: str) -> list[str]:
    errors: list[str] = []
    for match in SCANNER_IMAGE_RE.finditer(line):
        image = match.group("image")
        if not PINNED_SCANNER_IMAGE_RE.fullmatch(image):
            errors.append(
                f"{path}:{lineno}: scanner image must include an explicit version tag and digest, found {image}",
            )
    return errors


def validate_workflow(path: Path) -> list[str]:
    errors: list[str] = []
    privileged_trigger_line: int | None = None
    untrusted_head_lines: list[int] = []

    for lineno, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.split("#", 1)[0].rstrip()
        if not line:
            continue

        if UNTRUSTED_PR_HEAD_RE.search(line):
            untrusted_head_lines.append(lineno)
        if privileged_trigger_line is None and any(
            pattern.match(line) for pattern in PRIVILEGED_PR_TRIGGER_RES
        ):
            privileged_trigger_line = lineno
        if UNSAFE_PR_CHECKOUT_INPUT_RE.match(line):
            errors.append(
                f"{path}:{lineno}: 'allow-unsafe-pr-checkout' must not be set; "
                "it re-enables checking out untrusted pull-request code",
            )

        uses_match = USES_RE.match(line)
        if uses_match:
            target = _strip_quotes(uses_match.group(1))
            if target.startswith("./"):
                continue
            if "@" not in target:
                errors.append(f"{path}:{lineno}: action ref is missing '@': {target}")
                continue

            ref = target.rsplit("@", 1)[1]
            if not FULL_SHA_RE.fullmatch(ref):
                errors.append(
                    f"{path}:{lineno}: action ref must be pinned to a full commit SHA, found {target}",
                )

        if ":latest" in line:
            errors.append(f"{path}:{lineno}: mutable image tag ':latest' is forbidden")

        if "docker://" in line and "@sha256:" not in line:
            errors.append(f"{path}:{lineno}: docker:// action image must be pinned by digest")

        errors.extend(_validate_scanner_images(path, lineno, line))

        image_match = IMAGE_RE.match(line)
        if image_match:
            target = _strip_quotes(image_match.group(1))
            if target.startswith("${{"):
                continue
            if ":" not in target:
                continue
            if not EXTERNAL_IMAGE_RE.fullmatch(target):
                errors.append(
                    f"{path}:{lineno}: workflow service image must include an explicit version tag and digest, found {target}",
                )

    if privileged_trigger_line is not None:
        for lineno in untrusted_head_lines:
            errors.append(
                f"{path}:{lineno}: workflow triggered by {' or '.join(PRIVILEGED_PR_TRIGGERS)} "
                f"(line {privileged_trigger_line}) must not reference the untrusted pull-request head",
            )

    return errors


def main(argv: list[str]) -> int:
    paths = [Path(arg) for arg in argv] or _default_paths()

    errors: list[str] = []
    for path in paths:
        if not path.exists():
            errors.append(f"{path}: file not found")
            continue
        errors.extend(validate_workflow(path))

    if errors:
        print("Workflow pin validation failed:", file=sys.stderr)
        for error in errors:
            print(f" - {error}", file=sys.stderr)
        return 1

    print("Workflow pin validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
