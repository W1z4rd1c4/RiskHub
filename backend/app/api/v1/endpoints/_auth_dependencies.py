from __future__ import annotations

from collections.abc import Iterable

from fastapi import Depends, HTTPException, status

from app.api.deps import get_current_user
from app.core.permissions import can_manage_users, ensure_business_view_access
from app.core.security import require_permission
from app.models import User
from app.models.role import RoleType
from app.models.user import AccessScope
from app.services.vendor_report_policy import can_access_vendor_reports

RoleName = RoleType | str


def _role_name(role: RoleName) -> str:
    return role.value if isinstance(role, RoleType) else str(role)


def _allowed_role_names(allowed_roles: Iterable[RoleName]) -> frozenset[str]:
    return frozenset(_role_name(role) for role in allowed_roles)


def require_role(
    current_user: User,
    *,
    allowed_roles: Iterable[RoleName],
    detail: str,
    require_global_scope: bool = False,
) -> User:
    role = getattr(current_user, "role", None)
    role_name = getattr(role, "name", None)
    if (
        role is None
        or getattr(role, "is_active", True) is False
        or role_name not in _allowed_role_names(allowed_roles)
    ):
        raise HTTPException(status_code=403, detail=detail)
    if require_global_scope and getattr(current_user, "access_scope", None) != AccessScope.GLOBAL:
        raise HTTPException(status_code=403, detail=detail)
    return current_user


def role_dependency(
    *,
    allowed_roles: Iterable[RoleName],
    detail: str,
    require_global_scope: bool = False,
):
    allowed = tuple(allowed_roles)

    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        return require_role(
            current_user,
            allowed_roles=allowed,
            detail=detail,
            require_global_scope=require_global_scope,
        )

    setattr(role_checker, "required_roles", _allowed_role_names(allowed))
    return role_checker


def require_cro(current_user: User) -> User:
    return require_role(
        current_user,
        allowed_roles=RoleType.cro_only_roles(),
        detail="Risk Hub access requires CRO role",
        require_global_scope=True,
    )


# Note: ensure_platform_admin and require_platform_admin enforce an active ADMIN role
# without require_global_scope because pinned #196 lifecycle/audit contracts intentionally
# permit department-scoped platform-admin operators to invoke /users lifecycle and /admin
# audit/directory-check endpoints while still excluding them from effective global admin counts.
def ensure_platform_admin(current_user: User, *, detail: str = "Admin access required") -> User:
    return require_role(current_user, allowed_roles=(RoleType.ADMIN,), detail=detail)


require_platform_admin = role_dependency(allowed_roles=(RoleType.ADMIN,), detail="Admin access required")
get_cro_user = role_dependency(
    allowed_roles=RoleType.cro_only_roles(),
    detail="Risk Hub access requires CRO role",
    require_global_scope=True,
)


def require_governance_operator(current_user: User = Depends(get_current_user)) -> User:
    """Governance business workflows: business-data viewers with User-management authority."""
    ensure_business_view_access(current_user, detail="Platform admins cannot access Governance business data")
    if not can_manage_users(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    return current_user


_require_reports_read = require_permission("reports", "read")


def require_vendor_report_access(current_user: User = Depends(_require_reports_read)) -> User:
    """Vendor reports need reports:read first, then one of the vendor-report roles."""
    if not can_access_vendor_reports(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to vendor reports")
    return current_user


# Keep the route gate snapshot's reports:read marker on the direct route dependency.
setattr(require_vendor_report_access, "required_capability", ("reports", "read"))
