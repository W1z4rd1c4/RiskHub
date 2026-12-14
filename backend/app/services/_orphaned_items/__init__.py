"""Declared caller surface for orphaned item management.

Implementation modules remain package-private.
"""

from .flagging import flag_orphaned_items as flag_orphaned_items
from .flagging import flag_orphaned_threats as flag_orphaned_threats
from .flagging import scan_uncategorised_items as scan_uncategorised_items
from .governance import GOVERNED_ACCOUNTABILITY_ITEM_TYPES as GOVERNED_ACCOUNTABILITY_ITEM_TYPES
from .reads import get_orphan_detail as get_orphan_detail
from .reads import get_pending_orphans as get_pending_orphans
from .reads import get_pending_orphans_with_details as get_pending_orphans_with_details
from .resolution import resolve_orphan as resolve_orphan
from .resolution import submit_orphan_reassignment as submit_orphan_reassignment
from .resolution_plan import OrphanResolutionRequest as OrphanResolutionRequest
from .resolution_plan import build_resolution_plan as build_resolution_plan
from .stats import get_orphan_stats as get_orphan_stats
from .workflow import OrphanResolutionConflict as OrphanResolutionConflict

# Caller-facing names are declared once; internal implementation files may move.
# HTTP adapters default to the scan, read and governed reassignment operations.
# Direct (ungoverned) resolution and its plan are reserved for the platform-admin
# repair adapter, which also refuses accountability-bearing item types.
CALLER_EXPORTS = {
    "GOVERNED_ACCOUNTABILITY_ITEM_TYPES": ("service", "repair_adapter"),
    "OrphanResolutionConflict": ("service", "endpoint", "repair_adapter"),
    "OrphanResolutionRequest": ("service", "repair_adapter"),
    "build_resolution_plan": ("service", "repair_adapter"),
    "flag_orphaned_items": ("service",),
    "flag_orphaned_threats": ("service",),
    "get_orphan_detail": ("service", "endpoint"),
    "get_orphan_stats": ("service", "endpoint"),
    "get_pending_orphans": ("service",),
    "get_pending_orphans_with_details": ("service", "endpoint"),
    "resolve_orphan": ("service", "repair_adapter"),
    "scan_uncategorised_items": ("service", "endpoint"),
    "submit_orphan_reassignment": ("service", "endpoint"),
}

CALLER_ROLES = {
    "app.api.v1.endpoints.admin.orphans": "repair_adapter",
}

CALLER_FACADES = ()

__all__ = list(CALLER_EXPORTS)
