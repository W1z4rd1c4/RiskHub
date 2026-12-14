from __future__ import annotations

import json
from pathlib import Path

from tests.backend.pytest._authz_cli_test_support import run_cli

REPO_ROOT = Path(__file__).resolve().parents[3]
CAPABILITY_CATALOG_PATH = REPO_ROOT / "docs/security/capability-catalog.json"


def test_capability_catalog_registers_shell_capabilities() -> None:
    catalog = json.loads(CAPABILITY_CATALOG_PATH.read_text(encoding="utf-8"))
    surface_ids = {surface["id"] for surface in catalog["surfaces"]}

    assert "capabilities" in surface_ids
    assert "me_capabilities" in surface_ids
    # The public CLI validates the real catalog (and the rest of the contract
    # structure); any capability_catalog_* finding fails it.
    result = run_cli(REPO_ROOT, "--skip-doc-touch")
    assert result.returncode == 0, result.stdout + result.stderr
