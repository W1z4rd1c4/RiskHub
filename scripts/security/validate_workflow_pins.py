#!/usr/bin/env python3
"""Fail CI when security-sensitive workflows use mutable action or image refs.

It also rejects unsafe pull-request checkouts: any `allow-unsafe-pr-checkout`
input, and a privileged trigger (see PRIVILEGED_PR_TRIGGERS) in a workflow that
references the untrusted pull-request code (those triggers run with the base
repository's secrets and a write token).

Workflow and action YAML is checked structurally: each file is composed with
PyYAML's safe loader and the node graph is walked, so quoting, flow style,
multi-line flow lists and duplicate keys cannot hide a trigger, an input or an
action reference. Python, shell and Makefile sources are scanned line by line
for scanner image pins only.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

import yaml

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
UNSAFE_PR_CHECKOUT_INPUT = "allow-unsafe-pr-checkout"
# Events any GitHub user can cause that run with the base repository's secrets
# and a write-capable token. (pull_request, pull_request_review and
# pull_request_review_comment from forks get neither.) Checking out pull-request
# code under one of these is the "pwn request" pattern.
PRIVILEGED_PR_TRIGGERS = (
    "pull_request_target",
    "workflow_run",
    "issue_comment",
    "issues",
    "discussion",
    "discussion_comment",
    "fork",
    "watch",
)
# Expressions are case-insensitive and accept bracket property access; the
# text is normalized (see _normalize_expression) before these patterns run.
UNTRUSTED_PR_HEAD_RE = re.compile(
    r"github\.event\.pull_request\.head\b"
    r"|github\.event\.pull_request\.merge_commit_sha\b"
    r"|github\.head_ref\b"
    r"|github\.event\.workflow_run\.head_"
    r"|github\.event\.workflow_run\.pull_requests\b"
    r"|refs/pull/"
    r"|\bpull/(?:\$\{\{[^}]*\}\}|[^/\s]+)/(?:head|merge)\b"
    r"|\bgh\s+pr\s+checkout\b",
    re.IGNORECASE,
)
_BRACKET_PROPERTY_RE = re.compile(r"\[\s*['\"]([A-Za-z0-9_-]+)['\"]\s*\]")
_YAML_SUFFIXES = {".yml", ".yaml"}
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


def _validate_action_ref(location: str, target: str) -> list[str]:
    target = _strip_quotes(target)
    if target.startswith("./"):
        return []
    if "@" not in target:
        return [f"{location}: action ref is missing '@': {target}"]
    ref = target.rsplit("@", 1)[1]
    if not FULL_SHA_RE.fullmatch(ref):
        return [
            f"{location}: action ref must be pinned to a full commit SHA, found {target}"
        ]
    return []


def _validate_service_image(location: str, target: str) -> list[str]:
    target = _strip_quotes(target)
    if target.startswith("${{") or ":" not in target:
        return []
    if not EXTERNAL_IMAGE_RE.fullmatch(target):
        return [
            f"{location}: workflow service image must include an explicit version tag and digest, found {target}"
        ]
    return []


def _validate_text_lines(path: Path, text: str, *, structured: bool) -> list[str]:
    """Line checks; YAML files get uses/image/input checks from the node walk."""
    errors: list[str] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].rstrip()
        if not line:
            continue
        location = f"{path}:{lineno}"

        if not structured:
            if UNSAFE_PR_CHECKOUT_INPUT_RE.match(line):
                errors.append(_unsafe_checkout_error(location))
            uses_match = USES_RE.match(line)
            if uses_match:
                errors.extend(_validate_action_ref(location, uses_match.group(1)))
            image_match = IMAGE_RE.match(line)
            if image_match:
                errors.extend(_validate_service_image(location, image_match.group(1)))

        if ":latest" in line:
            errors.append(f"{location}: mutable image tag ':latest' is forbidden")

        if "docker://" in line and "@sha256:" not in line:
            errors.append(f"{location}: docker:// action image must be pinned by digest")

        errors.extend(_validate_scanner_images(path, lineno, line))
    return errors


def _unsafe_checkout_error(location: str) -> str:
    return (
        f"{location}: 'allow-unsafe-pr-checkout' must not be set; "
        "it re-enables checking out untrusted pull-request code"
    )


def _is_unsafe_checkout_key(key: str) -> bool:
    # Action inputs are case-insensitive and also arrive as INPUT_<NAME> env vars.
    name = key.strip().casefold().replace("_", "-")
    return name.removeprefix("input-") == UNSAFE_PR_CHECKOUT_INPUT


def _normalize_expression(text: str) -> str:
    return _BRACKET_PROPERTY_RE.sub(r".\1", text)


def _walk(node: yaml.Node) -> Iterator[yaml.Node]:
    """Yield every node once (anchors/aliases can share nodes)."""
    seen: set[int] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        if isinstance(current, yaml.MappingNode):
            for key, value in current.value:
                stack.extend((key, value))
        elif isinstance(current, yaml.SequenceNode):
            stack.extend(current.value)


def _scalar(node: yaml.Node) -> str | None:
    return node.value if isinstance(node, yaml.ScalarNode) else None


def _line(node: yaml.Node) -> int:
    return node.start_mark.line + 1


def _trigger_names(node: yaml.Node) -> list[tuple[str, int]]:
    if isinstance(node, yaml.ScalarNode):
        return [(node.value, _line(node))]
    if isinstance(node, yaml.SequenceNode):
        return [(item.value, _line(item)) for item in node.value if _scalar(item) is not None]
    if isinstance(node, yaml.MappingNode):
        return [(key.value, _line(key)) for key, _ in node.value if _scalar(key) is not None]
    return []


def _privileged_trigger_line(document: yaml.Node) -> int | None:
    if not isinstance(document, yaml.MappingNode):
        return None
    lines: list[int] = []
    for key, value in document.value:
        # YAML 1.1 (PyYAML) reads a bare `on` key as boolean true; compare the
        # source text, and treat any spelling that a loader could map to `on`
        # (on/true/yes in any case) as the trigger key.
        name = _scalar(key)
        if name is None or name.strip().casefold() not in {"on", "true", "yes"}:
            continue
        lines.extend(
            line
            for trigger, line in _trigger_names(value)
            if trigger.strip().casefold() in PRIVILEGED_PR_TRIGGERS
        )
    return min(lines) if lines else None


def _validate_yaml_structure(path: Path, text: str) -> list[str]:
    try:
        documents = list(yaml.compose_all(text, Loader=yaml.SafeLoader))
    except yaml.YAMLError as exc:
        return [f"{path}: workflow YAML cannot be parsed: {exc}"]

    errors: list[str] = []
    untrusted_head_lines: list[int] = []
    privileged_lines: list[int] = []
    for document in documents:
        if document is None:
            continue
        trigger_line = _privileged_trigger_line(document)
        if trigger_line is not None:
            privileged_lines.append(trigger_line)
        for node in _walk(document):
            if isinstance(node, yaml.ScalarNode):
                if UNTRUSTED_PR_HEAD_RE.search(_normalize_expression(node.value)):
                    untrusted_head_lines.append(_line(node))
                continue
            if not isinstance(node, yaml.MappingNode):
                continue
            for key, value in node.value:
                name = _scalar(key)
                if name is None:
                    continue
                location = f"{path}:{_line(key)}"
                if _is_unsafe_checkout_key(name):
                    errors.append(_unsafe_checkout_error(location))
                target = _scalar(value)
                if target is None:
                    continue
                if name == "uses":
                    errors.extend(_validate_action_ref(location, target))
                elif name in {"image", "container"}:
                    errors.extend(_validate_service_image(location, target))

    if privileged_lines:
        trigger_line = min(privileged_lines)
        for lineno in sorted(set(untrusted_head_lines)):
            errors.append(
                f"{path}:{lineno}: workflow triggered by a privileged event "
                f"({', '.join(PRIVILEGED_PR_TRIGGERS)}; line {trigger_line}) "
                "must not reference the untrusted pull-request head",
            )
    return errors


def validate_workflow(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    structured = path.suffix in _YAML_SUFFIXES
    errors = _validate_text_lines(path, text, structured=structured)
    if structured:
        errors.extend(_validate_yaml_structure(path, text))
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
