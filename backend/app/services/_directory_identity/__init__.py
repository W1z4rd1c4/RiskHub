"""Declared caller surface; implementation modules remain package-private."""

from .lifecycle import DirectoryIdentityConflictError as DirectoryIdentityConflictError
from .lifecycle import DirectoryProfileUpdateOutcome as DirectoryProfileUpdateOutcome
from .lifecycle import DirectoryReenableOutcome as DirectoryReenableOutcome
from .lifecycle import apply_directory_profile as apply_directory_profile
from .lifecycle import has_auto_deprovision_reason as has_auto_deprovision_reason
from .lifecycle import normalize_business_role as normalize_business_role
from .lifecycle import normalize_directory_user_read as normalize_directory_user_read
from .lifecycle import normalize_directory_user_record as normalize_directory_user_record
from .lifecycle import requires_break_glass_for_reenable as requires_break_glass_for_reenable
from .lifecycle import resolve_directory_email as resolve_directory_email
from .lifecycle import resolve_or_create_department as resolve_or_create_department
from .lifecycle import resolve_safe_default_role as resolve_safe_default_role

# Caller-facing names are declared once; internal implementation files may move.
# Every pre-existing root export stays available to service callers (compatibility
# decision). The shared local/demo login adapter is the only HTTP caller; it may
# resolve the safe default role and nothing else.
CALLER_EXPORTS = {
    "DirectoryIdentityConflictError": ("service",),
    "DirectoryProfileUpdateOutcome": ("service",),
    "DirectoryReenableOutcome": ("service",),
    "apply_directory_profile": ("service",),
    "has_auto_deprovision_reason": ("service",),
    "normalize_business_role": ("service",),
    "normalize_directory_user_read": ("service",),
    "normalize_directory_user_record": ("service",),
    "requires_break_glass_for_reenable": ("service",),
    "resolve_directory_email": ("service",),
    "resolve_or_create_department": ("service",),
    "resolve_safe_default_role": ("service", "default_role_adapter"),
}

CALLER_ROLES = {
    "app.api.v1.endpoints.auth._shared": "default_role_adapter",
}

CALLER_FACADES = ()

__all__ = list(CALLER_EXPORTS)
