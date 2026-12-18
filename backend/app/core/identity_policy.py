"""One account-eligibility policy shared by authentication and lifecycle writers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import NoInspectionAvailable

from app.core.datetime_utils import utc_now

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.models.user import User

AUTO_DEPROVISION_REASONS = frozenset({"ad_deprovision", "missing", "directory_disabled"})
AUTHORITY_FIELDS = frozenset(
    {
        "password_changed",
        "is_active",
        "local_suspended",
        "restore_quarantined",
        "local_enrollment_state",
        "local_recovery_pending",
        "role_id",
        "access_scope",
        "department_id",
        "manager_id",
        "email",
    }
)


def _role_allows_access(user: User, *, require_loaded: bool) -> bool:
    try:
        state = sa_inspect(user)
    except NoInspectionAvailable:
        role = getattr(user, "role", None)
        return bool(role is not None and getattr(role, "is_active", False))
    if "role" in state.unloaded:
        return bool(not require_loaded and state.transient)
    role = user.role
    return bool(role is not None and role.is_active)


def has_active_role(user: User) -> bool:
    """Return True when the user has a loaded, active role."""
    return _role_allows_access(user, require_loaded=True)


def projected_account_active(user: User, *, settings: Settings | None = None) -> bool:
    """Recompute eligibility after an authorized underlying-state transition.

    NULL enrollment is compatible only with Entra and existing debug accounts;
    native production requires explicit completed enrollment. Unrelated profile
    synchronization must not use this to erase unexplained legacy inactivity.
    """
    if user.restore_quarantined or user.local_suspended or user.local_recovery_pending:
        return False
    if not _role_allows_access(user, require_loaded=False):
        return False
    return upstream_and_enrollment_allow_access(user, settings=settings)


def upstream_and_enrollment_allow_access(user: User, *, settings: Settings | None = None) -> bool:
    if user.external_id:
        denied = user.deprovision_reason in AUTO_DEPROVISION_REASONS or user.directory_sync_status in {
            "directory_disabled",
            "missing",
        }
        if denied and not user.has_active_break_glass(now=utc_now()):
            return False
    elif user.local_enrollment_state is not None:
        if user.local_enrollment_state != "enrolled":
            return False
    elif settings is not None and not settings.debug and settings.auth_mode == "password":
        return False
    return True


def can_authenticate_user(user: User, *, settings: Settings | None = None) -> bool:
    # Also respect the stored projection: unknown legacy inactivity fails closed.
    return bool(user.is_active and has_active_role(user) and projected_account_active(user, settings=settings))
