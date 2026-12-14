"""Internal implementation for orphaned item management.

Public callable surface is exposed via this package's module-level imports.
"""

from .flagging import flag_orphaned_items, flag_orphaned_threats, scan_uncategorised_items
from .governance import GOVERNED_ACCOUNTABILITY_ITEM_TYPES
from .reads import (
    get_orphan_detail,
    get_pending_orphans,
    get_pending_orphans_with_details,
)
from .resolution import (
    resolve_orphan,
    submit_orphan_reassignment,
)
from .resolution_plan import OrphanResolutionRequest, build_resolution_plan
from .stats import get_orphan_stats
from .workflow import OrphanResolutionConflict

__all__ = [
    "GOVERNED_ACCOUNTABILITY_ITEM_TYPES",
    "OrphanResolutionConflict",
    "OrphanResolutionRequest",
    "build_resolution_plan",
    "flag_orphaned_items",
    "flag_orphaned_threats",
    "get_orphan_detail",
    "get_orphan_stats",
    "get_pending_orphans",
    "get_pending_orphans_with_details",
    "resolve_orphan",
    "submit_orphan_reassignment",
    "scan_uncategorised_items",
]
