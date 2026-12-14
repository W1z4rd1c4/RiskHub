"""STACK.md frontend version claims match the frontend manifest and lockfile."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
STACK = REPO_ROOT / ".planning" / "codebase" / "STACK.md"
PACKAGE_JSON = REPO_ROOT / "frontend" / "package.json"
PACKAGE_LOCK = REPO_ROOT / "frontend" / "package-lock.json"

# (label, claim pattern in STACK.md, npm package, version parts the claim names)
CLAIMS = (
    ("TypeScript", re.compile(r"^- TypeScript (\d+\.\d+) - ", re.MULTILINE), "typescript", 2),
    ("React", re.compile(r"^- React (\d+) \+ React Router \d+ ", re.MULTILINE), "react", 1),
    (
        "React Router",
        re.compile(r"^- React \d+ \+ React Router (\d+) ", re.MULTILINE),
        "react-router-dom",
        1,
    ),
)
RANGE_FLOOR = re.compile(r"[~^]?(\d+(?:\.\d+){2})")


def _prefix(version: str, parts: int) -> str:
    return ".".join(version.split(".")[:parts])


def stack_version_claim_errors(stack_text: str, package: dict[str, Any], lock: dict[str, Any]) -> list[str]:
    declared = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    errors: list[str] = []
    for label, pattern, name, parts in CLAIMS:
        claims = pattern.findall(stack_text)
        if len(claims) != 1:
            errors.append(f"{label}: expected one STACK.md claim, found {len(claims)}")
            continue
        claim = claims[0]
        range_match = RANGE_FLOOR.fullmatch(declared.get(name, ""))
        if range_match is None:
            errors.append(f"{label}: frontend/package.json {name} is not a ~/^ range")
        elif _prefix(range_match.group(1), parts) != claim:
            errors.append(f"{label}: STACK.md says {claim}, package.json {name} is {declared[name]}")
        installed = lock.get("packages", {}).get(f"node_modules/{name}", {}).get("version", "")
        if _prefix(installed, parts) != claim:
            errors.append(f"{label}: STACK.md says {claim}, package-lock.json installs {name} {installed}")
    return errors


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_stack_frontend_version_claims_match_manifest_and_lockfile() -> None:
    errors = stack_version_claim_errors(
        STACK.read_text(encoding="utf-8"), _read_json(PACKAGE_JSON), _read_json(PACKAGE_LOCK)
    )

    assert errors == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    (
        ("- TypeScript 6.0 - ", "- TypeScript 5.9 - ", "TypeScript: STACK.md says 5.9"),
        ("- TypeScript 6.0 - ", "- TypeScript 6 - ", "TypeScript: expected one STACK.md claim"),
        ("- React 19 + ", "- React 18 + ", "React: STACK.md says 18"),
        ("React Router 7 ", "React Router 6 ", "React Router: STACK.md says 6"),
    ),
)
def test_seeded_stack_claim_drift_is_reported(old: str, new: str, expected: str) -> None:
    stack_text = STACK.read_text(encoding="utf-8")
    assert old in stack_text

    errors = stack_version_claim_errors(
        stack_text.replace(old, new), _read_json(PACKAGE_JSON), _read_json(PACKAGE_LOCK)
    )

    assert any(error.startswith(expected) for error in errors), errors


def test_seeded_manifest_drift_is_reported() -> None:
    package = _read_json(PACKAGE_JSON)
    lock = _read_json(PACKAGE_LOCK)
    package["devDependencies"]["typescript"] = "~7.0.2"
    lock["packages"]["node_modules/typescript"]["version"] = "7.0.2"

    errors = stack_version_claim_errors(STACK.read_text(encoding="utf-8"), package, lock)

    assert "TypeScript: STACK.md says 6.0, package.json typescript is ~7.0.2" in errors
    assert "TypeScript: STACK.md says 6.0, package-lock.json installs typescript 7.0.2" in errors
