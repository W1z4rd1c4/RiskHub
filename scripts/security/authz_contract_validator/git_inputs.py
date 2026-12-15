"""Git input collection for authorization contract validation.

Paths and patches must come back exactly as git tracks them, whatever the
file content, path spelling, attributes or user configuration:

- git runs with bytes output; every record is decoded explicitly as UTF-8 with
  ``surrogateescape`` (lossless, so a path keeps its identity on disk), and
  patches are split on ``\\n`` only. Universal-newline decoding would turn a
  lone ``\\r`` in file content into a line break and let content forge a
  ``diff --git`` header;
- rename detection is off, so a file moved out of a sensitive directory is
  reported under its old path (deleted) as well as its new one (added);
- ``--text --no-textconv --no-ext-diff`` stop ``.gitattributes`` (``-diff``,
  ``binary``, ``diff=<driver>``) and diff drivers from hiding patch content;
- file lists are NUL-terminated (``-z``) and patch headers are decoded from
  git's C quoting, then must name the same path on both sides. Several
  sections for one path (a type change) are merged, never replaced, and a
  section that names no changed path, or a changed path without a section,
  fails closed;
- untracked files get a synthesized all-added patch from their content;
- the base ref is data, never an option or a range: a value that starts with
  ``-`` is refused, and the runner resolves the rest once, with
  ``resolve_base_commit`` (``git rev-parse --verify --end-of-options
  <ref>^{commit}``), to exactly one commit id. A name that git reports as
  ambiguous (a tag and a branch alike) is refused rather than resolved to the
  tag. ``changed_files`` and ``changed_file_diffs`` accept only that resolved
  id, and only it reaches ``git diff`` (after ``--end-of-options``). Otherwise
  ``--output=<path>`` writes a file, and ``--cached``, ``--``, ``A..B`` or a
  same-named tag silently change what the gate compares.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

from riskhub_tools import process

DIFF_HEADER_PREFIX = "diff --git "
_C_ESCAPES = {
    "a": 0x07,
    "b": 0x08,
    "t": 0x09,
    "n": 0x0A,
    "v": 0x0B,
    "f": 0x0C,
    "r": 0x0D,
    '"': 0x22,
    "\\": 0x5C,
}
# Explicit prefixes and no colour, renames, external driver or textconv: user
# config (diff.noprefix, diff.mnemonicPrefix, diff.renames, color.ui,
# diff.external) and repository attributes must not change the format or hide
# content.
_DIFF_OPTIONS = (
    "--no-color",
    "--no-renames",
    "--no-ext-diff",
    "--no-textconv",
    "--text",
)


# SHA-1 or SHA-256 object id, exactly as ``git rev-parse --verify`` prints it.
_OBJECT_ID = re.compile(rb"[0-9a-f]{40}|[0-9a-f]{64}")


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="surrogateescape")


def run_git(
    repo_root: Path, *args: str, env_overrides: Mapping[str, str] | None = None
) -> process.CompletedProcess[bytes]:
    """Run git and return raw bytes; callers decode each record explicitly."""
    return process.run(
        ["git", *args],
        cwd=repo_root,
        check=False,
        capture_output=True,
        env=None if env_overrides is None else {**os.environ, **env_overrides},
    )


def _checked_stdout(repo_root: Path, description: str, *args: str) -> bytes:
    result = run_git(repo_root, *args)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"{description} failed:\n{stderr}")
    return result.stdout


def resolve_base_commit(repo_root: Path, base_ref: str) -> str:
    """Resolve ``base_ref`` to exactly one commit id, or raise ``ValueError``.

    Option-shaped values are refused before git sees them, and the
    ``^{commit}`` peel after ``--end-of-options`` makes git treat the value as
    a single revision: ranges (``A..B``, ``A^!``), trees, blobs, pathspecs and
    unknown names all fail ``--verify``. git resolves an ambiguous name (a tag
    and a branch alike) to the tag with only a warning, so the warning is
    forced on, read in the C locale, and refused.
    """
    if not base_ref or base_ref.startswith("-"):
        raise ValueError(f"invalid base ref {base_ref!r}: must name a commit, not an option")
    result = run_git(
        repo_root,
        "-c",
        "core.warnAmbiguousRefs=true",
        "rev-parse",
        "--verify",
        "--end-of-options",
        f"{base_ref}^{{commit}}",
        env_overrides={"LC_ALL": "C"},
    )
    if b"is ambiguous" in result.stderr:
        raise ValueError(
            f"invalid base ref {base_ref!r}: refname is ambiguous; name it in full,"
            " such as refs/heads/<name> or refs/tags/<name>"
        )
    records = result.stdout.split()
    if (
        result.returncode != 0
        or len(records) != 1
        or _OBJECT_ID.fullmatch(records[0]) is None
    ):
        raise ValueError(f"invalid base ref {base_ref!r}: does not resolve to one commit")
    return records[0].decode("ascii")


def _require_resolved_commit(base_commit: str) -> str:
    """Fail closed unless ``base_commit`` is an id from ``resolve_base_commit``."""
    if _OBJECT_ID.fullmatch(base_commit.encode("utf-8", errors="replace")) is None:
        raise ValueError(
            f"invalid base commit {base_commit!r}: pass the id resolve_base_commit returned"
        )
    return base_commit


def _nul_separated(output: bytes) -> list[str]:
    return [_decode(entry) for entry in output.split(b"\0") if entry]


def _changed_tracked_names(repo_root: Path, base_commit: str) -> list[str]:
    """Every path whose content differs from ``base_commit``, both sides of a move.

    ``--name-status`` with renames off lists a move as a deletion of the old
    path and an addition of the new one. Status letters that carry two paths
    (rename/copy) are still parsed, so neither side can drop out.
    """
    output = _checked_stdout(
        repo_root,
        f"git diff for base {base_commit!r}",
        "diff",
        *_DIFF_OPTIONS,
        "--name-status",
        "-z",
        "--end-of-options",
        base_commit,
        "--",
    )
    fields = _nul_separated(output)
    names: list[str] = []
    index = 0
    while index < len(fields):
        status = fields[index]
        width = 2 if status[:1] in {"R", "C"} else 1
        paths = fields[index + 1 : index + 1 + width]
        if not status or len(paths) != width:
            raise RuntimeError(f"cannot parse git name-status output near {status!r}")
        names.extend(paths)
        index += 1 + width
    return names


def _untracked_names(repo_root: Path) -> list[str]:
    output = _checked_stdout(
        repo_root, "git ls-files", "ls-files", "-z", "--others", "--exclude-standard"
    )
    return _nul_separated(output)


def changed_files(repo_root: Path, base_commit: str) -> list[Path]:
    _require_resolved_commit(base_commit)
    names = _changed_tracked_names(repo_root, base_commit) + _untracked_names(repo_root)
    return sorted({Path(name) for name in names})


def _unquote_c_style(quoted: str) -> str | None:
    """Decode one git C-quoted path (including its quotes); None if malformed."""
    if len(quoted) < 2 or quoted[0] != '"' or quoted[-1] != '"':
        return None
    body = quoted[1:-1]
    decoded = bytearray()
    index = 0
    while index < len(body):
        char = body[index]
        if char == '"':
            return None
        if char != "\\":
            decoded.extend(char.encode("utf-8", errors="surrogateescape"))
            index += 1
            continue
        escape = body[index + 1 : index + 2]
        if escape in _C_ESCAPES:
            decoded.append(_C_ESCAPES[escape])
            index += 2
            continue
        octal = body[index + 1 : index + 4]
        if len(octal) == 3 and all(digit in "01234567" for digit in octal):
            decoded.append(int(octal, 8))
            index += 4
            continue
        return None
    return _decode(bytes(decoded))


def _header_side(token: str, prefix: str) -> str | None:
    path = _unquote_c_style(token) if token.startswith('"') else token
    if path is None or not path.startswith(prefix):
        return None
    return path[len(prefix) :]


def _diff_header_path(header: str, known_paths: set[str]) -> str | None:
    """Return the path named by a ``diff --git`` header line, or None.

    With renames off, git names the same path on both sides and spells (and
    quotes) it identically, so the two tokens have equal length and the header
    splits exactly in the middle. Requiring ``a/X`` and ``b/X`` to agree means a
    name containing `` b/`` can never be read as some other changed path.
    """
    sides = header[len(DIFF_HEADER_PREFIX) :]
    if len(sides) % 2 == 0:
        return None
    middle = len(sides) // 2
    if sides[middle] != " ":
        return None
    source = _header_side(sides[:middle], "a/")
    target = _header_side(sides[middle + 1 :], "b/")
    if source is None or source != target or target not in known_paths:
        return None
    return target


def _tracked_diffs(
    repo_root: Path, base_commit: str, known_paths: set[str]
) -> dict[str, list[str]]:
    output = _checked_stdout(
        repo_root,
        f"git diff for base {base_commit!r}",
        "diff",
        *_DIFF_OPTIONS,
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--unified=0",
        "--end-of-options",
        base_commit,
        "--",
    )
    diffs: dict[str, list[str]] = {}
    current: list[str] | None = None
    # Only b"\n" ends a line: CR, form feeds and other separators are content.
    for raw_line in output.split(b"\n"):
        line = _decode(raw_line)
        if line.startswith(DIFF_HEADER_PREFIX):
            target = _diff_header_path(line, known_paths)
            if target is None:
                raise RuntimeError(f"cannot attribute git diff section: {line!r}")
            # A repeated header (a type change) adds a section; it never resets one.
            current = diffs.setdefault(target, [])
            current.append(line)
            continue
        if line.startswith("Binary files ") or line == "GIT binary patch":
            raise RuntimeError(f"git diff hid patch content despite --text: {line!r}")
        if current is not None:
            current.append(line)

    unattributed = sorted(known_paths.difference(diffs))
    if unattributed:
        raise RuntimeError(f"git diff produced no patch section for: {unattributed!r}")
    return diffs


def _untracked_diff(repo_root: Path, name: str) -> list[str]:
    path = repo_root / name
    lines = [
        f"{DIFF_HEADER_PREFIX}a/{name} b/{name}",
        "new file (untracked)",
        "@@ untracked @@",
    ]
    if path.is_file() and not path.is_symlink():
        content = _decode(path.read_bytes())
        lines.extend(f"+{line}" for line in content.split("\n"))
    return lines


def changed_file_diffs(repo_root: Path, base_commit: str) -> dict[Path, str]:
    _require_resolved_commit(base_commit)
    known_paths = set(_changed_tracked_names(repo_root, base_commit))
    diffs = _tracked_diffs(repo_root, base_commit, known_paths)
    for name in _untracked_names(repo_root):
        diffs.setdefault(name, _untracked_diff(repo_root, name))
    return {Path(name): "\n".join(lines) for name, lines in diffs.items()}
