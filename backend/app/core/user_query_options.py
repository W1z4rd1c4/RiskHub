"""
Shared query options for User model eager-loading patterns.

Centralizes relationship-loading specifications used across user-related endpoints
to reduce duplication while preserving exact loading semantics.
"""

from sqlalchemy.orm import joinedload, selectinload

from app.models import Role, RolePermission, User


def user_selectinload_options(*, include_permissions: bool = False, include_manager: bool = True) -> list:
    """
    Build SQLAlchemy selectinload options for User queries.

    Args:
        include_permissions: If True, include role->permissions->permission chain
                            (heavier, used by access management endpoints).
                            If False, load role without its permission chain.
        include_manager: Include the self-referential display relationship.
                         Disable for populate_existing authority queries: a manager
                         may also be a selected User, and refreshing it through a
                         second loader path can expire its already-loaded role.

    Returns:
        List of loader options to pass to .options().
    """
    role_option = selectinload(User.role)
    if include_permissions:
        role_option = role_option.selectinload(Role.permissions).joinedload(RolePermission.permission)
    options = [role_option, selectinload(User.department)]
    if include_manager:
        options.append(selectinload(User.manager))
    return options


def user_auth_load_options(*, include_permissions: bool = True, include_manager: bool = False) -> list:
    """
    Build low-RTT eager-load options for single-user authentication lookups.

    Uses joinedload for many-to-one relationships (role, department) and a single
    selectinload + joinedload for role permissions, reducing per-request auth SQL
    queries from 5-6 down to 2 without row duplication on the outer query.
    """
    role_option = joinedload(User.role)
    if include_permissions:
        role_option = role_option.selectinload(Role.permissions).joinedload(RolePermission.permission)
    options = [role_option, joinedload(User.department)]
    if include_manager:
        options.append(joinedload(User.manager))
    return options
