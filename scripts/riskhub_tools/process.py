"""Run trusted tooling with explicit arguments and a pinned executable path.

The caller chooses the program, its arguments and its environment. This is not a
sandbox. Only the two audit runners should pass reviewed shell programs to Bash.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
from collections.abc import Mapping, Sequence
from typing import IO, Any

CalledProcessError = subprocess.CalledProcessError
CompletedProcess = subprocess.CompletedProcess
SubprocessError = subprocess.SubprocessError
TimeoutExpired = subprocess.TimeoutExpired
DEVNULL = subprocess.DEVNULL
PIPE = subprocess.PIPE
STDOUT = subprocess.STDOUT

Argv = Sequence[str | os.PathLike[str]]
Directory = str | os.PathLike[str] | None
Environment = Mapping[str, str] | None


def _command(argv: Argv, *, cwd: Directory, env: Environment) -> list[str]:
    """Never use a shell, a relative PATH entry, or a program in the child's cwd by accident."""
    if isinstance(argv, (str, bytes)) or not isinstance(argv, Sequence) or not argv:
        raise TypeError("Expected a non-empty argument list")
    args = [os.fspath(arg) for arg in argv]
    if any(not isinstance(arg, str) or "\0" in arg for arg in args):
        raise ValueError("Expected text arguments without NUL bytes")
    program = args[0]
    if not program.strip() or program.startswith("-"):
        raise ValueError("Missing or invalid executable name")
    if os.path.dirname(program):
        # Keep the symlink path of virtualenv interpreters, not its system target.
        path = os.path.abspath(os.path.join(cwd or os.curdir, program))
    else:
        directories = [folder for folder in os.get_exec_path(env) if os.path.isabs(folder)]
        path = shutil.which(program, path=os.pathsep.join(directories)) if directories else None
    if not path or not os.path.isabs(path) or not os.path.isfile(path):
        raise FileNotFoundError(f"Executable not found: {program}")
    if not os.access(path, os.X_OK):
        raise PermissionError(f"Program is not executable: {program}")
    return [path, *args[1:]]


def run(
    argv: Argv,
    *,
    cwd: Directory = None,
    env: Environment = None,
    timeout: float | None = None,
    check: bool = False,
    capture_output: bool = False,
    input: str | bytes | None = None,
    stdout: int | None = None,
    stderr: int | None = None,
    text: bool = False,
    encoding: str | None = None,
    errors: str | None = None,
) -> CompletedProcess[Any]:
    """Expose only the switches that our tools need, with no executable or shell overrides."""
    command = _command(argv, cwd=cwd, env=env)
    # B603 flags even validated argument vectors. No caller-supplied Popen options.
    return subprocess.run(  # nosec B603
        command,
        cwd=cwd,
        env=env,
        shell=False,
        timeout=timeout,
        check=check,
        capture_output=capture_output,
        input=input,
        stdout=stdout,
        stderr=stderr,
        text=text,
        encoding=encoding,
        errors=errors,
    )


def check_output(
    argv: Argv,
    *,
    cwd: Directory = None,
    text: bool = False,
    stderr: int | None = None,
) -> str | bytes:
    return run(argv, cwd=cwd, check=True, stdout=PIPE, text=text, stderr=stderr).stdout


def spawn_audit_component(command: str, *, cwd: Directory, log: IO[str]) -> subprocess.Popen[str]:
    """Start one reviewed audit step in a separate session for process-group cleanup."""
    argv = _command(["bash", "-c", command], cwd=cwd, env=None)
    # B603 as above. The existing audit plan deliberately uses Bash as its interpreter.
    return subprocess.Popen(  # nosec B603
        argv,
        cwd=cwd,
        stdout=log,
        stderr=subprocess.STDOUT,
        text=True,
        shell=False,
        start_new_session=True,
    )
