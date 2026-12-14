"""Architecture deepening locks for family B: identity, access and auth sessions.

Name-location pins moved to the package declarations (#254): each family B package
declares its caller names in `CALLER_EXPORTS`, and the table-driven checker in
`architecture/test_private_api_boundaries.py` rejects every other import. Source-text
pins were replaced by behaviour tests or removed with a pointer to the behaviour test
that asserts the same decision (#255); the table in
`docs/development/private-api-boundary-pilot.md` ("Family B tranche") records each one.
The dependency-direction rules below remain, expressed as import rules.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets, import_targets

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]

AUTH_SESSION = "app.services._auth_session"
# The route-facing outcome module re-exports these split modules, so they must not
# import it back (that would be a cycle and a facade back-wrapper).
SPLIT_MODULES_BELOW_OUTCOMES = ("refresh", "sso_challenges", "jit")
# Session services return transport-neutral failures; the routes build the HTTP
# response. Only the cookie applier touches the route-owned response object.
HTTP_RESPONSE_MODULES = ("fastapi.responses", "starlette.responses")
COOKIE_APPLIER = "cookies"


def _back_import_violations(source: str, module: str) -> list[str]:
    return forbidden_import_targets(source, module, (f"{AUTH_SESSION}.outcomes",))


def _http_response_violations(source: str, module: str) -> list[str]:
    errors = forbidden_import_targets(source, module, HTTP_RESPONSE_MODULES)
    return errors + [
        f"{module}:{line} reaches {target}"
        for line, target in import_targets(source, module)
        if target.endswith(".JSONResponse")
    ]


def _auth_session_modules() -> dict[str, str]:
    package = REPO_ROOT / "backend/app/services/_auth_session"
    return {
        f"{AUTH_SESSION}.{path.stem}": path.read_text(encoding="utf-8")
        for path in sorted(package.glob("*.py"))
        if path.stem != "__init__"
    }


def test_auth_session_split_modules_do_not_import_the_outcome_module() -> None:
    modules = _auth_session_modules()
    errors = [
        error
        for name in SPLIT_MODULES_BELOW_OUTCOMES
        for error in _back_import_violations(modules[f"{AUTH_SESSION}.{name}"], f"{AUTH_SESSION}.{name}")
    ]
    assert errors == []


@pytest.mark.parametrize(
    "seeded",
    [
        "from . import outcomes\n",
        "from .outcomes import resolve_refresh_session\n",
        "from app.services._auth_session.outcomes import record_session_audit_plan as audit\n",
        "import app.services._auth_session.outcomes\n",
        # Dynamic, relative-package, attribute and re-export forms of the same import.
        "import importlib\nimportlib.import_module('app.services._auth_session.outcomes')\n",
        "__import__('app.services._auth_session.outcomes')\n",
        "from importlib import import_module\nimport_module('.outcomes', 'app.services._auth_session')\n",
        "import sys\nsys.modules['app.services._auth_session.outcomes'].resolve_refresh_session\n",
        "from .. import _auth_session\n_auth_session.outcomes.resolve_refresh_session\n",
        "import app.services as services\nservices._auth_session.outcomes\n",
        # The package root binds the outcome module's names, so importing one runs it.
        "from app.services._auth_session import resolve_sso_exchange\n",
        "from . import resolve_refresh_session\n",
        "import app.services._auth_session as session\nsession.resolve_sso_exchange\n",
        "def later():\n    from . import outcomes\n",
        "import importlib\nimportlib.import_module(computed_name)\n",
        # Star imports reach the module, and through the root its bound names.
        "from .outcomes import *\n",
        "from app.services._auth_session import *\n",
    ],
)
def test_seeded_outcome_back_import_is_rejected(seeded: str) -> None:
    module = f"{AUTH_SESSION}.refresh"
    source = _auth_session_modules()[module]
    assert _back_import_violations(source + seeded, module)


def test_split_module_may_import_sibling_contracts() -> None:
    # The rule targets the outcome module only; moving shared types between
    # split modules (for example into contracts) stays allowed.
    module = f"{AUTH_SESSION}.jit"
    seeded = "from .contracts import SsoFailure\nfrom .audit import record_session_audit_plan\n"
    assert _back_import_violations(_auth_session_modules()[module] + seeded, module) == []


def test_auth_session_services_do_not_build_http_responses() -> None:
    errors = [
        error
        for module, source in _auth_session_modules().items()
        if module != f"{AUTH_SESSION}.{COOKIE_APPLIER}"
        for error in _http_response_violations(source, module)
    ]
    assert errors == []


@pytest.mark.parametrize(
    "seeded",
    [
        "from fastapi.responses import JSONResponse\n",
        "from fastapi import JSONResponse as Reply\n",
        "import starlette.responses\n",
        "from starlette.responses import Response\n",
        "import fastapi\nfastapi.responses.JSONResponse\n",
        "import starlette\nstarlette.responses.Response\n",
        "from fastapi import Response\n",
        "from fastapi import responses as web\nweb.JSONResponse\n",
        "import importlib\nimportlib.import_module('fastapi.responses')\n",
        "__import__('starlette.responses')\n",
        "from fastapi.responses import *\nJSONResponse({})\n",
    ],
)
def test_seeded_http_response_dependency_is_rejected(seeded: str) -> None:
    module = f"{AUTH_SESSION}.contracts"
    assert _http_response_violations(_auth_session_modules()[module] + seeded, module)


def test_session_services_may_read_the_request_and_schemas() -> None:
    module = f"{AUTH_SESSION}.sso_challenges"
    seeded = "from starlette.requests import Request\nfrom app.schemas.auth import SsoStartResponse\n"
    assert _http_response_violations(_auth_session_modules()[module] + seeded, module) == []
