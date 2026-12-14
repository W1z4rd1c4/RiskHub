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
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.backend.pytest._architecture_deepening_support import REPO_ROOT
from tests.backend.pytest.architecture._private_api_boundary import Surface, violations

pytestmark = pytest.mark.contract

_CAN_RESOLVE_ALLOWED = frozenset(
    {
        "backend/app/services/approval_scenario_policy.py",
        "backend/app/core/_permissions/evaluation.py",
        "backend/app/core/permissions.py",
    }
)


def _can_resolve_approvals_call_sites(root: Path) -> list[str]:
    """Every call of can_resolve_approvals outside the canonical tier helper and core permissions."""
    offenders: list[str] = []
    for py in sorted((root / "backend" / "app").rglob("*.py")):
        rel = py.relative_to(root).as_posix()
        if rel in _CAN_RESOLVE_ALLOWED:
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name == "can_resolve_approvals":
                offenders.append(f"{rel}:{node.lineno}")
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
        ("backend/app/core/permissions.py", "def f(user):\n    return can_resolve_approvals(user)\n", False),
    ],
)
def test_can_resolve_approvals_call_site_rule_rejects_seeded_calls(
    tmp_path: Path, relative: str, source: str, offending: bool
) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text(source)
    assert bool(_can_resolve_approvals_call_sites(tmp_path)) is offending


def _vendor_policy_authority_violations(source: str) -> list[str]:
    referenced = {node.id for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Name)}
    found = []
    if "can_resolve_approvals" in referenced:
        found.append("second direct permission seam: can_resolve_approvals")
    if "approval_privilege_tier" not in referenced:
        found.append("canonical approval_privilege_tier not used")
    return found


def test_fixed_vendor_policy_uses_canonical_approval_authority() -> None:
    """Vendor governance must not create a second direct permission seam."""
    path = REPO_ROOT / "backend/app/services/_governed_mutations/fixed_vendor_policy.py"
    assert _vendor_policy_authority_violations(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "source",
    [
        "def resolve(user):\n    return approval_privilege_tier(user) and can_resolve_approvals(user)\n",
        "def resolve(user):\n    return user.is_active\n",
    ],
    ids=["direct-permission-seam", "no-canonical-tier"],
)
def test_fixed_vendor_policy_authority_rule_rejects_seeded_sources(source: str) -> None:
    assert _vendor_policy_authority_violations(source)


_APPROVAL_PLANS = "app.services._entity_mutation_lifecycle.approval_plans"
_LIFECYCLE = Surface("app.services._entity_mutation_lifecycle.lifecycle", {}, {}, ())


def test_entity_mutation_approval_plans_do_not_import_the_lifecycle_module() -> None:
    """approval_plans sits below lifecycle; importing it back would close an intra-package cycle."""
    source = (REPO_ROOT / "backend/app/services/_entity_mutation_lifecycle/approval_plans.py").read_text()
    assert violations(source, _APPROVAL_PLANS, (_LIFECYCLE,)) == []


@pytest.mark.parametrize(
    "source",
    [
        "from .lifecycle import update_risk_detail\n",
        "from . import lifecycle\nlifecycle.update_risk_detail\n",
        "from app.services._entity_mutation_lifecycle.lifecycle import update_risk_detail\n",
        "import app.services._entity_mutation_lifecycle.lifecycle as back\nback.update_risk_detail\n",
        "def later():\n    from .lifecycle import update_risk_detail\n",
    ],
)
def test_approval_plans_lifecycle_import_rule_rejects_seeded_imports(source: str) -> None:
    assert violations(source, _APPROVAL_PLANS, (_LIFECYCLE,))
    assert violations("from .policy import assert_no_pending_delete\n", _APPROVAL_PLANS, (_LIFECYCLE,)) == []


def _binds_vendor_link_bridge(approval_module: object) -> bool:
    from app.services._vendor_links import kri_bridge

    bound = getattr(approval_module, "apply_kri_vendor_assignment_change", None)
    return bound is kri_bridge.apply_kri_vendor_assignment_change


def test_approval_kri_vendor_assignment_delegates_to_vendor_link_module() -> None:
    """Approved KRI edits change vendor links through the vendor-link KRI bridge itself.

    Identity of the bound object is asserted, so importing it from the `_vendor_links`
    root or a leaf both pass; a second implementation does not.
    """
    from app.services._approval_execution import kri_generic_edit

    assert _binds_vendor_link_bridge(kri_generic_edit)


def test_vendor_link_bridge_rule_rejects_a_seeded_second_implementation() -> None:
    async def apply_kri_vendor_assignment_change(*args: object, **kwargs: object) -> None:
        return None

    seeded = SimpleNamespace(apply_kri_vendor_assignment_change=apply_kri_vendor_assignment_change)
    assert not _binds_vendor_link_bridge(seeded)
