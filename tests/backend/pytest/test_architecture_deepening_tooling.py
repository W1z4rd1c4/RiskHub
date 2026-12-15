"""Tooling, core-runtime and frontend dependency rules that behaviour tests cannot express (family D).

#255: the release-parity, prod-readiness, logging, scheduler and frontend source-text
locks are replaced by behaviour tests (release-parity facade delegation and command
ownership, the prod-readiness launcher, scheduler/logging runtime tests, vitest
component and service tests) or removed with a pointer to the test that already
asserts the decision. Each retired lock and its pointer is listed in
docs/development/private-api-boundary-pilot.md ("Tooling and frontend tranche").

What remains are dependency-direction rules checked by import analysis, each with a
seeded violation in this file.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

import pytest

from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_backend_service_modules_do_not_import_endpoint_adapters() -> None:
    from tests.backend.pytest.architecture._private_api_boundary import endpoint_dependency_violations

    services_root = REPO_ROOT / "backend" / "app" / "services"
    offenders: list[str] = []
    for path in sorted(services_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(services_root).with_suffix("")
        parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
        caller = ".".join(("app", "services", *parts))
        offenders.extend(
            endpoint_dependency_violations(path.read_text(), caller, is_package=path.name == "__init__.py")
        )
    assert offenders == [], "\n".join(offenders)


# --- Release-parity facade: phases spawn processes, the facade does not --------------

_RELEASE_FACADE = "scripts/security/release_parity_audit/audit.py"
_RELEASE_FACADE_MODULE = "release_parity_audit.audit"
# The facade may use `os.path` to bootstrap its import path; process, shell and browser
# work belongs to the phase owners it delegates to. Every form that starts a process
# counts, also when it is reached through a sibling `release_parity_audit` module
# (`baseline.process.check_output`) or a re-export.
_PROCESS_MODULES = (
    "subprocess",
    "riskhub_tools.process",
    "playwright",
    "os",
    "pty",
    "multiprocessing",
    "concurrent.futures.process",
    "concurrent.futures.ProcessPoolExecutor",
    "asyncio.create_subprocess_exec",
    "asyncio.create_subprocess_shell",
    "asyncio.subprocess",
)
_PROCESS_ALLOWED = ("os.path",)


def _release_facade_process_violations(source: str) -> list[str]:
    return [
        error
        for error in forbidden_import_targets(
            source, _RELEASE_FACADE_MODULE, _PROCESS_MODULES, allowed=_PROCESS_ALLOWED
        )
        # Importing `os` itself is how the facade reaches `os.path`; any other `os` use is caught.
        if not error.endswith(" reaches os")
    ]


def test_release_parity_audit_facade_does_not_spawn_processes() -> None:
    """The facade delegates runtime work (Docker, screenshots, worktrees, cleanup) to its phases."""
    source = (REPO_ROOT / _RELEASE_FACADE).read_text(encoding="utf-8")
    assert _release_facade_process_violations(source) == []


@pytest.mark.parametrize(
    "seed",
    [
        "import subprocess as sp\nsp.Popen(['docker', 'info'])",
        "from subprocess import check_output\ncheck_output(['git', 'worktree', 'add', '--detach'])",
        "from importlib import import_module\nimport_module('subprocess').run(['screen', '-S', 'x', '-X', 'quit'])",
        "from playwright.async_api import async_playwright\nasync_playwright()",
        "os.system('docker info')",
        "from riskhub_tools import process\nprocess.run(['git'])",
        "from release_parity_audit import baseline\nbaseline.process.check_output(['git', 'status'])",
        "import release_parity_audit.baseline as baseline\nbaseline.process.run(['docker', 'info'])",
        "from release_parity_audit.baseline import process as sp\nsp.run(['docker', 'info'])",
        "import asyncio\nasyncio.create_subprocess_exec('docker', 'info')",
        "from asyncio import create_subprocess_shell\ncreate_subprocess_shell('docker info')",
        "import pty\npty.spawn(['bash'])",
        "import multiprocessing\nmultiprocessing.Process(target=print).start()",
        "from concurrent.futures import ProcessPoolExecutor\nProcessPoolExecutor()",
        "__import__('subprocess').run(['docker', 'info'])",
        "import importlib\nimportlib.import_module(name).run(['docker', 'info'])",
        "import os\nos.posix_spawn('/bin/sh', ['sh'], {})",
        "from subprocess import *\nPopen(['docker', 'info'])",
        "from release_parity_audit.baseline import *\nsubprocess.run(['docker', 'info'])",
    ],
)
def test_release_parity_facade_process_seed_is_caught(seed: str) -> None:
    source = (REPO_ROOT / _RELEASE_FACADE).read_text(encoding="utf-8")
    assert _release_facade_process_violations(source + "\n" + seed)


# --- Frontend: production code consumes the tested workflow helpers -------------------

_FRONTEND_SRC = "frontend/src"
# Workflow helper -> the module that owns it. Behaviour tests exercise each helper
# directly; this rule is what ties those tests to the production consumers.
WORKFLOW_HELPER_OWNERS = {
    "nextEntityFormStep": "components/forms/entityFormWorkflow.ts",
    "previousEntityFormStep": "components/forms/entityFormWorkflow.ts",
    "useApprovalQueued": "hooks/useApprovalQueued.ts",
    "resetLinkPaginationOnSearch": "components/linking/linkManagementState.ts",
    "resolveLinkActionOutcome": "components/linking/linkManagementState.ts",
    "buildQuestionnaireComparisonModel": "components/risks/risk-questionnaire-detail/questionnaireDetailWorkflow.ts",
    "buildOrphanResolutionLabel": "components/governance/orphanResolutionState.ts",
    "resolveOrphanStaleTarget": "components/governance/orphanResolutionState.ts",
}
# D12 / PM-2: every entity detail workflow announces approval-queued outcomes through
# the shared hook rather than a local notice.
APPROVAL_QUEUED_CONSUMERS = (
    "pages/detail/useRiskDetailState.ts",
    "pages/detail/useKriDetailState.ts",
    "pages/controls/useControlDetailWorkflow.ts",
    "pages/ProcessDetailPage.tsx",
    "pages/VendorDetailPage.tsx",
    "pages/AssetDetailPage.tsx",
)

_TS_COMMENT = re.compile(r"/\*[\s\S]*?\*/|(?<![:'\"])//[^\n]*")
_TS_IMPORT = re.compile(r"\bimport\s+(?:type\s+)?(?P<clause>[\w$\s,{}*]+?)\s+from\s+['\"](?P<spec>[^'\"]+)['\"]\s*;?")


def _production_frontend_sources() -> dict[str, str]:
    root = REPO_ROOT / _FRONTEND_SRC
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*.ts*"))
        if path.suffix in {".ts", ".tsx"} and not re.search(r"\.(test|spec)\.tsx?$", path.name)
    }


def _resolve_specifier(importer: str, spec: str, sources: Mapping[str, str]) -> str | None:
    if spec.startswith("@/"):
        base = PurePosixPath(spec[2:])
    elif spec.startswith("."):
        base = PurePosixPath(importer).parent / spec
    else:
        return None
    parts: list[str] = []
    for part in base.parts:
        if part == "..":
            if parts:
                parts.pop()
        elif part != ".":
            parts.append(part)
    stem = "/".join(parts)
    for candidate in (stem, f"{stem}.ts", f"{stem}.tsx", f"{stem}/index.ts", f"{stem}/index.tsx"):
        if candidate in sources:
            return candidate
    return None


def _named_imports(importer: str, source: str, sources: Mapping[str, str]) -> tuple[dict[str, tuple[str, str]], str]:
    """Local binding -> (resolved owner module, imported name), and the source without imports/comments."""
    code = _TS_COMMENT.sub("", source)
    bindings: dict[str, tuple[str, str]] = {}
    for match in _TS_IMPORT.finditer(code):
        owner = _resolve_specifier(importer, match["spec"], sources)
        named = re.search(r"\{([^}]*)\}", match["clause"])
        if owner is None or named is None:
            continue
        for item in named.group(1).split(","):
            item = re.sub(r"^\s*type\s+", "", item).strip()
            if not item:
                continue
            imported, _, local = item.partition(" as ")
            bindings[(local or imported).strip()] = (owner, imported.strip())
    return bindings, _TS_IMPORT.sub("", code)


def _uses_owner_helper(importer: str, sources: Mapping[str, str], helper: str, owner: str) -> bool:
    bindings, body = _named_imports(importer, sources[importer], sources)
    return any(
        target == (owner, helper) and re.search(rf"(?<![\w$.]){re.escape(local)}\b", body)
        for local, target in bindings.items()
    )


def _workflow_helper_violations(sources: Mapping[str, str]) -> list[str]:
    errors = []
    for helper, owner in WORKFLOW_HELPER_OWNERS.items():
        consumers = [path for path in sources if path != owner and _uses_owner_helper(path, sources, helper, owner)]
        if not consumers:
            errors.append(f"{helper}: no production module imports and uses it from {owner}")
    owner = WORKFLOW_HELPER_OWNERS["useApprovalQueued"]
    for consumer in APPROVAL_QUEUED_CONSUMERS:
        bindings, body = _named_imports(consumer, sources[consumer], sources)
        if not any(
            target == (owner, "useApprovalQueued") and re.search(rf"(?<![\w$.]){re.escape(local)}\s*\(", body)
            for local, target in bindings.items()
        ):
            errors.append(f"{consumer}: does not call useApprovalQueued imported from {owner}")
    return errors


def test_frontend_workflow_helpers_are_used_by_production_code() -> None:
    assert _workflow_helper_violations(_production_frontend_sources()) == []


def _workflow_sources() -> dict[str, str]:
    """Minimal passing consumers, independent of production formatting and local names."""
    sources = dict.fromkeys(WORKFLOW_HELPER_OWNERS.values(), "")
    for helper, owner in WORKFLOW_HELPER_OWNERS.items():
        consumers = APPROVAL_QUEUED_CONSUMERS if helper == "useApprovalQueued" else (f"example/{helper}.ts",)
        source = f'import {{\n {helper} as run,\n}} from "@/{owner.removesuffix(".ts")}"; run();'
        sources.update(dict.fromkeys(consumers, source))
    assert _workflow_helper_violations(sources) == []
    return sources


@pytest.mark.parametrize(
    "seeded",
    [
        # Dropping the import in favour of a local copy.
        "const useApprovalQueued = () => () => undefined; useApprovalQueued();",
        # Imported but never called: a mention in a comment is not a consumer.
        "import { useApprovalQueued } from '@/hooks/useApprovalQueued';\n"
        "const announce = () => undefined; // useApprovalQueued()",
    ],
)
def test_workflow_helper_bypass_seed_is_caught(seeded: str) -> None:
    owner = WORKFLOW_HELPER_OWNERS["useApprovalQueued"]
    sources = _workflow_sources()
    for consumer in APPROVAL_QUEUED_CONSUMERS:
        assert _workflow_helper_violations({**sources, consumer: seeded}) == [
            f"{consumer}: does not call useApprovalQueued imported from {owner}"
        ]


def test_workflow_helper_local_step_copy_is_caught() -> None:
    sources = _workflow_sources()
    helpers = ("nextEntityFormStep", "previousEntityFormStep")
    for helper in helpers:
        sources[f"example/{helper}.ts"] = f"const {helper} = () => 1; {helper}();"
    assert set(_workflow_helper_violations(sources)) == {
        f"{helper}: no production module imports and uses it from {WORKFLOW_HELPER_OWNERS[helper]}"
        for helper in helpers
    }
