"""The dependency baselines named in docs/development/README.md match the dev lock.

The "Dependency maintenance" section names reviewed versions in sentences of
the form "... baseline pins Ruff 0.17.7, Mypy 2.4.1 and Filelock 4.3.3;" or
"... family (#224) pins FastAPI 0.168.0 and ...". Every named version must
equal the exact pin that ``backend/requirements-dev.txt`` installs (it pulls
the runtime inputs and the generated constraints in with ``-r``), so the
README cannot drift from the lock after a refresh. The ruff-pre-commit hook
``rev`` in ``.pre-commit-config.yaml`` must equal the same Ruff pin, so the
local hook lints with the version CI installs.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
README = REPO_ROOT / "docs" / "development" / "README.md"
DEV_ENTRYPOINT = REPO_ROOT / "backend" / "requirements-dev.txt"
PRE_COMMIT_CONFIG = REPO_ROOT / ".pre-commit-config.yaml"

# A pins list runs from "<baseline|family (#n)> pins" to the first ";" or
# sentence-ending "." (a dot inside a version is never followed by whitespace).
_PINS_LIST_RE = re.compile(r"\b(?:baseline|family(?: \(#\d+\))?) pins\s+(?P<items>.*?)(?:;|\.(?=\s|$))", re.DOTALL)
_ITEM_RE = re.compile(r"^(?:the )?(?P<name>[A-Za-z][A-Za-z0-9 ._\[\]-]*?) (?P<version>\d+(?:\.\d+)+(?:\.post\d+)?)$")
_RUFF_HOOK_REV_RE = re.compile(
    r"^\s*- repo: https://github\.com/astral-sh/ruff-pre-commit\s*\n\s*rev: v?(?P<version>\S+)\s*$", re.MULTILINE
)
_PIN_RE = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]*\])?==(?P<version>[^\s;#]+)")
# Prose names that are not the distribution name.
_ALIASES = {
    "prometheus-instrumentator": "prometheus-fastapi-instrumentator",
}
# Packages each refresh must keep naming, so the check cannot pass vacuously.
REQUIRED_NAMES = {
    "ruff",
    "mypy",
    "syrupy",
    "pytest-postgresql",
    "filelock",
    "setuptools",
    "fastapi",
    "starlette",
    "httpx",
    "pydantic",
    "pydantic-settings",
    "prometheus-fastapi-instrumentator",
    "sqlalchemy",
    "asyncpg",
    "pwdlib",
    "bcrypt",
    "pyotp",
    "argon2-cffi-bindings",
    "structlog",
    "redis",
    "protobuf",
    "pip",
}


def _canonical(name: str) -> str:
    canonical = re.sub(r"[-_.\s]+", "-", name.strip()).lower()
    return _ALIASES.get(canonical, canonical)


def documented_baseline(text: str) -> tuple[dict[str, str], list[str]]:
    """Return {package: version} named in pins lists, plus unparseable items."""
    documented: dict[str, str] = {}
    problems: list[str] = []
    for match in _PINS_LIST_RE.finditer(text):
        items = re.sub(r"\s+", " ", match.group("items")).strip()
        for item in re.split(r", (?:and )?| and ", items):
            parsed = _ITEM_RE.match(item.strip())
            if parsed is None:
                problems.append(f"cannot read a 'Name X.Y.Z' baseline item from {item!r}")
                continue
            name = _canonical(parsed.group("name"))
            if documented.get(name, parsed.group("version")) != parsed.group("version"):
                problems.append(f"{name} is named with two versions")
            documented[name] = parsed.group("version")
    return documented, problems


def installed_pins(entrypoint: Path) -> dict[str, str]:
    """Exact pins reachable from a requirements file through ``-r`` includes."""
    pins: dict[str, str] = {}
    seen: set[Path] = set()

    def visit(path: Path) -> None:
        path = path.resolve()
        if path in seen:
            return
        seen.add(path)
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.split(" #", 1)[0].strip()
            if line.startswith("-r "):
                visit(path.parent / line[3:].strip())
                continue
            match = _PIN_RE.match(line)
            if match is None or "*" in match.group("version"):
                continue
            name = _canonical(match.group("name"))
            if pins.get(name, match.group("version")) != match.group("version"):
                raise AssertionError(f"{name} has conflicting exact pins under {entrypoint}")
            pins[name] = match.group("version")

    visit(entrypoint)
    return pins


def baseline_drift(text: str, pins: dict[str, str]) -> list[str]:
    documented, problems = documented_baseline(text)
    for name, version in sorted(documented.items()):
        locked = pins.get(name)
        if locked is None:
            problems.append(f"{name} {version} is documented but not pinned by the dev lock")
        elif locked != version:
            problems.append(f"{name}: README names {version}, the dev lock pins {locked}")
    return problems


def test_readme_baseline_versions_equal_the_dev_lock_pins() -> None:
    text = README.read_text(encoding="utf-8")
    assert baseline_drift(text, installed_pins(DEV_ENTRYPOINT)) == []


def test_readme_baseline_names_every_reviewed_package() -> None:
    documented, problems = documented_baseline(README.read_text(encoding="utf-8"))
    assert problems == []
    assert REQUIRED_NAMES - documented.keys() == set()


SAMPLE = (
    "Keep bounds. The reviewed test/tooling baseline pins\n"
    "Ruff 0.17.7, Mypy 2.4.1, Syrupy 6.1.1, pytest-postgresql 9.1.1 and Filelock 4.3.3;\n"
    "other text. The reviewed web-framework family (#224) pins FastAPI 0.168.0 and the\n"
    "Prometheus instrumentator 8.1.1. `a_test` pins that exact FastAPI release.\n"
)
SAMPLE_PINS = {
    "ruff": "0.17.7",
    "mypy": "2.4.1",
    "syrupy": "6.1.1",
    "pytest-postgresql": "9.1.1",
    "filelock": "4.3.3",
    "fastapi": "0.168.0",
    "prometheus-fastapi-instrumentator": "8.1.1",
}


def test_sample_baseline_matches() -> None:
    documented, problems = documented_baseline(SAMPLE)
    assert problems == []
    assert documented == SAMPLE_PINS
    assert baseline_drift(SAMPLE, SAMPLE_PINS) == []


@pytest.mark.parametrize(
    ("seeded", "expected"),
    [
        (SAMPLE.replace("pytest-postgresql 9.1.1", "pytest-postgresql 9.1.0"), "pytest-postgresql: README names 9.1.0"),
        (SAMPLE.replace("Filelock 4.3.3", "Filelock 4.3.4"), "filelock: README names 4.3.4"),
        (SAMPLE.replace("instrumentator 8.1.1", "instrumentator 8.1.0"), "prometheus-fastapi-instrumentator"),
        (SAMPLE.replace("Mypy 2.4.1", "Mypy two"), "cannot read"),
        (SAMPLE.replace("Syrupy 6.1.1,", "Syrupy 6.1.1, Hypothesis 6.0.0,"), "hypothesis 6.0.0 is documented"),
    ],
)
def test_seeded_drift_is_reported(seeded: str, expected: str) -> None:
    problems = baseline_drift(seeded, SAMPLE_PINS)
    assert any(expected in problem for problem in problems), problems


def test_seeded_lock_drift_is_reported() -> None:
    pins = dict(SAMPLE_PINS, ruff="0.17.8")
    assert baseline_drift(SAMPLE, pins) == ["ruff: README names 0.17.7, the dev lock pins 0.17.8"]


def test_installed_pins_follow_includes_and_reject_conflicts(tmp_path: Path) -> None:
    (tmp_path / "runtime.txt").write_text("fastapi==0.168.0\nbcrypt==5.1.0  # backend\nhttpx>=0.28\n")
    (tmp_path / "lock.txt").write_text("# generated\nFastAPI==0.168.0\nSQLAlchemy==2.1.10\n")
    entry = tmp_path / "dev.txt"
    entry.write_text("-r runtime.txt\n-r lock.txt\n")
    assert installed_pins(entry) == {"fastapi": "0.168.0", "bcrypt": "5.1.0", "sqlalchemy": "2.1.10"}
    (tmp_path / "lock.txt").write_text("fastapi==0.135.4\n")
    with pytest.raises(AssertionError, match="conflicting exact pins"):
        installed_pins(entry)


def pre_commit_ruff_rev(text: str) -> str:
    """The ruff-pre-commit hook version, without its leading ``v``."""
    revs = [match.group("version") for match in _RUFF_HOOK_REV_RE.finditer(text)]
    assert len(revs) == 1, f"expected one ruff-pre-commit repo with a rev, found {revs}"
    return revs[0]


def pre_commit_ruff_drift(text: str, pins: dict[str, str]) -> list[str]:
    rev = pre_commit_ruff_rev(text)
    if rev == pins.get("ruff"):
        return []
    return [f"ruff: .pre-commit-config.yaml pins v{rev}, the dev lock pins {pins.get('ruff')}"]


def test_pre_commit_ruff_hook_matches_the_dev_lock_ruff_pin() -> None:
    text = PRE_COMMIT_CONFIG.read_text(encoding="utf-8")
    assert pre_commit_ruff_drift(text, installed_pins(DEV_ENTRYPOINT)) == []


PRE_COMMIT_SAMPLE = (
    "repos:\n  - repo: https://github.com/astral-sh/ruff-pre-commit\n    rev: v0.17.7\n    hooks:\n      - id: ruff\n"
)


def test_seeded_pre_commit_ruff_drift_is_reported() -> None:
    assert pre_commit_ruff_drift(PRE_COMMIT_SAMPLE, SAMPLE_PINS) == []
    assert pre_commit_ruff_drift(PRE_COMMIT_SAMPLE.replace("v0.17.7", "v0.17.6"), SAMPLE_PINS) == [
        "ruff: .pre-commit-config.yaml pins v0.17.6, the dev lock pins 0.17.7"
    ]
    with pytest.raises(AssertionError, match="expected one ruff-pre-commit repo"):
        pre_commit_ruff_rev(PRE_COMMIT_SAMPLE.replace("    rev: v0.17.7\n", ""))
