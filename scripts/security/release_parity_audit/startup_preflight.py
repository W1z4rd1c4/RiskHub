from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class StartupPreflightSnapshot:
    data: dict[str, Any]


def build_startup_preflight_snapshot(data: dict[str, Any]) -> StartupPreflightSnapshot:
    return StartupPreflightSnapshot(data=dict(data))


REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_PACKAGE_JSON = REPO_ROOT / "frontend" / "package.json"
_ENGINES_CARET_FLOOR = re.compile(r"\^(\d+)\.(\d+)\.(\d+)")
_NODE_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
HOMEBREW_OPT_ROOTS = (
    (Path("/opt/homebrew/opt"), "homebrew_default"),
    (Path("/usr/local/opt"), "homebrew_usr_local"),
)


@dataclass(frozen=True)
class NodeFloor:
    """The ``^MAJOR.MINOR.PATCH`` range from frontend/package.json engines.node."""

    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    def accepts(self, version: str | None) -> bool:
        parsed = parse_node_version(version)
        return parsed is not None and parsed[0] == self.major and parsed >= (self.major, self.minor, self.patch)


def engines_node_floor(package_json: Path = FRONTEND_PACKAGE_JSON) -> NodeFloor:
    """Read the Node floor that scripts/dev.sh also enforces, from engines.node."""
    engines_node = json.loads(package_json.read_text(encoding="utf-8"))["engines"]["node"]
    match = _ENGINES_CARET_FLOOR.fullmatch(str(engines_node))
    if match is None:
        raise ValueError(f"{package_json} engines.node {engines_node!r} is not ^MAJOR.MINOR.PATCH")
    return NodeFloor(*(int(part) for part in match.groups()))


def parse_node_version(version: str | None) -> tuple[int, int, int] | None:
    match = _NODE_VERSION.fullmatch((version or "").strip())
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def node_version_from_binary(binary: str) -> str | None:
    try:
        completed = subprocess.run(
            [binary, "-p", "process.versions.node"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return (completed.stdout or "").strip() or None


def node_major_from_binary(binary: str) -> int | None:
    parsed = parse_node_version(node_version_from_binary(binary))
    return parsed[0] if parsed is not None else None


def _node_version(binary: str) -> str:
    completed = subprocess.run([binary, "--version"], check=False, capture_output=True, text=True)
    return (completed.stdout or "").strip()


def _nvm_candidate_dirs(nvm_root: Path, major: int) -> list[Path]:
    """NVM installs of ``major``, newest version first, like dev.sh's ``sort -rV``."""

    def newest_first(bin_dir: Path) -> tuple[int, tuple[int, int, int]]:
        parsed = parse_node_version(bin_dir.parent.name)
        return (0, parsed) if parsed is not None else (-1, (0, 0, 0))

    return sorted(nvm_root.glob(f"v{major}.*/bin"), key=newest_first, reverse=True)


def detect_dev_sh_effective_node(
    toolchain_fingerprint: dict[str, Any],
    *,
    floor: NodeFloor | None = None,
) -> dict[str, Any]:
    """Mirror scripts/dev.sh configure_required_node_runtime: the first Node at or above the engines floor."""
    node_floor = floor or engines_node_floor()

    def selected_payload(node_binary: str, npm_binary: str, source: str) -> dict[str, Any]:
        return {
            "selected": True,
            "required_major": node_floor.major,
            "required_floor": str(node_floor),
            "source": source,
            "node_path": node_binary,
            "npm_path": npm_binary,
            "node_version": _node_version(node_binary),
            "npm_version": _node_version(npm_binary),
            "major": node_floor.major,
        }

    def candidate_payload(bin_dir: Path, source: str) -> dict[str, Any] | None:
        node_binary = bin_dir / "node"
        npm_binary = bin_dir / "npm"
        if not node_binary.is_file() or not os.access(node_binary, os.X_OK):
            return None
        if not npm_binary.is_file() or not os.access(npm_binary, os.X_OK):
            return None
        if not node_floor.accepts(node_version_from_binary(str(node_binary))):
            return None
        return selected_payload(str(node_binary), str(npm_binary), source)

    current_node = shutil.which("node")
    current_npm = shutil.which("npm")
    if current_node and current_npm and node_floor.accepts(node_version_from_binary(current_node)):
        return selected_payload(current_node, current_npm, "PATH")

    brew_formula = f"node@{node_floor.major}"
    candidate_dirs: list[tuple[Path, str]] = []
    node24_bin = os.environ.get("NODE24_BIN")
    if node24_bin:
        candidate_dirs.append((Path(node24_bin), "NODE24_BIN"))
    candidate_dirs.extend((opt_root / brew_formula / "bin", source) for opt_root, source in HOMEBREW_OPT_ROOTS)

    brew_binary = shutil.which("brew")
    if brew_binary:
        brew_prefix = subprocess.run(
            [brew_binary, "--prefix", brew_formula],
            check=False,
            capture_output=True,
            text=True,
        )
        prefix = (brew_prefix.stdout or "").strip()
        if prefix:
            candidate_dirs.append((Path(prefix) / "bin", "brew_prefix"))

    nvm_root = Path.home() / ".nvm" / "versions" / "node"
    if nvm_root.exists():
        for match in _nvm_candidate_dirs(nvm_root, node_floor.major):
            candidate_dirs.append((match, "nvm"))

    seen: set[str] = set()
    for bin_dir, source in candidate_dirs:
        key = str(bin_dir)
        if key in seen:
            continue
        seen.add(key)
        payload = candidate_payload(bin_dir, source)
        if payload is not None:
            return payload

    host_major = node_major_from_binary(current_node) if current_node else None
    return {
        "selected": False,
        "required_major": node_floor.major,
        "required_floor": str(node_floor),
        "source": None,
        "node_path": current_node,
        "npm_path": current_npm,
        "node_version": toolchain_fingerprint.get("host_node", {}).get("value"),
        "npm_version": toolchain_fingerprint.get("host_npm", {}).get("value"),
        "major": host_major,
    }


def port_listeners(port: int) -> list[dict[str, Any]]:
    try:
        completed = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return []
    if completed.returncode != 0:
        return []
    listeners: list[dict[str, Any]] = []
    for raw_line in completed.stdout.splitlines()[1:]:
        line = raw_line.strip()
        if not line:
            continue
        parts = re.split(r"\s+", line, maxsplit=8)
        if len(parts) < 9:
            continue
        listeners.append(
            {
                "command": parts[0],
                "pid": parts[1],
                "user": parts[2],
                "name": parts[8],
            }
        )
    return listeners


def docker_daemon_status() -> dict[str, Any]:
    try:
        completed = subprocess.run(
            ["docker", "info"],
            check=False,
            capture_output=True,
            text=True,
        )
        return {
            "available": completed.returncode == 0,
            "message": ((completed.stdout or "") + (completed.stderr or "")).strip()[:4000],
        }
    except OSError as exc:
        return {"available": False, "message": str(exc)[:4000]}


def capture_startup_preflight(
    *,
    root_dir: Path,
    toolchain_fingerprint: dict[str, Any],
    captured_at_utc: str,
) -> dict[str, Any]:
    return {
        "captured_at_utc": captured_at_utc,
        "docker_daemon": docker_daemon_status(),
        "ports": {
            "8000": port_listeners(8000),
            "5173": port_listeners(5173),
            "80": port_listeners(80),
        },
        "toolchain": {
            "dev_sh_effective_node": detect_dev_sh_effective_node(toolchain_fingerprint),
            "backend_venv_python_exists": (root_dir / "backend" / "venv" / "bin" / "python").exists(),
            "frontend_lockfile_exists": (root_dir / "frontend" / "package-lock.json").exists(),
        },
    }


def docker_container_state(names: list[str], *, run_command) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for name in names:
        cmd = (
            "docker inspect "
            "--format '{{json .Name}} {{json .Config.Image}} {{json .State.Status}} {{json .State.Health.Status}}' "
            f"{shlex.quote(name)}"
        )
        res = run_command(f"docker_inspect_{name}", cmd, required=False, timeout_sec=60)
        parsed: dict[str, Any] = {"exists": res.rc == 0}
        if res.rc == 0:
            text = Path(res.log_path).read_text(encoding="utf-8", errors="replace")
            lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("$ ")]
            if lines:
                parts = lines[-1].split(" ", 3)
                if len(parts) == 4:
                    parsed["name"] = json.loads(parts[0])
                    parsed["image"] = json.loads(parts[1])
                    parsed["status"] = json.loads(parts[2])
                    parsed["health"] = None if parts[3] == "null" else json.loads(parts[3])
        state[name] = parsed
    return state
