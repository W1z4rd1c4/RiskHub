from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = REPO_ROOT / "scripts" / "security" / "validate_public_repo_hygiene.py"
SPEC = importlib.util.spec_from_file_location("validate_public_repo_hygiene", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_content_findings_detect_absolute_posix_path() -> None:
    findings = MODULE.content_findings(
        Path("docs/example.md"),
        "See /Users/alice/work/repo/docs/guide.md for the original.",
    )

    assert len(findings) == 1
    assert findings[0].reason == "absolute POSIX user path"
    assert findings[0].match == "/Users/alice/work/repo/docs/guide.md"


@pytest.mark.parametrize(
    ("sample", "reason"),
    [
        ("/Users/alice/project", "absolute POSIX user path"),
        ("/home/alice/project", "absolute POSIX user path"),
        ("file:///Users/alice/project", "absolute local file URI"),
        (r"C:\Users\alice\project", "absolute Windows user path"),
    ],
)
def test_content_findings_detect_root_only_user_paths(sample: str, reason: str) -> None:
    findings = MODULE.content_findings(Path("docs/example.md"), sample)

    assert len(findings) == 1
    assert findings[0].reason == reason
    assert findings[0].match == sample


@pytest.mark.parametrize(
    "sample",
    [
        "/home/riskhub/.local/bin/python",
        "/home/zap/zap_out.json",
        "/home/youruser/.config/tool/config.json",
        "file:///home/riskhub/.local/bin/python",
        "file:///home/zap/zap_out.json",
        "file:///home/youruser/.config/tool/config.json",
    ],
)
def test_content_findings_ignore_safe_home_prefixes(sample: str) -> None:
    findings = MODULE.content_findings(Path("docs/example.md"), sample)

    assert findings == []


def test_content_findings_allowlisted_validator_files_can_contain_patterns() -> None:
    findings = MODULE.content_findings(
        Path("scripts/security/run_public_repo_leak_audit.sh"),
        "rg 'file:///Users/|/Users/alice/repo/docs/guide.md'",
    )

    assert findings == []


def test_path_findings_detect_tracked_generated_outputs() -> None:
    findings = MODULE.path_findings(Path("tests/results/security/report.json"))

    assert len(findings) == 1
    assert findings[0].reason == "tracked generated/local-only artifact directory"


def test_scan_paths_limits_tracked_scan_to_requested_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    clean_file = docs_dir / "clean.md"
    clean_file.write_text("clean\n", encoding="utf-8")
    leaky_file = docs_dir / "leaky.md"
    leaky_file.write_text("/Users/alice/project\n", encoding="utf-8")

    monkeypatch.setattr(MODULE, "REPO_ROOT", tmp_path)

    findings = MODULE.scan_paths(["docs/clean.md"])

    assert findings == []


def test_scan_paths_skips_deleted_or_missing_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MODULE, "REPO_ROOT", tmp_path)

    findings = MODULE.scan_paths(["docs/missing.md"])

    assert findings == []


def test_scan_history_patch_output_detects_sensitive_paths() -> None:
    output = "\n".join(
        [
            f"{MODULE.PATCH_COMMIT_PREFIX}deadbeef",
            "diff --git a/docs/example.md b/docs/example.md",
            "@@ -1 +1 @@",
            "+See /Users/alice/project for the original.",
        ]
    )

    findings = MODULE.scan_history_patch_output(output)

    assert len(findings) == 1
    assert findings[0].commit == "deadbeef"
    assert findings[0].path == "docs/example.md"
    assert findings[0].match == "/Users/alice/project"


def test_scan_history_patch_output_ignores_safe_prefixes_and_binary_noise() -> None:
    output = "\n".join(
        [
            f"{MODULE.PATCH_COMMIT_PREFIX}feedface",
            "diff --git a/docs/example.md b/docs/example.md",
            "@@ -1 +1 @@",
            "+ANTIGRAVITY_CONFIG_DIR=/home/youruser/.config npx get-shit-done-cc --global",
            'binary file matches (found "\\0" byte around offset 4980448)',
        ]
    )

    findings = MODULE.scan_history_patch_output(output)

    assert findings == []


def test_scan_history_message_output_detects_sensitive_paths() -> None:
    output = "\n".join(
        [
            f"{MODULE.MESSAGE_COMMIT_PREFIX}cafebabe",
            "docs: fix /Users/alice/project reference",
            MODULE.MESSAGE_END_MARKER,
        ]
    )

    findings = MODULE.scan_history_message_output(output)

    assert len(findings) == 1
    assert findings[0].commit == "cafebabe"
    assert findings[0].path == "<commit-message>"
    assert findings[0].match == "/Users/alice/project"


def test_history_privacy_baseline_binds_each_patch_and_all_its_matches(tmp_path: Path) -> None:
    commit = "a" * 40
    absent_commit = "b" * 40
    first = MODULE.HygieneFinding(
        "content", "absolute POSIX user path", "docs/a.md", 3, "/Users/alice/repo", commit
    )
    second = replace(first, path="docs/b.md", line=5)
    digest = MODULE.privacy_digest([first, second])
    config = tmp_path / "history.toml"
    config.write_text(
        f'[privacy_paths.commits]\n"{commit}" = "{digest}"\n"{absent_commit}" = "{digest}"\n',
        encoding="utf-8",
    )
    pins = MODULE.load_privacy_baseline(config)
    # Other refs can be absent and offsets can vary with git log ordering.
    apply = MODULE.apply_privacy_baseline
    assert apply([second, replace(first, line=300)], pins) == ([], 2)
    for changes in (
        [first],
        [first, second, second],
        [first, replace(second, path="docs/c.md")],
        [first, replace(second, match="/Users/alice/other")],
        [first, replace(second, match="/Users/bob/repo")],
        [replace(first, commit=None), replace(second, commit=None)],
    ):
        assert apply(changes, pins) == (changes, 0)
    new = [replace(hit, commit="c" * 40) for hit in (first, second)]
    assert apply([first, second, *new], pins) == (new, 2)


def test_privacy_baseline_itself_is_checked_for_personal_paths() -> None:
    rel_path = Path("scripts/security/_public_repo_history_baseline.toml")
    assert f":(exclude){rel_path.as_posix()}" not in MODULE.DEFAULT_HISTORY_PATCH_EXCLUDES
    assert MODULE.content_findings(rel_path, "See /Users/alice/work/repo")


@pytest.mark.parametrize(
    ("key", "value"), [("", ""), ("abc", "b" * 64), ("a" * 40, 1), ("a" * 40, "short")]
)
def test_history_privacy_baseline_rejects_invalid_pins(tmp_path: Path, key: str, value: str | int) -> None:
    config = tmp_path / "history.toml"
    data = f'[privacy_paths.commits]\n"{key}" = {json.dumps(value)}' if key else ""
    config.write_text(data, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid history privacy"):
        MODULE.load_privacy_baseline(config)


def test_unreviewed_patch_fails_and_reports_the_full_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hit = MODULE.HygieneFinding(
        "content", "absolute POSIX user path", "docs/a.md", 3, "/Users/alice/repo", "c" * 40
    )
    monkeypatch.setattr(MODULE, "scan_history_patches", lambda _: [hit])
    monkeypatch.setattr(MODULE, "load_privacy_baseline", lambda: {"a" * 40: MODULE.privacy_digest([hit])})
    monkeypatch.setattr(
        sys, "argv", ["hygiene", "--mode", "history-patches", "--apply-baseline", "--format", "json"]
    )
    assert MODULE.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["finding_count"] == report["baseline"]["residual_count"] == 1
    assert report["baseline"]["accepted_count"] == 0


@pytest.mark.parametrize(
    "filename",
    [
        "docs/private/ict-register-accountability-map.synthetic.json",
        "PRIVATE-REGISTER.xlsx",
        "inputs/ICT_Register_v6.xlsx",
        "input/builder/source_data.json",
        "builder/build_expected.json",
        "origin/builder/seed.py",
    ],
)
def test_private_import_paths_rejected_even_when_force_added(filename: str) -> None:
    assert MODULE.path_findings(Path(filename))
    output = f"{MODULE.PATCH_COMMIT_PREFIX}{'a' * 40}\ndiff --git a/{filename} b/{filename}\n"
    assert MODULE.scan_history_patch_output(output)[0].commit == "a" * 40


@pytest.mark.parametrize(
    "body",
    [
        {"assets": [{"source_owner": "demo", "key": "item-1", "display": "Example"}]},
        [{"source_owner": "demo", "l0": "Area", "l1": "Action", "l2": None}],
        {"assets": [], "processes": [], "providers": [], "vpa": [], "vpd_direct": []},
    ],
)
def test_renamed_private_content_is_rejected_without_echoing_rows(body: object) -> None:
    for indent in (None, 4):
        findings = MODULE.content_findings(Path("arbitrary.data"), json.dumps(body, indent=indent))
        assert [f.reason for f in findings] == ["private ICT register data"]
        assert findings[0].match is None
        assert "demo" not in MODULE.render_text(findings)


def test_import_check_blocks_renamed_binary_and_allows_ordinary_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    monkeypatch.setattr(MODULE, "REPO_ROOT", tmp_path)
    payload = b"demo\x00workbook"
    monkeypatch.setattr(MODULE, "PRIVATE_ICT_DIGESTS", {hashlib.sha256(payload).hexdigest()})
    (tmp_path / "copy.bin").write_bytes(payload)
    (tmp_path / "normal.json").write_text('{"source_owner": "demo", "metadata": {}}', encoding="utf-8")
    findings = MODULE.scan_paths(["copy.bin", "normal.json"])
    assert [f.reason for f in findings] == ["private ICT import input"]
    assert findings[0].path == "copy.bin"


def test_source_archive_checks_the_complete_committed_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(MODULE, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["hygiene", "--mode", "archive"])

    def git(*args: str) -> None:
        MODULE.process.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=tmp_path, check=True, capture_output=True,
        )

    git("init", "--quiet")
    file = tmp_path / "example.json"
    file.write_text("{}", encoding="utf-8")
    git("add", "example.json")
    git("commit", "-m", "Safe example")
    assert MODULE.main() == 0
    (tmp_path / "untracked.log").write_text("CI output", encoding="utf-8")
    assert MODULE.main() == 0

    row = {"source_owner": "example-owner", "key": "item-1", "display": "Fictional"}
    file.write_text(json.dumps(row), encoding="utf-8")
    git("add", "example.json")
    git("commit", "-m", "Generated private input")
    assert MODULE.main() == 1
    assert "example-owner" not in capsys.readouterr().out
    file.write_text("{}", encoding="utf-8")
    assert MODULE.main() == 2  # A local edit cannot hide the version in HEAD.
    git("add", "example.json")
    assert MODULE.main() == 2
    git("commit", "-m", "Restore safe example")
    git("update-index", "--skip-worktree", "example.json")
    file.unlink()
    assert MODULE.main() == 2
    monkeypatch.setattr(sys, "argv", ["hygiene", "--mode", "archive", "example.json"])
    assert MODULE.main() == 2
    assert "without path filters" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("workflow", "job"),
    [("identity-foundations", "source-evidence"), ("identity-local", "native-regression")],
)
def test_source_evidence_checks_privacy_before_packaging(workflow: str, job: str) -> None:
    path = REPO_ROOT / ".github" / "workflows" / f"{workflow}.yml"
    steps = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"][job]["steps"]
    capture, = (step["run"] for step in steps if "git archive " in step.get("run", ""))
    lines = capture.splitlines()
    guard = "python3 scripts/security/validate_public_repo_hygiene.py --mode archive"
    assert lines.index("set -euo pipefail") < lines.index(guard)
    assert lines.index(guard) < next(i for i, line in enumerate(lines) if line.startswith("git archive "))
