#!/usr/bin/env python3
"""Fail when dated evidence loses or changes a line relative to a base commit.

Point-in-time evidence under ``docs/audits/``, ``docs/dora-ict-register/`` and
``docs/security/reports/`` is additive (docs/DOCUMENTATION_OWNERSHIP.md): a
change may add files and insert or append lines, but every line of every file
that exists at the merge base of ``--base-ref`` and ``HEAD`` must still be
present, in its original order, in the working tree. Comparing with the merge
base, not the base tip, means only the branch's own changes count: lines the
base branch gained after the fork are not the branch's deletions. A modified,
deleted, moved or renamed protected file fails.

The merge base must be unambiguous and must not be ``HEAD`` itself:

- a criss-cross history (the base and ``HEAD`` merged each other) has more than
  one merge base, and a base on the branch side could miss lines the base
  branch added, so the check refuses to pick one; rebase onto the base branch;
- a base that already contains ``HEAD`` (for example the previous tip of a
  force-push that rewound the branch) has ``HEAD`` as its merge base, which
  would compare the working tree only with itself, so the check refuses it.
  ``--base-ref`` naming ``HEAD`` exactly is the deliberate exception: the
  first-push fallback checks the working tree against the last commit.

The comparison is byte-exact and line-based (lines end at ``\\n`` only):

- the old file's lines must form an ordered subsequence of the new file's
  lines, so inserting or appending lines passes and editing any line fails;
- terminating an unterminated last line and appending after it keeps the line;
  extending the unterminated line itself changes it;
- a file that is missing from the working tree (deleted or moved) fails;
- a binary base file (one that contains a NUL byte or is not valid UTF-8) and
  a symlink must stay byte-identical: no lines may be inserted or appended.

The check compares lines, not how a file renders. An insert-only change can
still hide a protected line from readers, for example by adding ``<!--`` and
``-->`` lines around it; reviewers own that judgement for added lines.

Escape hatch: a reviewed correction to dated evidence is declared in a commit
message line that starts exactly with ``Evidence-Correction: <path> <reason>``,
where ``<path>`` is the repository-relative path of one protected file (no
whitespace, no ``..``, not a directory) and ``<reason>`` is non-empty text. The
line may sit anywhere in the message, normally with the other trailers. Only
commits in ``<base-ref>..HEAD`` count, so a declaration that is already part of
the base cannot waive a later change, and uncommitted edits can never be
waived. A declaration waives exactly the named file for the whole range; every
other protected file is still checked. A malformed declaration fails the check
rather than being ignored, and so does a line whose key only resembles the
exact key (another letter case, indentation, a plural, ``_`` for ``-`` or a
space before the colon).

Exit status: 0 when every protected file is additive or waived, 1 on a
violation or malformed declaration, 2 when git cannot resolve the base or its
merge base with ``HEAD``, or the merge base is ambiguous or is ``HEAD`` for a
base other than ``HEAD``.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from riskhub_tools import process

PROTECTED_ROOTS = (
    "docs/audits/",
    "docs/dora-ict-register/",
    "docs/security/reports/",
)
TRAILER_KEY = "Evidence-Correction:"
_TRAILER_RE = re.compile(r"^Evidence-Correction:(?P<value>.*)$")
_DECLARATION_RE = re.compile(r"^ (?P<path>\S+)[ \t]+(?P<reason>\S.*)$")
# Any spelling of the key that is not exactly TRAILER_KEY at the start of the line.
_LOOKALIKE_RE = re.compile(r"^\s*evidence[-_ ]corrections?\s*:", re.IGNORECASE)
_PREVIEW_LIMIT = 120


class GitError(RuntimeError):
    """git could not answer; the check fails closed."""


class UnusableBaseError(RuntimeError):
    """The base gives no single, meaningful merge base; the check fails closed."""


@dataclass(frozen=True)
class BaseEntry:
    path: str
    mode: str
    object_id: str


def _git(repo_root: Path, *args: str) -> bytes:
    result = process.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=repo_root,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(f"git {' '.join(args)} failed: {stderr}")
    return result.stdout


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="surrogateescape")


def resolve_base(repo_root: Path, base_ref: str) -> str:
    return _decode(_git(repo_root, "rev-parse", "--verify", "--end-of-options", f"{base_ref}^{{commit}}")).strip()


def resolve_merge_base(repo_root: Path, base_sha: str) -> str:
    merge_bases = _decode(_git(repo_root, "merge-base", "--all", base_sha, "HEAD")).split()
    if not merge_bases:
        raise GitError(f"git merge-base --all {base_sha} HEAD returned no merge base")
    if len(merge_bases) > 1:
        raise UnusableBaseError(
            f"ambiguous merge base: {base_sha[:12]} and HEAD have {len(merge_bases)} merge bases "
            f"({', '.join(sha[:12] for sha in merge_bases)}), as in a criss-cross merge history; "
            f"rebase onto the base branch"
        )
    head_sha = resolve_base(repo_root, "HEAD")
    if merge_bases[0] == head_sha and base_sha != head_sha:
        raise UnusableBaseError(
            f"base {base_sha[:12]} already contains HEAD, so the merge base is HEAD and nothing "
            f"would be compared; pass the branch's real base (or HEAD to check uncommitted changes)"
        )
    return merge_bases[0]


def protected_base_entries(repo_root: Path, base_sha: str) -> list[BaseEntry]:
    output = _git(repo_root, "ls-tree", "-r", "-z", "--full-tree", base_sha, "--", *PROTECTED_ROOTS)
    entries: list[BaseEntry] = []
    for record in output.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, object_type, object_id = _decode(meta).split(" ")
        if object_type != "blob":
            raise GitError(f"unsupported {object_type} entry under evidence roots: {_decode(raw_path)}")
        entries.append(BaseEntry(path=_decode(raw_path), mode=mode, object_id=object_id))
    return entries


def _current_bytes(repo_root: Path, entry: BaseEntry) -> bytes | None:
    target = repo_root / entry.path
    if entry.mode == "120000":
        if not target.is_symlink():
            return None
        return str(target.readlink()).encode("utf-8", errors="surrogateescape")
    if target.is_symlink() or not target.is_file():
        return None
    return target.read_bytes()


def is_binary(content: bytes) -> bool:
    """A blob with a NUL byte or invalid UTF-8 has no meaningful lines."""
    if b"\0" in content:
        return True
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _lines(content: bytes) -> list[bytes]:
    if not content:
        return []
    lines = content.split(b"\n")
    if content.endswith(b"\n"):
        lines.pop()
    return lines


def first_lost_line(old: bytes, new: bytes) -> tuple[int, bytes] | None:
    """Return (1-based line number, line) of the first old line not retained."""
    new_lines = _lines(new)
    cursor = 0
    for number, line in enumerate(_lines(old), start=1):
        while cursor < len(new_lines) and new_lines[cursor] != line:
            cursor += 1
        if cursor == len(new_lines):
            return number, line
        cursor += 1
    return None


def _preview(line: bytes) -> str:
    text = line.decode("utf-8", errors="backslashreplace")
    return text if len(text) <= _PREVIEW_LIMIT else text[:_PREVIEW_LIMIT] + "..."


def _is_protected_file(path: str) -> bool:
    if path.endswith("/") or "\\" in path:
        return False
    parts = PurePosixPath(path).parts
    if any(part in {"", ".", ".."} for part in parts) or path.startswith("/"):
        return False
    return any(path.startswith(root) and len(path) > len(root) for root in PROTECTED_ROOTS)


def correction_declarations(repo_root: Path, base_sha: str) -> tuple[dict[str, str], list[str]]:
    """Collect Evidence-Correction declarations from commits in base..HEAD."""
    commits = _decode(_git(repo_root, "rev-list", f"{base_sha}..HEAD")).split()
    waived: dict[str, str] = {}
    errors: list[str] = []
    for sha in commits:
        message = _decode(_git(repo_root, "log", "-1", "--no-color", "--format=%B", sha))
        for line in message.split("\n"):
            match = _TRAILER_RE.match(line)
            if match is None:
                if _LOOKALIKE_RE.match(line):
                    errors.append(
                        f"malformed {TRAILER_KEY} line in {sha[:12]}: {line.strip()!r} "
                        f"(the key must be exactly '{TRAILER_KEY}' at the start of the line)"
                    )
                continue
            declaration = _DECLARATION_RE.match(match.group("value").rstrip())
            if declaration is None:
                errors.append(
                    f"malformed {TRAILER_KEY} line in {sha[:12]}: {line.strip()!r} "
                    f"(expected '{TRAILER_KEY} <protected file path> <reason>')"
                )
                continue
            path = declaration.group("path")
            if not _is_protected_file(path):
                errors.append(
                    f"{TRAILER_KEY} in {sha[:12]} names {path!r}, which is not a file under "
                    f"{', '.join(PROTECTED_ROOTS)}"
                )
                continue
            waived.setdefault(path, f"{sha[:12]}: {declaration.group('reason').strip()}")
    return waived, errors


def validate(repo_root: Path, base_ref: str) -> tuple[list[str], list[str], int]:
    base_sha = resolve_base(repo_root, base_ref)
    waived, errors = correction_declarations(repo_root, base_sha)
    violations: list[str] = []
    notes: list[str] = []
    entries = protected_base_entries(repo_root, resolve_merge_base(repo_root, base_sha))
    for entry in entries:
        current = _current_bytes(repo_root, entry)
        if current is None:
            problem = "deleted or moved"
        else:
            old = _git(repo_root, "cat-file", "blob", entry.object_id)
            if old == current:
                continue
            if entry.mode == "120000":
                problem = "symlink target changed (a symlink must stay identical)"
            elif is_binary(old):
                problem = "binary file changed (a binary file must stay identical)"
            else:
                lost = first_lost_line(old, current)
                if lost is None:
                    continue
                number, line = lost
                problem = f"line {number} modified or deleted"
                # Both violations and reviewed corrections are published in CI logs.
                if not entry.path.startswith("docs/dora-ict-register/"):
                    problem += f": {_preview(line)!r}"
        if entry.path in waived:
            notes.append(f"waived: {entry.path} ({problem}) by {waived[entry.path]}")
        else:
            violations.append(f"violation: {entry.path}: {problem}")
    return violations + [f"violation: {error}" for error in errors], notes, len(entries)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base-ref",
        default="HEAD",
        help="base branch; evidence is compared at its merge base with HEAD (default HEAD)",
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    try:
        violations, notes, checked = validate(args.repo_root, args.base_ref)
    except (GitError, UnusableBaseError) as exc:
        print(f"additive evidence check cannot run for base {args.base_ref!r}: {exc}", file=sys.stderr)
        return 2
    for note in notes:
        print(note)
    if violations:
        for violation in violations:
            print(violation)
        print(
            f"Additive evidence docs validation failed against {args.base_ref}: dated evidence only gains "
            f"lines; add a dated note instead, or declare a reviewed correction with "
            f"'{TRAILER_KEY} <path> <reason>' in a commit message (docs/development/README.md)."
        )
        return 1
    print(
        f"Additive evidence docs validation passed: {checked} protected evidence files checked against {args.base_ref}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
