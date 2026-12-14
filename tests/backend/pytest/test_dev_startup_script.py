from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DEV_SCRIPT = REPO_ROOT / "scripts" / "dev.sh"
MAKEFILE = REPO_ROOT / "scripts" / "Makefile"
FRONTEND_RUNTIME_SCRIPTS = (
    REPO_ROOT / "frontend" / "scripts" / "runtime" / "dev.sh",
    REPO_ROOT / "frontend" / "scripts" / "runtime" / "test.sh",
)
NODE_GUARD_SCRIPTS = (DEV_SCRIPT, *FRONTEND_RUNTIME_SCRIPTS)
STARTUP_PREFLIGHT = REPO_ROOT / "scripts" / "security" / "release_parity_audit" / "startup_preflight.py"
INSTALL_STATUS = REPO_ROOT / "scripts" / "install_lib" / "status.py"
ENGINES_FLOOR = re.compile(r"\^(\d+)\.(\d+)\.0")
# A Node major or floor written as a literal instead of read from engines.node:
# node@24, "v24*", "/v24.15.0/", required_major: int = 24, "required_major": 24, major == 24,
# NodeFloor(24, 15, 0).
HARDCODED_NODE_FLOOR = re.compile(r'node@\d|["/]v\d+[.*]|\b\w*major\w*\b[^=\n]*[=:]=?\s*\d|NodeFloor\(\s*\d')


def test_dev_script_runs_schema_preflight_before_local_backend_startup() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")

    assert "run_schema_preflight()" in text
    assert "ensure_local_schema_ready()" in text
    assert "bootstrap_local_database()" in text
    assert '"full")' in text
    assert '"backend")' in text
    assert text.count("ensure_local_schema_ready") >= 3
    assert "ensure_local_schema_ready\n" in text
    assert "start_backend_local" in text


def test_dev_script_schema_preflight_prints_actionable_migration_command() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")

    assert "Database schema preflight failed." in text
    assert "Current DB revision(s):" in text
    assert "Expected app head(s):" in text
    assert "Fix:   cd backend && ./venv/bin/alembic upgrade head" in text
    assert "Detected a brand-new local database; running first-run bootstrap." in text
    assert "Bootstrapping local database (migrations + base seed)..." in text
    assert "Backend failed during startup." in text
    assert "Backend process exited before becoming ready." in text


def test_dev_script_unexpected_port_conflict_marker_is_machine_readable() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")

    assert "DEV_PORT_CONFLICT_UNEXPECTED_PROCESS" in text
    assert "refusing to stop unexpected process on port" in text.lower()


def test_dev_script_enables_outbox_only_scheduler_for_local_e2e_parity() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")

    assert "ENABLE_SCHEDULER=true" in text
    assert "SCHEDULER_JOB_PROFILE=outbox_only" in text
    assert "outbox-only scheduler for E2E notification parity" in text


def test_makefile_e2e_gate_uses_isolated_matrix_runner() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")

    assert "venv/bin/python -m scripts.run_playwright_matrix" in text


def test_makefile_postgres_ci_uses_resolved_python_runner() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")

    assert "BACKEND_PYTHON" in text
    assert "backend/venv/bin/python" in text
    assert "command -v python3" in text
    assert "$$BACKEND_PYTHON -m pytest" in text


def test_makefile_repo_contract_gate_uses_resolved_python_runner() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")

    assert "cd backend && $(BACKEND_PYTHON) -m pytest -q ../tests/backend/pytest/test_repo_hygiene_contracts.py" in text
    assert "cd backend && ./venv/bin/pytest" not in text


def make_recipe_commands(makefile_text: str, target: str) -> list[str]:
    """The `&&`-separated commands of a Makefile target's tab-indented recipe."""
    match = re.search(rf"^{re.escape(target)}:[^\n]*\n((?:\t[^\n]*\n)+)", makefile_text, re.MULTILINE)
    assert match is not None, f"no recipe for {target}"
    return [command.strip() for line in match.group(1).splitlines() for command in line.split("&&")]


def lint_frontend_typecheck_errors(makefile_text: str) -> list[str]:
    """frontend/tsconfig.json is solution-style ("files": []), so a bare `tsc --noEmit` checks nothing."""
    commands = make_recipe_commands(makefile_text, "lint-frontend")
    errors = [f"lint-frontend runs {command!r}" for command in commands if "tsc" in command and " -b" not in command]
    if "npm run typecheck" not in commands:
        errors.append("lint-frontend does not run npm run typecheck")
    return errors


def test_makefile_lint_frontend_typechecks_the_project_references() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    assert lint_frontend_typecheck_errors(text) == []
    seeded = text.replace(" && npm run typecheck && ", " && npx tsc --noEmit && ", 1)
    assert lint_frontend_typecheck_errors(seeded) == [
        "lint-frontend runs 'npx tsc --noEmit'",
        "lint-frontend does not run npm run typecheck",
    ]


# Living contributor docs (dated evidence under docs/audits, docs/quality and
# docs/dora-ict-register keeps the commands it recorded).
TYPECHECK_DOCS = (
    "README.md",
    "frontend/README.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "docs/TESTING.md",
    "docs/development/README.md",
)


def bare_tsc_docs(files: dict[str, str]) -> list[str]:
    return [name for name, text in files.items() if "npx tsc --noEmit" in text]


def test_contributor_docs_typecheck_with_npm_run_typecheck() -> None:
    files = {name: (REPO_ROOT / name).read_text(encoding="utf-8") for name in TYPECHECK_DOCS}
    assert bare_tsc_docs(files) == []
    files["frontend/README.md"] = files["frontend/README.md"].replace("npm run typecheck", "npx tsc --noEmit", 1)
    assert bare_tsc_docs(files) == ["frontend/README.md"]


def node_floor_drift(engines_node: str, files: dict[str, str]) -> list[str]:
    """Return every Node version declaration that disagrees with engines.node."""
    floor = ENGINES_FLOOR.fullmatch(engines_node)
    if floor is None:
        return [f"frontend/package.json engines.node {engines_node!r} is not ^MAJOR.MINOR.0"]
    major, minor = floor.groups()
    errors: list[str] = []
    for name, text in files.items():
        if name.endswith(".sh"):
            for variable, expected in (
                ("NODE_MAJOR_REQUIRED", major),
                ("NODE_MINOR_MINIMUM", minor),
            ):
                found = re.findall(rf'^{variable}="(\d+)"$', text, re.MULTILINE)
                if found != [expected]:
                    errors.append(f"{name}: {variable}={found}, engines.node needs {expected}")
        elif name in (".nvmrc", ".node-version"):
            if text.strip() != major:
                errors.append(f"{name}: {text.strip()!r}, engines.node needs major {major}")
        elif name == ".tool-versions":
            if f"nodejs {major}" not in text.splitlines():
                errors.append(f"{name}: no 'nodejs {major}' line")
        elif name.endswith(".md"):
            for claim in (f"Node {major}.{minor} or a later {major}.x", f"`^{major}.{minor}.0`"):
                if claim not in text:
                    errors.append(f"{name}: missing {claim!r}")
        elif name.endswith(".py"):
            if "engines_node_floor()" not in text:
                errors.append(f"{name}: does not read the Node floor from engines.node")
            for literal in HARDCODED_NODE_FLOOR.findall(text):
                errors.append(f"{name}: hardcoded Node floor {literal!r}, read engines.node instead")
        elif name == "frontend/Dockerfile":
            if not re.search(rf"^FROM node:{major}-alpine@sha256:", text, re.MULTILINE):
                errors.append(f"{name}: builder image is not node:{major}-alpine")
    return errors


def _node_declaration_files() -> dict[str, str]:
    paths = (*NODE_GUARD_SCRIPTS, *(REPO_ROOT / name for name in (".nvmrc", ".node-version", ".tool-versions")))
    files = {path.relative_to(REPO_ROOT).as_posix(): path.read_text(encoding="utf-8") for path in paths}
    files["frontend/Dockerfile"] = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    for module in (STARTUP_PREFLIGHT, INSTALL_STATUS):
        files[module.relative_to(REPO_ROOT).as_posix()] = module.read_text(encoding="utf-8")
    for doc in (
        "docs/development/README.md",
        ".planning/codebase/STACK.md",
        "AGENTS.md",
        "scripts/security/README.md",
        "backend/README.md",
        "docs/TESTING.md",
    ):
        files[doc] = (REPO_ROOT / doc).read_text(encoding="utf-8")
    return files


def _engines_node() -> str:
    package = json.loads((REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    return package["engines"]["node"]


def test_node_version_declarations_match_frontend_engines_floor() -> None:
    assert node_floor_drift(_engines_node(), _node_declaration_files()) == []


@pytest.mark.parametrize(
    ("name", "old", "new"),
    (
        ("scripts/dev.sh", 'NODE_MINOR_MINIMUM="15"', 'NODE_MINOR_MINIMUM="14"'),
        ("frontend/scripts/runtime/test.sh", 'NODE_MINOR_MINIMUM="15"\n', ""),
        ("frontend/scripts/runtime/dev.sh", 'NODE_MAJOR_REQUIRED="24"', 'NODE_MAJOR_REQUIRED="26"'),
        (".nvmrc", "24", "22"),
        (".tool-versions", "nodejs 24", "nodejs 22"),
        ("frontend/Dockerfile", "FROM node:24-alpine", "FROM node:22-alpine"),
        ("docs/development/README.md", "Node 24.15 or a later 24.x", "Node 24 or later"),
        (".planning/codebase/STACK.md", "`^24.15.0`", "`24.x`"),
        ("AGENTS.md", "Node 24.15 or a later 24.x", "Node major `24`"),
        ("scripts/security/README.md", "`^24.15.0`", "`24`"),
        ("backend/README.md", "Node 24.15 or a later 24.x", "Node 24"),
        ("docs/TESTING.md", "(`engines.node` `^24.15.0`)", ""),
        (
            "scripts/security/release_parity_audit/startup_preflight.py",
            "node_floor = floor or engines_node_floor()",
            "node_floor = floor or NodeFloor(24, 15, 0)",
        ),
        (
            "scripts/security/release_parity_audit/startup_preflight.py",
            "floor: NodeFloor | None = None,",
            "floor: NodeFloor | None = None,\n    required_major: int = 24,",
        ),
        (
            "scripts/security/release_parity_audit/startup_preflight.py",
            'nvm_root.glob(f"v{major}.*/bin")',
            'nvm_root.glob("v24*/bin")',
        ),
        (
            "scripts/security/release_parity_audit/startup_preflight.py",
            'brew_formula = f"node@{node_floor.major}"',
            'brew_formula = "node@24"',
        ),
        (
            "scripts/install_lib/status.py",
            "floor = engines_node_floor()",
            "floor = NodeFloor(24, 15, 0)",
        ),
        (
            "scripts/install_lib/status.py",
            '"required_major": floor.major,',
            '"required_major": 24,',
        ),
        (
            "scripts/install_lib/status.py",
            '"valid": floor.accepts(version)',
            '"valid": major == 24',
        ),
    ),
)
def test_seeded_node_floor_drift_is_reported(name: str, old: str, new: str) -> None:
    files = _node_declaration_files()
    assert old in files[name]
    files[name] = files[name].replace(old, new, 1)

    errors = node_floor_drift(_engines_node(), files)

    assert [error for error in errors if error.startswith(f"{name}:")], errors


def test_seeded_engines_without_minor_floor_is_reported() -> None:
    assert node_floor_drift("24.x", _node_declaration_files()) == [
        "frontend/package.json engines.node '24.x' is not ^MAJOR.MINOR.0"
    ]


def _fake_node_bin(tmp_path: Path, version: str) -> Path:
    bin_dir = tmp_path / f"node-{version}"
    bin_dir.mkdir()
    node = bin_dir / "node"
    node.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "v' + version + '"; exit 0; fi\n'
        'case "$2" in *process.versions.node*) echo "' + version + '"; exit 0;; esac\n'
        "exit 1\n",
        encoding="utf-8",
    )
    npm = bin_dir / "npm"
    npm.write_text('#!/bin/sh\necho "fake-npm $*"\n', encoding="utf-8")
    node.chmod(0o755)
    npm.chmod(0o755)
    return bin_dir


@pytest.mark.parametrize("script", FRONTEND_RUNTIME_SCRIPTS, ids=lambda path: path.name)
@pytest.mark.parametrize(
    ("version", "accepted"),
    (
        ("24.15.0", True),
        ("24.24.1", True),
        ("24.14.9", False),
        ("24.9.0", False),
        ("22.22.2", False),
        ("26.0.0", False),
    ),
)
def test_frontend_runtime_scripts_enforce_engines_node_floor(
    tmp_path: Path, script: Path, version: str, accepted: bool
) -> None:
    bin_dir = _fake_node_bin(tmp_path, version)
    result = subprocess.run(
        ["bash", str(script)],
        env={**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    if accepted:
        assert result.returncode == 0, result.stderr
        assert "fake-npm run dev" in result.stdout
    else:
        assert result.returncode == 1
        assert f"(found v{version})" in result.stderr
        assert "fake-npm" not in result.stdout


def _engines_floor() -> tuple[int, str]:
    floor = _engines_node().removeprefix("^")
    return int(floor.split(".")[0]), floor


@pytest.mark.parametrize(
    ("version", "valid"),
    (
        ("24.15.0", True),
        ("24.24.1", True),
        ("24.14.9", False),
        ("24.9.0", False),
        ("22.22.2", False),
        ("26.0.0", False),
    ),
)
def test_install_dev_status_holds_path_node_to_engines_floor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, valid: bool
) -> None:
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    status = importlib.import_module("install_lib.status")
    monkeypatch.setenv("PATH", f"{_fake_node_bin(tmp_path, version)}:/usr/bin:/bin")
    required_major, required_floor = _engines_floor()

    assert status.resolved_dev_node_status() == {
        "present": True,
        "version": version,
        "major": int(version.split(".")[0]),
        "required_major": required_major,
        "required_floor": required_floor,
        "valid": valid,
    }


def test_install_dev_status_reports_engines_floor_without_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    status = importlib.import_module("install_lib.status")
    monkeypatch.setenv("PATH", str(tmp_path))
    required_major, required_floor = _engines_floor()

    assert status.resolved_dev_node_status() == {
        "present": False,
        "version": None,
        "major": None,
        "required_major": required_major,
        "required_floor": required_floor,
        "valid": False,
    }


def _dev_doctor_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list:
    """Run `install.sh doctor --mode dev --json` with every probe but Node reporting healthy."""
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    common = importlib.import_module("install_lib.common")
    doctor = importlib.import_module("install_lib.doctor")
    monkeypatch.setattr(doctor, "docker_container_state", lambda name: "running")
    monkeypatch.setattr(doctor, "port_listening", lambda port: True)
    monkeypatch.setattr(doctor, "curl_ok", lambda url: True)
    (tmp_path / "backend" / "venv").mkdir(parents=True)
    (tmp_path / "frontend" / "node_modules").mkdir(parents=True)
    paths = common.InstallPaths(
        repo_root=tmp_path,
        config_path=tmp_path / "riskhub.env",
        secret_dir=tmp_path / "secrets",
        runtime_dir=tmp_path / "runtime",
        linux_root=tmp_path / "opt",
        linux_current_link=tmp_path / "opt" / "current",
        compose_script=tmp_path / "compose.sh",
        dev_script=tmp_path / "dev.sh",
        deploy_script=tmp_path / "deploy.sh",
    )
    doctor.run_doctor(
        mode="dev",
        target=None,
        config_path=paths.config_path,
        secret_dir=paths.secret_dir,
        runtime_dir=paths.runtime_dir,
        json_output=True,
        repair=False,
        deep=False,
        options=common.SharedOptions(),
        paths=paths,
    )
    return json.loads(capsys.readouterr().out)["findings"]


@pytest.mark.parametrize(
    ("version", "valid"),
    (
        ("24.15.0", True),
        ("24.24.1", True),
        ("24.14.9", False),
        ("24.14.0", False),
        ("22.22.2", False),
        ("26.0.0", False),
    ),
)
def test_install_dev_doctor_holds_path_node_to_engines_floor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], version: str, valid: bool
) -> None:
    monkeypatch.setenv("PATH", f"{_fake_node_bin(tmp_path, version)}:/usr/bin:/bin")

    findings = _dev_doctor_findings(tmp_path, monkeypatch, capsys)

    assert findings == ([] if valid else ["node_major_invalid"])


def test_install_dev_doctor_reports_missing_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))

    assert _dev_doctor_findings(tmp_path, monkeypatch, capsys) == ["node_major_invalid"]


def _dev_script_function(name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", DEV_SCRIPT.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert match is not None, name
    return match.group(0)


@pytest.mark.parametrize(
    ("version", "accepted"),
    (
        ("24.15.0", True),
        ("24.24.1", True),
        ("24.14.9", False),
        ("24.9.0", False),
        ("22.22.2", False),
        ("26.0.0", False),
    ),
)
def test_dev_script_node_candidates_enforce_engines_node_floor(tmp_path: Path, version: str, accepted: bool) -> None:
    bin_dir = _fake_node_bin(tmp_path, version)
    program = "\n".join(
        (
            'NODE_MAJOR_REQUIRED="24"',
            'NODE_MINOR_MINIMUM="15"',
            _dev_script_function("node_version_from_binary"),
            _dev_script_function("node_version_meets_floor"),
            f'node_version_meets_floor "$(node_version_from_binary "{bin_dir}/node")"',
        )
    )

    result = subprocess.run(["bash", "-c", program], capture_output=True, text=True, timeout=20, check=False)

    assert (result.returncode == 0) is accepted, result.stderr


def _fake_nvm_install(home: Path, version: str) -> None:
    install = home / ".nvm" / "versions" / "node" / f"v{version}"
    install.mkdir(parents=True)
    _fake_node_bin(install, version).rename(install / "bin")


@pytest.mark.parametrize(
    ("installed", "expected"),
    (
        (("24.9.0", "24.14.9", "24.21.0"), "24.21.0"),
        (("24.15.9", "24.15.10"), "24.15.10"),
        (("24.14.9", "22.22.2"), None),
    ),
)
def test_dev_script_prefers_newest_nvm_node_at_or_above_floor(
    tmp_path: Path, installed: tuple[str, ...], expected: str | None
) -> None:
    home = tmp_path / "home"
    for version in installed:
        _fake_nvm_install(home, version)
    configure = _dev_script_function("configure_required_node_runtime")
    # Keep a host Homebrew node@24, which dev.sh tries before NVM, out of the result.
    for homebrew_bin in ("/opt/homebrew/opt/node@24/bin", "/usr/local/opt/node@24/bin"):
        assert homebrew_bin in configure
        configure = configure.replace(homebrew_bin, str(tmp_path / "no-homebrew"))
    program = "\n".join(
        (
            'NODE_MAJOR_REQUIRED="24"',
            'NODE_MINOR_MINIMUM="15"',
            *(
                _dev_script_function(name)
                for name in (
                    "node_version_from_binary",
                    "node_version_meets_floor",
                    "add_required_node_bin_dir_if_valid",
                )
            ),
            configure,
            "configure_required_node_runtime",
            'command -v node >/dev/null && node_version_from_binary "$(command -v node)"',
        )
    )

    result = subprocess.run(
        ["bash", "-c", program],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    selected = result.stdout.strip().splitlines()[-1] if expected else result.stdout.strip()
    assert selected == (expected or ""), result.stdout + result.stderr
