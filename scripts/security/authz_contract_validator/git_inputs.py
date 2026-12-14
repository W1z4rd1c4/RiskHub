"""Git input collection for authorization contract validation.

Paths must come back exactly as tracked. Git C-quotes paths with non-ASCII,
quote, backslash or control characters in line-oriented output, so a quoted
path would never match a sensitive prefix and would skip the doc-touch gate.
File lists are therefore read NUL-terminated (``-z``), and patch headers are
decoded and matched against those exact names; an unattributable patch
section fails closed.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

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


def run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _nul_separated(output: str) -> list[str]:
    return [entry for entry in output.split("\0") if entry]


def _changed_tracked_names(repo_root: Path, base_ref: str) -> list[str]:
    result = run_git(
        repo_root, "diff", "--no-color", "--name-only", "-z", base_ref, "--"
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff failed for base {base_ref!r}:\n{result.stderr.strip()}"
        )
    return _nul_separated(result.stdout)


def changed_files(repo_root: Path, base_ref: str) -> list[Path]:
    files = [Path(name) for name in _changed_tracked_names(repo_root, base_ref)]

    untracked = run_git(repo_root, "ls-files", "-z", "--others", "--exclude-standard")
    if untracked.returncode != 0:
        raise RuntimeError(f"git ls-files failed:\n{untracked.stderr.strip()}")
    files.extend(Path(name) for name in _nul_separated(untracked.stdout))
    return sorted(set(files))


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
            decoded.extend(char.encode("utf-8"))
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
    return decoded.decode("utf-8", errors="replace")


def _header_side(token: str, prefix: str) -> str | None:
    if token.startswith('"'):
        path = _unquote_c_style(token)
    else:
        path = token
    if path is None or not path.startswith(prefix):
        return None
    return path[len(prefix) :]


def _diff_header_path(header: str, known_paths: set[str]) -> str | None:
    """Return the post-image path named by a ``diff --git`` header line.

    Unquoted names may contain spaces, so every ``a/... b/...`` split is tried
    and only one whose post-image name git also reported is accepted.
    """
    sides = header[len(DIFF_HEADER_PREFIX) :]
    for index, char in enumerate(sides):
        if char != " ":
            continue
        source = _header_side(sides[:index], "a/")
        target = _header_side(sides[index + 1 :], "b/")
        if source is not None and target is not None and target in known_paths:
            return target
    return None


def changed_file_diffs(repo_root: Path, base_ref: str) -> dict[Path, str]:
    known_paths = set(_changed_tracked_names(repo_root, base_ref))
    # Explicit prefixes and no colour/external driver: user config such as
    # diff.noprefix, diff.mnemonicPrefix or color.ui must not change the format.
    result = run_git(
        repo_root,
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--unified=0",
        base_ref,
        "--",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff failed for base {base_ref!r}:\n{result.stderr.strip()}"
        )

    diffs: dict[Path, list[str]] = {}
    current_path: Path | None = None
    # Split on "\n" only: str.splitlines() would also break on form feeds and
    # other separators inside file content and could forge a header line.
    for line in result.stdout.split("\n"):
        if line.startswith(DIFF_HEADER_PREFIX):
            target = _diff_header_path(line, known_paths)
            if target is None:
                raise RuntimeError(f"cannot attribute git diff section: {line!r}")
            current_path = Path(target)
            diffs[current_path] = [line]
            continue
        if current_path is not None:
            diffs[current_path].append(line)

    return {path: "\n".join(lines) for path, lines in diffs.items()}
