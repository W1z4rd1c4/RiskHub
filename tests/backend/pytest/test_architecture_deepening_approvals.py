"""Architecture deepening locks for family A: approvals and governed mutations.

Only dependency rules remain here, each with a seeded violation. The family A
name-location and source-text locks were retired under #254/#255. The declared
caller surfaces of `_approval_queue`, `_approval_execution`,
`_entity_mutation_lifecycle`, `_kri_history` and `_governed_mutations` now own
the name-location decisions. Behaviour tests assert the source-text decisions.
docs/development/private-api-boundary-pilot.md ("Family A tranche") maps each
retired lock to its replacement or pointer.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.backend.pytest.architecture._private_api_boundary import forbidden_import_targets, import_targets

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]

_CAN_RESOLVE_ALLOWED = frozenset(
    {
        "backend/app/services/approval_scenario_policy.py",
        "backend/app/core/_permissions/evaluation.py",
        "backend/app/core/permissions.py",
    }
)
# The permission and where it is defined; the shared resolver maps one to the other.
_CAN_RESOLVE = ("app.core.permissions.can_resolve_approvals", "app.core._permissions.evaluation.can_resolve_approvals")
_PRIVILEGE_TIER = "app.services.approval_scenario_policy.approval_privilege_tier"


def _can_resolve_approvals_reach(source: str, module: str) -> list[int]:
    """Lines where `module` reaches can_resolve_approvals: by any import, alias, attribute,
    getattr, dynamic import or re-export the shared resolver follows (so also as a value
    passed to `functools.partial` or `map`), or by naming it at all."""
    reached = [line for line, target in import_targets(source, module) if target in _CAN_RESOLVE]
    named = [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if (isinstance(node, ast.Name) and node.id == "can_resolve_approvals")
        or (isinstance(node, ast.Attribute) and node.attr == "can_resolve_approvals")
        or (isinstance(node, ast.Constant) and node.value == "can_resolve_approvals")
    ]
    return sorted(set(reached + named))


def _can_resolve_approvals_call_sites(root: Path) -> list[str]:
    """Every use of can_resolve_approvals outside the canonical tier helper and core permissions."""
    offenders: list[str] = []
    for py in sorted((root / "backend" / "app").rglob("*.py")):
        rel = py.relative_to(root).as_posix()
        if rel in _CAN_RESOLVE_ALLOWED or "__pycache__" in py.parts:
            continue
        parts = py.relative_to(root / "backend").with_suffix("").parts
        module = ".".join(parts[:-1] if py.name == "__init__.py" else parts)
        offenders.extend(
            f"{rel}:{line}" for line in _can_resolve_approvals_reach(py.read_text(encoding="utf-8"), module)
        )
    return offenders


def test_can_resolve_approvals_only_in_policy_or_permissions() -> None:
    """S6.6: can_resolve_approvals calls stay behind the canonical tier helper."""
    offenders = _can_resolve_approvals_call_sites(REPO_ROOT)
    assert not offenders, (
        "S6.6: can_resolve_approvals() must only be called from approval_scenario_policy "
        "or core.permissions. Offenders:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize(
    ("relative", "source", "offending"),
    [
        ("backend/app/services/seeded.py", "def f(user):\n    return can_resolve_approvals(user)\n", True),
        ("backend/app/services/seeded.py", "def f(p, user):\n    return p.can_resolve_approvals(user)\n", True),
        (
            "backend/app/services/seeded.py",
            "from app.core.permissions import can_resolve_approvals as cra\ndef f(u):\n    return cra(u)\n",
            True,
        ),
        (
            "backend/app/services/seeded.py",
            "import app.core.permissions as p\ndef f(u):\n    return getattr(p, 'can_resolve_' + 'approvals')(u)\n"
            "def g(u):\n    return getattr(p, 'can_resolve_approvals')(u)\n",
            True,
        ),
        (
            "backend/app/services/seeded.py",
            "import functools\nfrom app.core import permissions as p\nF = functools.partial(p.can_resolve_approvals)\n",
            True,
        ),
        (
            "backend/app/services/seeded.py",
            "from app.core._permissions import evaluation as e\n"
            "def f(us):\n    return list(map(e.can_resolve_approvals, us))\n",
            True,
        ),
        (
            "backend/app/services/seeded.py",
            "import importlib\nP = importlib.import_module('app.core.permissions')\n"
            "vars(P)['can_resolve_' 'approvals']\n",
            True,
        ),
        ("backend/app/services/seeded.py", "from app.core.permissions import can_manage_users\n", False),
        ("backend/app/core/permissions.py", "def f(user):\n    return can_resolve_approvals(user)\n", False),
    ],
    ids=["call", "attribute-call", "alias", "getattr", "partial", "map", "dynamic", "other-permission", "allowed"],
)
def test_can_resolve_approvals_call_site_rule_rejects_seeded_calls(
    tmp_path: Path, relative: str, source: str, offending: bool
) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text(source)
    assert bool(_can_resolve_approvals_call_sites(tmp_path)) is offending


def _vendor_policy_authority_violations(source: str, module: str) -> list[str]:
    """The fixed Vendor policy decides authority by calling the canonical privilege tier,
    and reaches no second permission seam."""
    found = [f"second direct permission seam at line {line}" for line in _can_resolve_approvals_reach(source, module)]
    if _PRIVILEGE_TIER not in {target for _, target in import_targets(source, module, calls_only=True)}:
        found.append("canonical approval_privilege_tier is not called")
    return found


def _fixed_vendor_policy() -> tuple[str, str]:
    """The module behind the declared fixed-Vendor resolver, wherever the package keeps it."""

    from app.services import _governed_mutations

    module = _governed_mutations.is_live_eligible_vendor_resolver.__module__
    return inspect.getsource(inspect.getmodule(_governed_mutations.is_live_eligible_vendor_resolver)), module


def test_fixed_vendor_policy_uses_canonical_approval_authority() -> None:
    """Vendor governance must not create a second direct permission seam."""
    assert _vendor_policy_authority_violations(*_fixed_vendor_policy()) == []


@pytest.mark.parametrize(
    "seeded",
    [
        "def resolve(user):\n    return approval_privilege_tier(user) and can_resolve_approvals(user)\n",
        "def resolve(user):\n    return user.is_active\n",
        # The tier is imported (mentioned) but the decision uses an aliased permission.
        "from app.core.permissions import approval_privilege_tier, can_resolve_approvals as c\n"
        "def resolve(u):\n    return c(u)\n",
        # Mention only: the name exists, nothing calls the canonical tier.
        "approval_privilege_tier = None\ndef resolve(u):\n    return u.role == 'admin'\n",
    ],
    ids=["direct-permission-seam", "no-canonical-tier", "aliased-permission", "mention-only"],
)
def test_fixed_vendor_policy_authority_rule_rejects_seeded_sources(seeded: str) -> None:
    _, module = _fixed_vendor_policy()
    assert _vendor_policy_authority_violations(seeded, module)


def _reroute_calls(source: str, target: str, replacement: str) -> str:
    """Leave the canonical import in place but route calls to a local implementation."""
    tree = ast.parse(source)
    name = target.rpartition(".")[2]
    bindings = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name == name
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (
            (isinstance(node.func, ast.Name) and node.func.id in bindings)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == name)
        ):
            node.func = ast.Name(id=replacement, ctx=ast.Load())
    return ast.unparse(tree)


def test_fixed_vendor_policy_rule_rejects_a_mention_only_bypass_of_the_real_module() -> None:
    source, module = _fixed_vendor_policy()
    seeded = _reroute_calls(source, _PRIVILEGE_TIER, "_local_tier")
    assert _vendor_policy_authority_violations(seeded, module) == ["canonical approval_privilege_tier is not called"]


_APPROVAL_PLANS = "app.services._entity_mutation_lifecycle.approval_plans"
_LIFECYCLE = "app.services._entity_mutation_lifecycle.lifecycle"


def _approval_plans_lifecycle_violations(source: str) -> list[str]:
    return forbidden_import_targets(source, _APPROVAL_PLANS, (_LIFECYCLE,))


def test_entity_mutation_approval_plans_do_not_import_the_lifecycle_module() -> None:
    """approval_plans sits below lifecycle; importing it back would close an intra-package cycle."""
    source = (REPO_ROOT / "backend/app/services/_entity_mutation_lifecycle/approval_plans.py").read_text()
    assert _approval_plans_lifecycle_violations(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from .lifecycle import update_risk_detail\n",
        "from . import lifecycle\nlifecycle.update_risk_detail\n",
        "from app.services._entity_mutation_lifecycle.lifecycle import update_risk_detail\n",
        "import app.services._entity_mutation_lifecycle.lifecycle as back\nback.update_risk_detail\n",
        "def later():\n    from .lifecycle import update_risk_detail\n",
        # The package root binds lifecycle names lazily (`_BINDINGS`), so these reach it too.
        "from app.services._entity_mutation_lifecycle import update_risk_detail\n",
        "from . import update_risk_detail\n",
        "import app.services._entity_mutation_lifecycle as root\nroot.update_risk_detail\n",
        "import sys\nsys.modules['app.services._entity_mutation_lifecycle.lifecycle'].update_risk_detail\n",
        "import importlib\nimportlib.import_module('.lifecycle', 'app.services._entity_mutation_lifecycle')\n",
        "from .lifecycle import *\n",
        "from app.services._entity_mutation_lifecycle import *\n",
    ],
)
def test_approval_plans_lifecycle_import_rule_rejects_seeded_imports(source: str) -> None:
    assert _approval_plans_lifecycle_violations(source)
    assert _approval_plans_lifecycle_violations("from .policy import assert_no_pending_delete\n") == []


_KRI_GENERIC_EDIT = "app.services._approval_execution.kri_generic_edit"
_VENDOR_LINK_BRIDGE = "app.services._vendor_links.kri_bridge.apply_kri_vendor_assignment_change"
# Vendor-link primitives the bridge owns; the approval module must not reach them itself.
_VENDOR_LINK_PRIMITIVES = frozenset({"ensure_vendors_exist", "assign_vendors_to_kri"})


def _vendor_link_bridge_violations(source: str, approval_module: object) -> list[str]:
    """Approved KRI vendor edits go through the vendor-link KRI bridge: bound, called, not re-implemented."""
    from app.services._vendor_links import kri_bridge

    errors = []
    bound = getattr(approval_module, "apply_kri_vendor_assignment_change", None)
    if bound is not kri_bridge.apply_kri_vendor_assignment_change:
        errors.append("apply_kri_vendor_assignment_change is not the vendor-link bridge")
    if _VENDOR_LINK_BRIDGE not in {target for _, target in import_targets(source, _KRI_GENERIC_EDIT, calls_only=True)}:
        errors.append("the vendor-link bridge is never called")
    reached = {target.rpartition(".")[2] for _, target in import_targets(source, _KRI_GENERIC_EDIT)}
    named = {
        node.id if isinstance(node, ast.Name) else node.attr
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Name, ast.Attribute))
    }
    errors.extend(
        f"reaches vendor-link primitive {name}" for name in sorted((reached | named) & _VENDOR_LINK_PRIMITIVES)
    )
    return errors


def _kri_generic_edit() -> tuple[str, object]:
    from app.services._approval_execution import kri_generic_edit

    return inspect.getsource(kri_generic_edit), kri_generic_edit


def test_approval_kri_vendor_assignment_delegates_to_vendor_link_module() -> None:
    """Approved KRI edits change vendor links through the vendor-link KRI bridge itself.

    Identity of the bound object is asserted, so importing it from the `_vendor_links`
    root or a leaf both pass; a second implementation, an unused import beside a local
    re-implementation, or a direct call of the bridge's primitives do not.
    """
    assert _vendor_link_bridge_violations(*_kri_generic_edit()) == []


def test_vendor_link_bridge_rule_rejects_a_seeded_second_implementation() -> None:
    async def apply_kri_vendor_assignment_change(*args: object, **kwargs: object) -> None:
        return None

    source, _ = _kri_generic_edit()
    seeded = SimpleNamespace(apply_kri_vendor_assignment_change=apply_kri_vendor_assignment_change)
    assert _vendor_link_bridge_violations(source, seeded)


@pytest.mark.parametrize(
    ("reroute", "appended"),
    [
        # Keep the import, route the call to a local function over the primitives.
        (
            True,
            "\nasync def _local_vendor_change(db, **kwargs):\n"
            "    from app.services._vendor_links import assign_vendors_to_kri, ensure_vendors_exist\n"
            "    await ensure_vendors_exist(db, kwargs)\n    return await assign_vendors_to_kri(db, kwargs)\n",
        ),
        # Keep the import, route the call to a local function with no recognisable primitive.
        (True, "\nasync def _local_vendor_change(db, **kwargs):\n    return [], {}\n"),
        # A local definition shadows the imported bridge under the same name.
        (False, "\nasync def apply_kri_vendor_assignment_change(db, **kwargs):\n    return [], {}\n"),
        # The primitive reached through the vendor-link root by attribute.
        (False, "\nimport app.services._vendor_links as links\nlinks.ensure_vendors_exist\n"),
    ],
    ids=["local-function-over-primitives", "local-function", "shadowing-definition", "root-attribute"],
)
def test_vendor_link_bridge_rule_rejects_seeded_rerouting(reroute: bool, appended: str) -> None:
    source, module = _kri_generic_edit()
    if reroute:
        source = _reroute_calls(source, _VENDOR_LINK_BRIDGE, "_local_vendor_change")
    errors = _vendor_link_bridge_violations(source + appended, module)
    assert errors
    if reroute:
        assert "the vendor-link bridge is never called" in errors
