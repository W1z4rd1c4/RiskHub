"""docs/agent/SKILLS_RESOLUTION.md says the repository ships no skills.

The claim holds while no `.codex/` path is tracked and `.gitignore` keeps
`.codex/` ignored; this test fails if either changes without the doc.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILLS_DOC = REPO_ROOT / "docs" / "agent" / "SKILLS_RESOLUTION.md"
GITIGNORE = REPO_ROOT / ".gitignore"
NO_REPO_SKILLS_CLAIM = "The repository ships no skills."


def skills_doc_drift(doc: str, tracked_paths: list[str], gitignore: str) -> list[str]:
    if NO_REPO_SKILLS_CLAIM not in doc:
        return []
    errors = [f"{path} is tracked" for path in tracked_paths if path == ".codex" or path.startswith(".codex/")]
    if ".codex/" not in (line.strip() for line in gitignore.splitlines()):
        errors.append(".gitignore no longer ignores .codex/")
    return errors


def _tracked_paths() -> list[str]:
    output = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, check=True, capture_output=True).stdout
    return [path for path in output.decode("utf-8").split("\0") if path]


def test_skills_doc_claim_matches_the_tracked_tree() -> None:
    doc = SKILLS_DOC.read_text(encoding="utf-8")
    assert NO_REPO_SKILLS_CLAIM in doc
    assert skills_doc_drift(doc, _tracked_paths(), GITIGNORE.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("tracked", "gitignore", "expected"),
    [
        ([".codex/skills/review/SKILL.md"], ".codex/\n", [".codex/skills/review/SKILL.md is tracked"]),
        (["docs/agent/SKILLS_RESOLUTION.md"], ".agent/\n", [".gitignore no longer ignores .codex/"]),
    ],
)
def test_seeded_skills_doc_drift_is_reported(tracked: list[str], gitignore: str, expected: list[str]) -> None:
    doc = SKILLS_DOC.read_text(encoding="utf-8")
    assert skills_doc_drift(doc, tracked, gitignore) == expected
