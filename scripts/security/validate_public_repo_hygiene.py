#!/usr/bin/env python3
"""Validate tracked files and git history for public-repo privacy leaks."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riskhub_tools import process

REPO_ROOT = Path(__file__).resolve().parents[2]
HISTORY_BASELINE_PATH = (
    Path(__file__).resolve().parent / "_public_repo_history_baseline.toml"
)
PATCH_COMMIT_PREFIX = "__RISKHUB_HYGIENE_PATCH_COMMIT__ "
MESSAGE_COMMIT_PREFIX = "__RISKHUB_HYGIENE_MESSAGE_COMMIT__ "
MESSAGE_END_MARKER = "__RISKHUB_HYGIENE_MESSAGE_END__"
DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")

ALLOWED_CONTENT_PATHS = {
    Path("scripts/security/run_public_repo_leak_audit.sh"),
    Path("scripts/security/validate_public_repo_hygiene.py"),
    Path("scripts/tools/docs_tree_audit.py"),
    Path("tests/backend/pytest/test_docs_tree_audit.py"),
    Path("tests/backend/pytest/test_public_repo_hygiene_validator.py"),
}

DEFAULT_HISTORY_PATCH_EXCLUDES = (
    ":(exclude)scripts/security/run_public_repo_leak_audit.sh",
    ":(exclude)scripts/security/validate_public_repo_hygiene.py",
    ":(exclude)scripts/tools/docs_tree_audit.py",
    ":(exclude)tests/backend/pytest/test_docs_tree_audit.py",
    ":(exclude)tests/backend/pytest/test_public_repo_hygiene_validator.py",
)

POSIX_PATH_COMPONENT = r"[^/\s)\]>\"']+"
WINDOWS_PATH_COMPONENT = r"[^\\\s)\]>\"']+"

FORBIDDEN_TRACKED_PATH_PREFIXES = (
    "backend/logs/",
    "frontend/.playwright-browsers/",
    "frontend/playwright-report/",
    "frontend/test-results/",
    "scripts/runtime-artifacts/",
    "tests/results/",
)

FORBIDDEN_TRACKED_PATHS = (
    ".dev-backend.pid",
    ".dev-frontend.pid",
    "backend/bandit-report.json",
    "backend/pip-audit-report.json",
    "dev.sh.pid",
    "presentation.html",
)

# Block known private inputs even if renamed or added with git add --force.
# These cover the v6 workbook, three builder files and the assignment map.
PRIVATE_ICT_DIGESTS = frozenset({
    "29a364885cc7d1c1abbc389a988cc85487f5b081d63f75051478e27a78d4bf04",
    "9b635405b06668a45253a9bd5e977158a81ea23e6b391b94c048af89fd086110",
    "0508dcd986d4780965ca3ea0f2f2b6fe97e58412c439ced8bbccffdd9f2c0d91",
    "58d66b14227ee5dbb39e036c9ebce0a5a675826ca717bb394c993453284ab242",
    "56eadf535139ce38815f1448c87b03b17faa46c44bb0057f385b5f2373e50a5a",
})
PRIVATE_ICT_NAMES = (
    "ict-register-accountability-map*.json",
    "*registr*aktiv*.xlsx",
    "*ict*register*.xlsx",
    "private-register.xlsx",
)
PRIVATE_ICT_BUILDER_FILES = {"seed.py", "source_data.json", "build_expected.json"}


def _private_ict_path(path: Path) -> bool:
    name = path.name.casefold()
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in PRIVATE_ICT_NAMES) or (
        path.parent.name.casefold() == "builder" and name in PRIVATE_ICT_BUILDER_FILES
    )


def _private_ict_document(text: str) -> bool:
    """Recognize reformatted exports and individual rows without printing them."""
    if "source_owner" not in text and "vpd_direct" not in text and "\\u" not in text:
        return False
    try:
        document = json.loads(text.lstrip("\ufeff"))
    except (ValueError, RecursionError):
        return False
    pending = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            if {"assets", "processes", "providers", "vpa", "vpd_direct"} <= value.keys():
                return True
            if "source_owner" in value and (
                {"l0", "l1", "l2"} <= value.keys() or {"key", "display"} <= value.keys()
            ):
                return True
            pending.extend(value.values())
    return False


FORBIDDEN_CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "absolute local file URI",
        re.compile(
            rf"file:///(?:(?:Users|home)/{POSIX_PATH_COMPONENT}(?:/{POSIX_PATH_COMPONENT})+|[A-Za-z]:/Users/{POSIX_PATH_COMPONENT}(?:/{POSIX_PATH_COMPONENT})+)"
        ),
    ),
    (
        "absolute POSIX user path",
        re.compile(
            rf"(?<![A-Za-z0-9_])/(?:Users|home)/{POSIX_PATH_COMPONENT}(?:/{POSIX_PATH_COMPONENT})+"
        ),
    ),
    (
        "absolute Windows user path",
        re.compile(
            rf"(?<![A-Za-z0-9_])[A-Za-z]:\\Users\\{WINDOWS_PATH_COMPONENT}(?:\\{WINDOWS_PATH_COMPONENT})+"
        ),
    ),
)

TRAILING_PUNCTUATION = ".,);]}`"
SAFE_CONTENT_PREFIXES = (
    "/home/riskhub/",
    "/home/zap/",
    "/home/youruser/",
    "file:///home/riskhub/",
    "file:///home/zap/",
    "file:///home/youruser/",
)


@dataclass(frozen=True)
class HygieneFinding:
    kind: str
    reason: str
    path: str
    line: int | None = None
    match: str | None = None
    commit: str | None = None


def _run_git(*args: str) -> process.CompletedProcess[str]:
    return process.run(
        ["git", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def tracked_files() -> list[Path]:
    result = _run_git("ls-files", "-z")
    if result.returncode != 0:
        raise RuntimeError(
            f"git ls-files failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return [Path(line) for line in result.stdout.split("\0") if line]


def _normalize_rel_path(raw_path: str) -> Path | None:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(REPO_ROOT)
        except ValueError:
            return None

    try:
        return (REPO_ROOT / candidate).resolve().relative_to(REPO_ROOT)
    except ValueError:
        return None


def _file_findings(rel_path: Path) -> list[HygieneFinding]:
    findings = path_findings(rel_path)
    path = REPO_ROOT / rel_path
    if path.is_symlink() or not path.is_file():
        return findings
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() in PRIVATE_ICT_DIGESTS:
        findings.append(HygieneFinding("content", "private ICT import input", rel_path.as_posix()))
    elif b"\0" not in raw[:8192]:
        findings.extend(content_findings(rel_path, raw.decode("utf-8", errors="replace")))
    return findings


def _trim_match(value: str) -> str:
    return value.rstrip(TRAILING_PUNCTUATION)


def _line_findings(
    rel_path: Path | None,
    *,
    finding_path: str,
    line: str,
    line_no: int | None,
    commit: str | None,
) -> list[HygieneFinding]:
    if rel_path is not None and rel_path in ALLOWED_CONTENT_PATHS:
        return []

    findings: list[HygieneFinding] = []
    occupied: list[tuple[int, int]] = []
    for reason, pattern in FORBIDDEN_CONTENT_PATTERNS:
        for match in pattern.finditer(line):
            span = match.span()
            if any(start <= span[0] and span[1] <= end for start, end in occupied):
                continue

            trimmed_match = _trim_match(match.group(0))
            if any(
                trimmed_match.startswith(prefix) for prefix in SAFE_CONTENT_PREFIXES
            ):
                continue

            occupied.append(span)
            findings.append(
                HygieneFinding(
                    kind="content",
                    reason=reason,
                    path=finding_path,
                    line=line_no,
                    match=trimmed_match,
                    commit=commit,
                )
            )
    return findings


def path_findings(rel_path: Path) -> list[HygieneFinding]:
    path_posix = rel_path.as_posix()
    findings: list[HygieneFinding] = []
    if _private_ict_path(rel_path):
        findings.append(HygieneFinding("tracked_path", "private ICT import path", path_posix))
    if path_posix in FORBIDDEN_TRACKED_PATHS:
        findings.append(
            HygieneFinding(
                kind="tracked_path",
                reason="tracked generated/local-only artifact",
                path=path_posix,
            )
        )
    for prefix in FORBIDDEN_TRACKED_PATH_PREFIXES:
        if path_posix.startswith(prefix):
            findings.append(
                HygieneFinding(
                    kind="tracked_path",
                    reason="tracked generated/local-only artifact directory",
                    path=path_posix,
                )
            )
            break
    return findings


def content_findings(rel_path: Path, text: str) -> list[HygieneFinding]:
    findings: list[HygieneFinding] = []
    if _private_ict_document(text):
        return [HygieneFinding("content", "private ICT register data", rel_path.as_posix())]
    for line_no, line in enumerate(text.splitlines(), start=1):
        findings.extend(
            _line_findings(
                rel_path,
                finding_path=rel_path.as_posix(),
                line=line,
                line_no=line_no,
                commit=None,
            )
        )
    return findings


def scan_repo(*, for_archive: bool = False) -> list[HygieneFinding]:
    # git archive reads HEAD. A clean working tree alone can hide a staged change.
    if for_archive:
        for options in (("--cached",), ()):
            if _run_git("diff", "--quiet", *options, "HEAD", "--").returncode:
                raise RuntimeError("Source archives require a clean checkout of HEAD.")
    findings: list[HygieneFinding] = []
    for rel_path in tracked_files():
        path = REPO_ROOT / rel_path
        if for_archive and not (path.is_symlink() or path.is_file()):
            raise RuntimeError("Source archives require a complete checkout of HEAD.")
        findings.extend(_file_findings(rel_path))
    return findings


def scan_paths(raw_paths: list[str]) -> list[HygieneFinding]:
    findings: list[HygieneFinding] = []
    seen: set[Path] = set()
    for raw_path in raw_paths:
        rel_path = _normalize_rel_path(raw_path)
        if rel_path is None or rel_path in seen:
            continue
        seen.add(rel_path)

        abs_path = REPO_ROOT / rel_path
        if not abs_path.exists() or abs_path.is_dir():
            continue

        findings.extend(_file_findings(rel_path))
    return findings


def scan_history_patch_output(output: str) -> list[HygieneFinding]:
    findings: list[HygieneFinding] = []
    current_commit: str | None = None
    current_path: Path | None = None

    for line_no, line in enumerate(output.splitlines(), start=1):
        if line.startswith(PATCH_COMMIT_PREFIX):
            current_commit = line.removeprefix(PATCH_COMMIT_PREFIX).strip()
            current_path = None
            continue

        match = DIFF_HEADER_RE.match(line)
        if match:
            current_path = Path(match.group(2))
            if current_commit and _private_ict_path(current_path):
                findings.append(HygieneFinding(
                    "tracked_path", "private ICT import path", current_path.as_posix(), commit=current_commit
                ))
            continue

        if current_commit is None:
            continue

        findings.extend(
            _line_findings(
                current_path,
                finding_path=(
                    current_path.as_posix()
                    if current_path is not None
                    else "<history-patch>"
                ),
                line=line,
                line_no=line_no,
                commit=current_commit,
            )
        )
    return findings


def scan_history_message_output(output: str) -> list[HygieneFinding]:
    findings: list[HygieneFinding] = []
    current_commit: str | None = None
    message_line_no = 0

    for line in output.splitlines():
        if line.startswith(MESSAGE_COMMIT_PREFIX):
            current_commit = line.removeprefix(MESSAGE_COMMIT_PREFIX).strip()
            message_line_no = 0
            continue
        if line == MESSAGE_END_MARKER:
            current_commit = None
            message_line_no = 0
            continue
        if current_commit is None:
            continue

        message_line_no += 1
        findings.extend(
            _line_findings(
                None,
                finding_path="<commit-message>",
                line=line,
                line_no=message_line_no,
                commit=current_commit,
            )
        )
    return findings


def scan_history_patches(path_excludes: tuple[str, ...]) -> list[HygieneFinding]:
    result = _run_git(
        "log",
        "--all",
        "-p",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--unified=3",
        "--diff-algorithm=myers",
        "--find-renames",
        "--text",
        f"--format={PATCH_COMMIT_PREFIX}%H",
        "--",
        ".",
        *path_excludes,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git log patch scan failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return scan_history_patch_output(result.stdout)


def scan_history_messages() -> list[HygieneFinding]:
    result = _run_git(
        "log",
        "--all",
        f"--format={MESSAGE_COMMIT_PREFIX}%H%n%s%n%b%n{MESSAGE_END_MARKER}",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git log message scan failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return scan_history_message_output(result.stdout)


def load_privacy_baseline(
    baseline_path: Path = HISTORY_BASELINE_PATH,
) -> dict[str, str]:
    """Read exact commit-to-digest pairs for reviewed history patches only."""
    with baseline_path.open("rb") as handle:
        data = tomllib.load(handle)
    privacy = data.get("privacy_paths")
    commits = privacy.get("commits") if isinstance(privacy, dict) else None
    if not isinstance(commits, dict) or any(
        not re.fullmatch(r"[0-9a-f]{40}", commit)
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        for commit, digest in commits.items()
    ):
        raise ValueError("Invalid history privacy commit fingerprints")
    return commits


def privacy_digest(findings: list[HygieneFinding]) -> str:
    """Bind all matches and their multiplicity, independent of git log offsets."""
    rows = sorted((f.path, f.kind, f.reason, f.match or "") for f in findings)
    encoded = json.dumps(rows, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def apply_privacy_baseline(
    findings: list[HygieneFinding], baseline: dict[str, str]
) -> tuple[list[HygieneFinding], int]:
    """Report every hit in each unreviewed or changed commit, even on one branch."""
    groups: dict[str, list[HygieneFinding]] = {}
    for finding in findings:
        groups.setdefault(finding.commit or "", []).append(finding)
    residual = []
    for commit, group in groups.items():
        if not commit or baseline.get(commit) != privacy_digest(group):
            residual.extend(group)
    return residual, len(findings) - len(residual)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate public-repo hygiene and privacy leaks."
    )
    parser.add_argument(
        "--mode",
        choices=("tracked", "archive", "history-patches", "history-messages"),
        default="tracked",
        help="Scan tracked files, a full clean source checkout, history patches, or commit messages.",
    )
    parser.add_argument(
        "--path-exclude",
        action="append",
        default=[],
        help="Additional git pathspec exclusion for history-patches mode.",
    )
    parser.add_argument(
        "--apply-baseline",
        action="store_true",
        help=(
            "In history-patches mode, subtract the accepted maintainer-local-path "
            "baseline (_public_repo_history_baseline.toml) so only NEW privacy hits "
            "are reported. Ignored in other modes."
        ),
    )
    parser.add_argument(
        "--format", choices=("text", "json"), default="text", help="Output format."
    )
    parser.add_argument(
        "--output", default="", help="Optional output path for the report."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Optional tracked paths to scan in tracked mode. Defaults to the full tracked tree.",
    )
    return parser.parse_args()


def render_text(findings: list[HygieneFinding]) -> str:
    lines = [f"public_repo_hygiene_findings={len(findings)}"]
    if not findings:
        lines.append("Public repo hygiene validation passed.")
        return "\n".join(lines) + "\n"

    lines.append("Public repo hygiene validation failed:")
    for finding in findings:
        line_part = f":{finding.line}" if finding.line is not None else ""
        commit_part = f" [{finding.commit[:12]}]" if finding.commit else ""
        match_part = f" -> {finding.match}" if finding.match else ""
        lines.append(
            f"- {finding.reason}: {finding.path}{line_part}{commit_part}{match_part}"
        )
    return "\n".join(lines) + "\n"


def render_json(
    findings: list[HygieneFinding],
    *,
    mode: str,
    baseline: dict[str, object] | None = None,
) -> str:
    payload: dict[str, object] = {
        "repo_root": str(REPO_ROOT),
        "mode": mode,
        "finding_count": len(findings),
        "findings": [asdict(finding) for finding in findings],
    }
    if baseline is not None:
        payload["baseline"] = baseline
    return json.dumps(payload, indent=2, ensure_ascii=True) + "\n"


def main() -> int:
    args = parse_args()
    baseline_meta: dict[str, object] | None = None
    try:
        if args.mode == "tracked":
            findings = scan_paths(args.paths) if args.paths else scan_repo()
        elif args.mode == "archive":
            if args.paths:
                raise ValueError("Source archives require a full scan without path filters.")
            findings = scan_repo(for_archive=True)
        elif args.mode == "history-patches":
            path_excludes = DEFAULT_HISTORY_PATCH_EXCLUDES + tuple(args.path_exclude)
            findings = scan_history_patches(path_excludes)
            if args.apply_baseline:
                baseline = load_privacy_baseline()
                findings, accepted = apply_privacy_baseline(findings, baseline)
                baseline_meta = {
                    "applied": True,
                    "accepted_count": accepted,
                    "reviewed_commits": len(baseline),
                    "residual_count": len(findings),
                }
        else:
            findings = scan_history_messages()
    except (RuntimeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    rendered = (
        render_json(findings, mode=args.mode, baseline=baseline_meta)
        if args.format == "json"
        else render_text(findings)
    )

    gate_failed = bool(findings)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")
    else:
        try:
            print(rendered, end="")
        except BrokenPipeError:
            return 1 if gate_failed else 0

    return 1 if gate_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
