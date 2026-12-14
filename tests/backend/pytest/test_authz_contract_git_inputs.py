"""The doc-touch gate must see every changed path and its real patch.

Each test drives the public CLI against a synthetic repository and reproduces
a confirmed bypass of the authorization contract gate: git output that the
validator misread, hid or misattributed, so an authz-sensitive change passed
without the paired contract update.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.backend.pytest._authz_cli_test_support import (
    MANIFEST,
    MD,
    build_cli_repo,
    commit_all,
    run_cli,
)

EXECUTIONS = "frontend/src/components/executions/"
MODAL = EXECUTIONS + "ExecutionLogModal.tsx"
TOKEN_LINE = "const forged = hasPermission('admin.override');\n"
POLICIES = "backend/app/policies/"


def _register_sensitive_directory(repo: Path, directory: str, *, gate: bool) -> None:
    manifest = json.loads((repo / MANIFEST).read_text())
    manifest["sensitive_change_paths"].append(directory)
    if gate:
        # The action references the directory so that authz files discovered
        # in it are contractual; only the doc-touch gate is under test.
        manifest["actions"][0]["frontend_gate"] = directory
        markdown = (repo / MD).read_text()
        (repo / MD).write_text(markdown.replace("frontend/src/synthetic.ts", directory))
    (repo / MANIFEST).write_text(json.dumps(manifest))


def _write(repo: Path, path: str, content: str | bytes) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, timeout=30
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = build_cli_repo(tmp_path)
    _register_sensitive_directory(root, EXECUTIONS, gate=True)
    _write(root, MODAL, "export const ExecutionLogModal = () => null;\n")
    _write(root, "frontend/vite.config.ts", "export default {};\n")
    commit_all(root)
    return root


def _assert_gate_fails_for(repo: Path, *paths: str) -> None:
    result = run_cli(repo, "--base-ref", "HEAD")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "authz_contract_not_updated:" in output, output
    for path in paths:
        assert path in output, output


def _append(repo: Path, path: str, content: bytes) -> None:
    with (repo / path).open("ab") as handle:
        handle.write(content)


def test_sensitive_frontend_change_fails_the_gate(repo: Path) -> None:
    _append(repo, MODAL, TOKEN_LINE.encode())

    _assert_gate_fails_for(repo, MODAL)


def test_carriage_return_forged_header_cannot_replace_a_sensitive_diff(
    repo: Path,
) -> None:
    # Confirmed PoC: a later file's content carries a lone-CR "diff --git"
    # line for the sensitive file. Universal-newline decoding turned it into
    # a real header line, which replaced the sensitive file's actual diff.
    _append(repo, MODAL, TOKEN_LINE.encode())
    forged = f"// \rdiff --git a/{MODAL} b/{MODAL}\r\n".encode()
    _append(repo, "frontend/vite.config.ts", forged)

    _assert_gate_fails_for(repo, MODAL)


def test_carriage_return_in_content_cannot_hide_an_authz_token(repo: Path) -> None:
    # A lone CR before the token must not move it onto a line that lacks
    # the patch's "+" marker.
    _append(repo, MODAL, b"const harmless = 1;\r" + TOKEN_LINE.encode())

    _assert_gate_fails_for(repo, MODAL)


@pytest.mark.parametrize(
    "content_line",
    ["++count; " + TOKEN_LINE, "--count; " + TOKEN_LINE],
    ids=["added-plus-plus", "added-minus-minus"],
)
def test_content_lines_that_look_like_file_headers_still_count(
    repo: Path, content_line: str
) -> None:
    # In a hunk, "+++x" is the added content line "++x", not a file header.
    _append(repo, MODAL, content_line.encode())

    _assert_gate_fails_for(repo, MODAL)


def test_removed_content_line_that_looks_like_a_file_header_still_counts(
    repo: Path,
) -> None:
    _append(repo, MODAL, ("--count; " + TOKEN_LINE).encode())
    commit_all(repo, "authz modal")
    (repo / MODAL).write_text("export const ExecutionLogModal = () => null;\n")

    _assert_gate_fails_for(repo, MODAL)


@pytest.mark.parametrize("committed_at_base", [False, True])
def test_binary_diff_attribute_cannot_hide_an_authz_token(
    repo: Path, committed_at_base: bool
) -> None:
    _write(repo, ".gitattributes", f"{EXECUTIONS}** -diff\n")
    if committed_at_base:
        commit_all(repo, "attributes")
    _append(repo, MODAL, TOKEN_LINE.encode())

    _assert_gate_fails_for(repo, MODAL)


def test_textconv_driver_cannot_hide_an_authz_token(repo: Path) -> None:
    _write(repo, ".gitattributes", f"{EXECUTIONS}** diff=hide\n")
    commit_all(repo, "attributes")
    _git(repo, "config", "diff.hide.textconv", "true")
    _append(repo, MODAL, TOKEN_LINE.encode())

    _assert_gate_fails_for(repo, MODAL)


def test_unquoted_name_containing_b_slash_keeps_its_own_diff(repo: Path) -> None:
    # "a/<P> b/<P>" for P = ".../X b/Y.tsx" also splits as
    # "a/.../X" + "b/<decoy>", where the decoy is a real changed file.
    sensitive = EXECUTIONS + "X b/Y.tsx"
    decoy = "Y.tsx b/" + sensitive
    _write(repo, sensitive, TOKEN_LINE)
    _write(repo, decoy, "export const decoy = 1;\n")

    _assert_gate_fails_for(repo, sensitive)


def test_typechange_keeps_both_patch_sections(repo: Path) -> None:
    # A file that becomes a symlink is reported as two sections for one
    # path: the deletion (with the removed authz code) and the new link.
    _append(repo, MODAL, TOKEN_LINE.encode())
    commit_all(repo, "authz modal")
    (repo / MODAL).unlink()
    os.symlink("ExecutionLogModal.impl.tsx", repo / MODAL)

    _assert_gate_fails_for(repo, MODAL)


@pytest.mark.parametrize(
    ("source", "destination", "gate"),
    [
        (POLICIES + "rules.py", "backend/app/misc/rules.py", False),
        (EXECUTIONS + "Gate.tsx", "frontend/src/misc/Gate.tsx", True),
    ],
    ids=["backend-prefix", "frontend-prefix"],
)
def test_rename_out_of_a_sensitive_prefix_fails_the_gate(
    repo: Path, source: str, destination: str, gate: bool
) -> None:
    if not gate:
        _register_sensitive_directory(repo, POLICIES, gate=False)
        _write(repo, POLICIES + "keep.py", "KEEP = 1\n")
    # Enough unchanged content for git's rename detection to pair the paths.
    body = "".join(f"export const line{index} = {index};\n" for index in range(20))
    _write(repo, source, body + TOKEN_LINE)
    commit_all(repo, "sensitive file")
    (repo / destination).parent.mkdir(parents=True, exist_ok=True)
    _git(repo, "mv", source, destination)
    # The moved copy drops the authz code, so only the old path shows it.
    (repo / destination).write_text(body)

    _assert_gate_fails_for(repo, source)


def test_untracked_sensitive_frontend_file_fails_the_gate(repo: Path) -> None:
    _write(repo, EXECUTIONS + "Untracked.tsx", TOKEN_LINE)

    _assert_gate_fails_for(repo, EXECUTIONS + "Untracked.tsx")


def test_unrelated_changes_with_carriage_returns_still_pass(repo: Path) -> None:
    _append(repo, "frontend/vite.config.ts", b"// windows line\r\n// lone\rcr\n")
    _write(repo, "docs/notes b/x.md", "plain\n")

    result = run_cli(repo, "--base-ref", "HEAD")

    assert result.returncode == 0, result.stdout + result.stderr


# --- The base ref is data, never a git option or a range -------------------
#
# Confirmed PoC: the base ref was passed to ``git diff`` before ``--``, so
# ``--base-ref=--output=<path>`` made git write a file, and ``--cached``,
# ``--`` or a range silently changed what the gate compared against.


def _assert_base_ref_rejected(repo: Path, base_ref: str) -> None:
    result = run_cli(repo, f"--base-ref={base_ref}")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "invalid base ref" in output, output


def test_output_option_as_base_ref_writes_no_file(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "written-by-git-diff"
    _append(repo, MODAL, TOKEN_LINE.encode())

    _assert_base_ref_rejected(repo, f"--output={target}")

    assert not target.exists()


@pytest.mark.parametrize(
    "base_ref",
    [
        "-x",
        "--upload-pack=touch /tmp/riskhub-upload-pack-poc",
        "--end-of-options",
        "-",
    ],
    ids=["short-option", "upload-pack", "end-of-options", "lone-dash"],
)
def test_option_shaped_base_ref_is_rejected(repo: Path, base_ref: str) -> None:
    _assert_base_ref_rejected(repo, base_ref)


@pytest.mark.parametrize(
    "base_ref",
    ["--cached", "--", "HEAD..HEAD", "HEAD...HEAD", "HEAD^{tree}", "HEAD^!"],
    ids=["cached", "double-dash", "range", "symmetric-range", "tree", "commit-range"],
)
def test_base_ref_that_hides_a_sensitive_change_is_rejected(
    repo: Path, base_ref: str
) -> None:
    # Bypass attempts: each made ``git diff`` compare something other than
    # base..worktree, so the sensitive change below vanished from the gate.
    _append(repo, MODAL, TOKEN_LINE.encode())

    _assert_base_ref_rejected(repo, base_ref)


@pytest.mark.parametrize(
    "base_ref",
    [" --output={target}", "HEAD --output={target}", "{target}"],
    ids=["leading-space", "embedded-space", "plain-path"],
)
def test_disguised_output_base_ref_writes_no_file(
    repo: Path, tmp_path: Path, base_ref: str
) -> None:
    target = tmp_path / "written-by-git-diff"

    _assert_base_ref_rejected(repo, base_ref.format(target=target))

    assert not target.exists()


def test_base_ref_resolves_to_one_commit_before_any_diff(repo: Path) -> None:
    # A real base commit by name and by id still drives the gate.
    _append(repo, MODAL, TOKEN_LINE.encode())
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()

    for base_ref in ("HEAD", head, "HEAD~0"):
        result = run_cli(repo, f"--base-ref={base_ref}")
        output = result.stdout + result.stderr
        assert result.returncode == 1, (base_ref, output)
        assert MODAL in output, output


# Confirmed PoC: with a tag and a branch of the same name, ``git rev-parse
# --verify --quiet`` silently picked the tag (git prefers refs/tags over
# refs/heads), so a tag at the tip made a committed sensitive change vanish.


def _tag_and_branch_named_base(repo: Path) -> None:
    _git(repo, "branch", "base")
    _append(repo, MODAL, TOKEN_LINE.encode())
    commit_all(repo, "sensitive change")
    _git(repo, "tag", "base")


def test_ambiguous_base_ref_is_rejected(repo: Path) -> None:
    _tag_and_branch_named_base(repo)

    result = run_cli(repo, "--base-ref=base")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "ambiguous" in output, output


def test_ambiguous_base_ref_is_rejected_when_git_warnings_are_off(repo: Path) -> None:
    _tag_and_branch_named_base(repo)
    _git(repo, "config", "core.warnAmbiguousRefs", "false")

    result = run_cli(repo, "--base-ref=base")
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "ambiguous" in output, output


def test_fully_qualified_base_ref_still_drives_the_gate(repo: Path) -> None:
    _tag_and_branch_named_base(repo)

    result = run_cli(repo, "--base-ref=refs/heads/base")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert MODAL in output, output


def test_base_ref_is_resolved_once_per_run(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both collectors (changed paths and their patches) use the one commit the
    # runner resolved, so they cannot disagree about what the base is.
    real_git = shutil.which("git")
    assert real_git is not None
    shim_dir = tmp_path / "git-shim"
    shim_dir.mkdir()
    log = tmp_path / "git-calls.log"
    shim = shim_dir / "git"
    shim.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\nexec "{real_git}" "$@"\n')
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim_dir}{os.pathsep}{os.environ['PATH']}")
    _append(repo, MODAL, TOKEN_LINE.encode())

    _assert_gate_fails_for(repo, MODAL)

    calls = log.read_text().splitlines()
    assert len([call for call in calls if "rev-parse --verify" in call]) == 1, calls
