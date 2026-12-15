"""Seeded-violation tests for scripts/quality/validate_additive_evidence_docs.py.

Dated evidence under docs/audits/, docs/dora-ict-register/ and
docs/security/reports/ may only gain lines. Each test builds a throwaway git
repository, seeds one change and runs the real CLI against a base commit.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "quality" / "validate_additive_evidence_docs.py"
AUDIT = "docs/audits/2026-01-01-audit.md"
DORA = "docs/dora-ict-register/evidence.json"
REPORT = "docs/security/reports/scan-2026-01-01.md"
TRAILERS = "\n\nCo-Authored-By: Example <noreply@example.com>\nClaude-Session: https://example.invalid/session"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, timeout=30
    ).stdout.strip()


def _write(root: Path, rel_path: str, content: str | bytes) -> None:
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8", newline="")


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", message)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    _git(tmp_path, "init", "-q", "--initial-branch=main")
    _git(tmp_path, "config", "user.name", "RiskHub Test")
    _git(tmp_path, "config", "user.email", "riskhub@example.com")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _write(tmp_path, AUDIT, "# Audit\n\n- finding one\n- finding two\n")
    _write(tmp_path, DORA, '{\n  "items": [\n    "a"\n  ]\n}\n')
    _write(tmp_path, REPORT, "# Scan\n\nNo findings.")
    _write(tmp_path, "docs/guide.md", "# Guide\n\nold text\n")
    base = _commit(tmp_path, "baseline")
    return tmp_path, base


def _run(root: Path, base: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo-root", str(root), "--base-ref", base],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _assert_violation(result: subprocess.CompletedProcess[str], path: str) -> None:
    assert result.returncode == 1, result.stdout + result.stderr
    assert path in result.stdout + result.stderr


def test_unchanged_tree_passes(repo: tuple[Path, str]) -> None:
    root, base = repo
    result = _run(root, base)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passed" in result.stdout


def test_appended_and_inserted_lines_pass(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\n- finding one\n- inserted note\n- finding two\n\n2026-12-14: dated note\n")
    # The last line had no newline; terminating it and appending keeps the line.
    _write(root, REPORT, "# Scan\n\nNo findings.\n\n2026-12-14: re-scan clean.\n")
    _write(root, "docs/audits/new-audit-2026-12-14.md", "# New audit\n")
    _commit(root, "Add dated notes")
    result = _run(root, base)
    assert result.returncode == 0, result.stdout + result.stderr


def test_modified_line_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\n- finding one (resolved)\n- finding two\n")
    _commit(root, "Rewrite a finding")
    result = _run(root, base)
    _assert_violation(result, AUDIT)
    assert "- finding one" in result.stdout


def test_deleted_line_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\n- finding two\n")
    _commit(root, "Drop a finding")
    _assert_violation(_run(root, base), AUDIT)


def test_appending_to_an_unterminated_last_line_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, REPORT, "# Scan\n\nNo findings. Superseded.\n")
    _commit(root, "Extend the last line")
    _assert_violation(_run(root, base), REPORT)


def test_json_entry_added_by_editing_a_line_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, DORA, '{\n  "items": [\n    "a",\n    "b"\n  ]\n}\n')
    _commit(root, "Append a JSON entry")
    _assert_violation(_run(root, base), DORA)


@pytest.mark.parametrize("reviewed", [False, True])
def test_register_diagnostics_omit_original_values(repo: tuple[Path, str], reviewed: bool) -> None:
    root, _ = repo
    _write(root, DORA, '{"name": "fictional-sensitive-example"}\n')
    base = _commit(root, "Example evidence")
    _write(root, DORA, '{"name": "anonymous"}\n')
    note = f"\n\nEvidence-Correction: {DORA} Remove identifying labels." if reviewed else ""
    _commit(root, "Anonymize register evidence" + note)
    result = _run(root, base)
    assert result.returncode == (0 if reviewed else 1)
    assert DORA in result.stdout and "line 1 modified or deleted" in result.stdout
    assert "fictional-sensitive-example" not in result.stdout + result.stderr


def test_deleted_file_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    (root / REPORT).unlink()
    _commit(root, "Delete a report")
    result = _run(root, base)
    _assert_violation(result, REPORT)
    assert "deleted" in result.stdout


def test_moved_file_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    (root / "docs" / "archive").mkdir()
    _git(root, "mv", AUDIT, "docs/archive/2026-01-01-audit.md")
    _commit(root, "Move an audit out of the evidence tree")
    _assert_violation(_run(root, base), AUDIT)


def test_uncommitted_modification_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit (edited)\n\n- finding one\n- finding two\n")
    _assert_violation(_run(root, base), AUDIT)
    _assert_violation(_run(root, "HEAD"), AUDIT)


def test_binary_change_fails(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "docs/security/reports/shot.png", b"\x89PNG\r\n\x1a\n\x00\x01")
    base = _commit(root, "Add a screenshot")
    _write(root, "docs/security/reports/shot.png", b"\x89PNG\r\n\x1a\n\x00\x02")
    _commit(root, "Replace the screenshot")
    _assert_violation(_run(root, base), "docs/security/reports/shot.png")


def _fork_feature_branch(root: Path) -> None:
    _git(root, "checkout", "-q", "-b", "feature")


def test_main_moving_ahead_in_a_protected_file_does_not_fail_the_branch(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _fork_feature_branch(root)
    _write(root, "docs/guide.md", "# Guide\n\nbranch text\n")
    _commit(root, "Branch work outside the evidence tree")
    _git(root, "checkout", "-q", "main")
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n\n2026-12-14: main-only dated note\n")
    main_tip = _commit(root, "Main adds a dated note")
    _git(root, "checkout", "-q", "feature")
    # Only the branch's own changes count: main's later line is not the branch's deletion.
    result = _run(root, main_tip)
    assert result.returncode == 0, result.stdout + result.stderr


def test_branch_editing_a_protected_line_fails_after_main_moved_ahead(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _fork_feature_branch(root)
    _write(root, AUDIT, "# Audit\n\n- finding one (rewritten)\n- finding two\n")
    _commit(root, "Branch rewrites a finding")
    _git(root, "checkout", "-q", "main")
    _write(root, REPORT, "# Scan\n\nNo findings.\n\n2026-12-14: main-only re-scan\n")
    main_tip = _commit(root, "Main adds a dated note elsewhere")
    _git(root, "checkout", "-q", "feature")
    result = _run(root, main_tip)
    _assert_violation(result, AUDIT)
    assert REPORT not in result.stdout


def test_branch_deleting_a_file_main_later_extended_fails(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _fork_feature_branch(root)
    (root / AUDIT).unlink()
    _commit(root, "Branch deletes an audit")
    _git(root, "checkout", "-q", "main")
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n\n2026-12-14: main-only note\n")
    main_tip = _commit(root, "Main extends the audit")
    _git(root, "checkout", "-q", "feature")
    _assert_violation(_run(root, main_tip), AUDIT)


def test_base_without_a_merge_base_fails_closed(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _git(root, "checkout", "-q", "--orphan", "unrelated")
    _write(root, AUDIT, "# Unrelated audit\n")
    unrelated = _commit(root, "Unrelated history")
    _git(root, "checkout", "-q", "main")
    result = _run(root, unrelated)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "merge-base" in result.stderr


def test_criss_cross_history_with_two_merge_bases_fails_closed(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _fork_feature_branch(root)
    _write(root, "docs/guide.md", "# Guide\n\nbranch text\n")
    _commit(root, "Branch work outside the evidence tree")
    _git(root, "checkout", "-q", "main")
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n\n2026-12-14: main-only dated note\n")
    _commit(root, "Main adds a dated note")
    # Criss-cross: each side merges the other's pre-merge tip, so the two tips
    # have two merge bases, the branch-side one without main's dated note.
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "feature~0")
    _git(root, "checkout", "-q", "feature")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "main^1")
    main_tip = _git(root, "rev-parse", "main")
    assert len(_git(root, "merge-base", "--all", main_tip, "HEAD").split()) == 2
    # The branch deletes the line main added; a branch-side merge base would miss it.
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n")
    _commit(root, "Branch drops main's dated note")
    result = _run(root, main_tip)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "ambiguous merge base" in result.stderr
    assert "rebase onto the base branch" in result.stderr


def test_base_that_already_contains_head_fails_closed(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n\n2026-12-14: dated note\n")
    before = _commit(root, "Add a dated note")
    # A force-push that rewinds the branch: the push's "before" commit is a
    # descendant of HEAD, so the merge base is HEAD and nothing would be compared.
    _git(root, "reset", "-q", "--hard", base)
    result = _run(root, before)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "already contains HEAD" in result.stderr


@pytest.mark.parametrize("base_ref", ["HEAD", "sha"])
def test_base_equal_to_head_still_checks_the_working_tree(repo: tuple[Path, str], base_ref: str) -> None:
    root, _ = repo
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n\n2026-12-14: dated note\n")
    head = _commit(root, "Add a dated note")
    ref = head if base_ref == "sha" else "HEAD"
    # The first-push fallback passes HEAD itself: committed work passes, uncommitted edits are checked.
    result = _run(root, ref)
    assert result.returncode == 0, result.stdout + result.stderr
    _write(root, AUDIT, "# Audit\n\n- finding one\n")
    _assert_violation(_run(root, ref), AUDIT)


SHOT = "docs/security/reports/shot.png"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # NUL bytes, no trailing newline: append newline-terminated lines.
        (b"\x89PNG\r\n\x1a\n\x00\x01", b"\x89PNG\r\n\x1a\n\x00\x01\nappended\n"),
        # NUL bytes ending in a newline: insert a line before and append one after.
        (b"\x00bin\nary\n", b"inserted\n\x00bin\nary\nappended\n"),
        # Not UTF-8 (no NUL byte): append a line.
        (b"\xff\xfe\xfd raw\n", b"\xff\xfe\xfd raw\nappended\n"),
    ],
    ids=["nul-unterminated", "nul-newline-terminated", "non-utf8"],
)
def test_binary_file_must_stay_identical_even_when_only_lines_are_added(
    repo: tuple[Path, str], old: bytes, new: bytes
) -> None:
    root, _ = repo
    _write(root, SHOT, old)
    base = _commit(root, "Add a binary evidence file")
    _write(root, SHOT, new)
    _commit(root, "Add lines to the binary file")
    result = _run(root, base)
    _assert_violation(result, SHOT)
    assert "binary" in result.stdout


def test_unchanged_binary_file_passes_beside_an_appended_text_note(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _write(root, SHOT, b"\x89PNG\r\n\x1a\n\x00\x01")
    base = _commit(root, "Add a binary evidence file")
    _write(root, AUDIT, "# Audit\n\n- finding one\n- finding two\n\n2026-12-14: dated note \u2713\n")
    _commit(root, "Add a dated note")
    result = _run(root, base)
    assert result.returncode == 0, result.stdout + result.stderr


def test_symlink_target_must_stay_identical(repo: tuple[Path, str]) -> None:
    root, _ = repo
    link = root / "docs" / "audits" / "latest.md"
    link.symlink_to("2026-01-01-audit.md")
    base = _commit(root, "Point latest at the audit")
    link.unlink()
    link.symlink_to("2026-01-01-audit.md\nextra")
    _commit(root, "Retarget the link with an appended line")
    _assert_violation(_run(root, base), "docs/audits/latest.md")


def test_paths_outside_the_evidence_tree_are_ignored(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "docs/guide.md", "# Guide\n\nnew text\n")
    _write(root, "docs/auditsX/notes.md", "x\n")
    _commit(root, "Edit a living guide")
    assert _run(root, base).returncode == 0


def test_correction_trailer_waives_only_its_named_path(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\n- finding one (typo fixed)\n- finding two\n")
    _write(root, REPORT, "# Scan\n\nOne finding.")
    _commit(
        root,
        "Correct a recorded finding\n\nThe finding text was mistyped."
        f"\n\nEvidence-Correction: {AUDIT} the finding text was mistyped" + TRAILERS,
    )
    result = _run(root, base)
    _assert_violation(result, REPORT)
    assert re.search(rf"^waived: {re.escape(AUDIT)}", result.stdout, re.MULTILINE), result.stdout
    assert re.search(rf"^violation: {re.escape(REPORT)}", result.stdout, re.MULTILINE), result.stdout
    assert not re.search(rf"^violation: {re.escape(AUDIT)}", result.stdout, re.MULTILINE)


def test_correction_trailer_waives_a_deletion(repo: tuple[Path, str]) -> None:
    root, base = repo
    (root / REPORT).unlink()
    _commit(
        root,
        "Remove a report recorded against the wrong repository\n\n"
        f"Evidence-Correction: {REPORT} recorded against the wrong repository",
    )
    result = _run(root, base)
    assert result.returncode == 0, result.stdout + result.stderr


def test_correction_trailer_on_the_base_side_does_not_waive(repo: tuple[Path, str]) -> None:
    root, _ = repo
    base = _commit(root, f"Empty\n\nEvidence-Correction: {AUDIT} declared before the base")
    _write(root, AUDIT, "# Audit\n\nrewritten\n")
    _commit(root, "Rewrite without a trailer")
    _assert_violation(_run(root, base), AUDIT)


@pytest.mark.parametrize(
    "trailer",
    [
        f"Evidence-Correction: {AUDIT}",
        f"Evidence-Correction: {AUDIT}   ",
        "Evidence-Correction: docs/guide.md not an evidence file",
        "Evidence-Correction: docs/audits/ a whole directory",
        "Evidence-Correction: docs/audits/../guide.md path traversal",
    ],
)
def test_malformed_correction_trailer_fails(repo: tuple[Path, str], trailer: str) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\nrewritten\n")
    _commit(root, f"Rewrite\n\n{trailer}")
    result = _run(root, base)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Evidence-Correction" in result.stdout


def test_lookalike_trailer_keys_do_not_waive(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, AUDIT, "# Audit\n\nrewritten\n")
    _commit(
        root,
        "Rewrite\n\n"
        f"  Evidence-Correction: {AUDIT} indented\n"
        f"Evidence-Corrections: {AUDIT} plural\n"
        f"evidence-correction: {AUDIT} lower case",
    )
    _assert_violation(_run(root, base), AUDIT)


@pytest.mark.parametrize(
    "line",
    [
        f"evidence-correction: {AUDIT} lower case",
        f"EVIDENCE-CORRECTION: {AUDIT} upper case",
        f"Evidence-correction: {AUDIT} mixed case",
        f"  Evidence-Correction: {AUDIT} indented",
        f"Evidence-Corrections: {AUDIT} plural",
        f"Evidence-Correction : {AUDIT} space before the colon",
        f"Evidence_Correction: {AUDIT} underscore",
    ],
)
def test_lookalike_trailer_key_is_malformed_even_without_a_protected_change(repo: tuple[Path, str], line: str) -> None:
    root, base = repo
    _commit(root, f"Empty change\n\n{line}")
    result = _run(root, base)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "malformed Evidence-Correction" in result.stdout, result.stdout


def test_unknown_base_ref_fails_closed(repo: tuple[Path, str]) -> None:
    root, _ = repo
    result = _run(root, "no-such-ref")
    assert result.returncode == 2
    assert "no-such-ref" in result.stderr


def test_repo_contracts_target_runs_the_validator_with_the_shared_base_ref() -> None:
    makefile = (REPO_ROOT / "scripts" / "Makefile").read_text(encoding="utf-8")
    target = re.search(r"^quality-repo-contracts:\n((?:\t.*\n)+)", makefile, re.MULTILINE)
    assert target is not None
    assert (
        '\tpython3 scripts/quality/validate_additive_evidence_docs.py --base-ref="$$AUTHZ_CONTRACT_BASE_REF"\n'
        in target.group(1)
    )


def test_current_checkout_passes_against_its_own_head() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--base-ref", "HEAD"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "protected evidence files" in result.stdout
