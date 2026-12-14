"""Declared caller surface; implementation modules remain package-private."""

from .lifecycle import AccessProfileUpdateOutcome as AccessProfileUpdateOutcome
from .lifecycle import AccessScopePlan as AccessScopePlan
from .lifecycle import IdentityImportOutcome as IdentityImportOutcome
from .lifecycle import create_user_profile as create_user_profile
from .lifecycle import import_directory_identity as import_directory_identity
from .lifecycle import update_access_profile as update_access_profile
from .lifecycle import update_user_profile as update_user_profile
from .policy import effective_platform_admin_ids as effective_platform_admin_ids

# Caller-facing names are declared once; internal implementation files may move.
# HTTP adapters default to the user/access lifecycle operations and their outcome
# types. The access roster adapter additionally reads the effective platform-admin
# set; no other endpoint may recompute that policy input.
CALLER_EXPORTS = {
    "AccessProfileUpdateOutcome": ("service", "endpoint"),
    "AccessScopePlan": ("service", "endpoint"),
    "IdentityImportOutcome": ("service", "endpoint"),
    "create_user_profile": ("service", "endpoint"),
    "effective_platform_admin_ids": ("service", "access_roster_adapter"),
    "import_directory_identity": ("service", "endpoint"),
    "update_access_profile": ("service", "endpoint", "access_roster_adapter"),
    "update_user_profile": ("service", "endpoint"),
}

CALLER_ROLES = {
    "app.api.v1.endpoints.access": "access_roster_adapter",
}

CALLER_FACADES = ()

__all__ = list(CALLER_EXPORTS)
