"""Vendor link workflows: one declared caller surface, lazily bound to its modules."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services._vendor_links.kri_bridge import (
        apply_kri_vendor_assignment_change as apply_kri_vendor_assignment_change,
    )
    from app.services._vendor_links.kri_bridge import (
        assert_no_direct_protected_vendor_links as assert_no_direct_protected_vendor_links,
    )
    from app.services._vendor_links.kri_bridge import assign_vendors_to_kri as assign_vendors_to_kri
    from app.services._vendor_links.kri_bridge import normalize_vendor_ids as normalize_vendor_ids
    from app.services._vendor_links.kri_bridge import validate_assignable_vendors as validate_assignable_vendors
    from app.services._vendor_links.workflow import VendorLinkKind as VendorLinkKind
    from app.services._vendor_links.workflow import VendorLinkTarget as VendorLinkTarget
    from app.services._vendor_links.workflow import (
        apply_vendor_target_relationship_no_commit as apply_vendor_target_relationship_no_commit,
    )
    from app.services._vendor_links.workflow import link_vendor_target as link_vendor_target
    from app.services._vendor_links.workflow import list_vendor_linked_controls as list_vendor_linked_controls
    from app.services._vendor_links.workflow import list_vendor_linked_kris as list_vendor_linked_kris
    from app.services._vendor_links.workflow import list_vendor_linked_risks as list_vendor_linked_risks
    from app.services._vendor_links.workflow import unlink_vendor_target as unlink_vendor_target
    from app.services._vendor_links.workflow import vendor_link_target as vendor_link_target
    from app.services._vendor_links.workflow import visible_vendor_link_target_label as visible_vendor_link_target_label

# Caller-facing names are declared once; implementation modules may move.
CALLER_EXPORTS = {
    "apply_kri_vendor_assignment_change": ("service",),
    "assert_no_direct_protected_vendor_links": ("service",),
    "assign_vendors_to_kri": ("service",),
    "normalize_vendor_ids": ("service",),
    "validate_assignable_vendors": ("service",),
    "VendorLinkKind": ("service",),
    "VendorLinkTarget": ("service",),
    "apply_vendor_target_relationship_no_commit": ("service",),
    "link_vendor_target": ("service", "endpoint"),
    "list_vendor_linked_controls": ("service", "endpoint"),
    "list_vendor_linked_kris": ("service", "endpoint"),
    "list_vendor_linked_risks": ("service", "endpoint"),
    "unlink_vendor_target": ("service", "endpoint"),
    "vendor_link_target": ("service",),
    "visible_vendor_link_target_label": ("service",),
}
CALLER_ROLES = {}  # type: dict[str, str]
CALLER_FACADES = ()
__all__ = list(CALLER_EXPORTS)

_BINDINGS = {
    "apply_kri_vendor_assignment_change": lambda: import_module(
        "app.services._vendor_links.kri_bridge"
    ).apply_kri_vendor_assignment_change,
    "assert_no_direct_protected_vendor_links": lambda: import_module(
        "app.services._vendor_links.kri_bridge"
    ).assert_no_direct_protected_vendor_links,
    "assign_vendors_to_kri": lambda: import_module("app.services._vendor_links.kri_bridge").assign_vendors_to_kri,
    "normalize_vendor_ids": lambda: import_module("app.services._vendor_links.kri_bridge").normalize_vendor_ids,
    "validate_assignable_vendors": lambda: import_module(
        "app.services._vendor_links.kri_bridge"
    ).validate_assignable_vendors,
    "VendorLinkKind": lambda: import_module("app.services._vendor_links.workflow").VendorLinkKind,
    "VendorLinkTarget": lambda: import_module("app.services._vendor_links.workflow").VendorLinkTarget,
    "apply_vendor_target_relationship_no_commit": lambda: import_module(
        "app.services._vendor_links.workflow"
    ).apply_vendor_target_relationship_no_commit,
    "link_vendor_target": lambda: import_module("app.services._vendor_links.workflow").link_vendor_target,
    "list_vendor_linked_controls": lambda: import_module(
        "app.services._vendor_links.workflow"
    ).list_vendor_linked_controls,
    "list_vendor_linked_kris": lambda: import_module("app.services._vendor_links.workflow").list_vendor_linked_kris,
    "list_vendor_linked_risks": lambda: import_module("app.services._vendor_links.workflow").list_vendor_linked_risks,
    "unlink_vendor_target": lambda: import_module("app.services._vendor_links.workflow").unlink_vendor_target,
    "vendor_link_target": lambda: import_module("app.services._vendor_links.workflow").vendor_link_target,
    "visible_vendor_link_target_label": lambda: import_module(
        "app.services._vendor_links.workflow"
    ).visible_vendor_link_target_label,
}


def __getattr__(name: str) -> Any:
    if name not in _BINDINGS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _BINDINGS[name]()
