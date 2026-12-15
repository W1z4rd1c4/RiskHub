"""Remove unused SQLite from the PostgreSQL-only production image lanes."""

from __future__ import annotations

import re
import shutil
import sys
import sysconfig
from pathlib import Path


def retained_dependencies(output: str) -> list[str]:
    """Keep the upstream image's shared libraries except SQLite."""
    header, *requirements = output.splitlines()
    if not header.startswith(".python-rundeps-") or not header.endswith(" depends on:"):
        raise RuntimeError("Unexpected Python package dependency header")
    dependencies = [line.strip() for line in requirements if line.strip()]
    if any(not re.fullmatch(r"so:[A-Za-z0-9._+-]+", item) for item in dependencies):
        raise RuntimeError("Unexpected Python shared library requirement")
    sqlite = [item for item in dependencies if item.startswith("so:libsqlite3.so.")]
    if len(sqlite) != 1 or len(dependencies) < 2:
        raise RuntimeError("Review the official Python runtime dependencies before stripping SQLite")
    return [item for item in dependencies if item not in sqlite]


def main() -> None:
    retained = retained_dependencies(sys.stdin.read())
    stdlib = Path(sysconfig.get_path("stdlib"))
    module = stdlib / "sqlite3"
    extensions = list((stdlib / "lib-dynload").glob("_sqlite3.*.so"))
    if not module.is_dir() or len(extensions) != 1:
        raise RuntimeError("Review the Python SQLite module layout before removal")
    shutil.rmtree(module)
    extensions[0].unlink()
    print(*retained, sep="\n")


if __name__ == "__main__":
    main()
