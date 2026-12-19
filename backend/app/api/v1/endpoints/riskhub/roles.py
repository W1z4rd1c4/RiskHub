from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.activity_logger import log_activity
from app.core.policy import IMMUTABLE_SYSTEM_ROLES, PROTECTED_SYSTEM_ROLES
from app.db.session import get_db
from app.models import User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.schemas.riskhub import RoleHubCreate, RoleHubRead, RoleHubUpdate
from app.services._riskhub_config import (
    build_config_audit_plan,
    load_role_for_update,
    role_to_read,
    run_config_create,
    run_config_delete,
    run_config_restore,
    run_config_update,
    validate_permission_ids,
)

from ._shared import get_cro_user

router = APIRouter()


@router.get("/roles", response_model=list[RoleHubRead])
async def list_roles(
    db: AsyncSession = Depends(get_db),
    cro_user: User = Depends(get_cro_user),
    include_inactive: bool = Query(False, description="Include soft-deleted roles"),
) -> list[RoleHubRead]:
    """List all roles with permissions. CRO only."""
    from app.models.role import Role, RolePermission

    query = (
        select(Role)
        .options(
            selectinload(Role.permissions).selectinload(RolePermission.permission),
        )
        .order_by(Role.display_name)
    )

    if not include_inactive:
        query = query.where(Role.is_active.is_(True))

    result = await db.execute(query)
    roles = list(result.scalars().unique().all())

    role_ids = [r.id for r in roles]
    active_user_counts: dict[int, int] = {}
    if role_ids:
        count_rows = (
            await db.execute(
                select(User.role_id, func.count(User.id))
                .where(User.role_id.in_(role_ids), User.is_active.is_(True))
                .group_by(User.role_id)
            )
        ).all()
        active_user_counts = {role_id: int(count) for role_id, count in count_rows if role_id is not None}

    return [
        role_to_read(r, user_count=active_user_counts.get(r.id, 0))
        for r in roles
    ]


@router.post("/roles", response_model=RoleHubRead, status_code=201)
async def create_role(
    data: RoleHubCreate,
    db: AsyncSession = Depends(get_db),
    cro_user: User = Depends(get_cro_user),
) -> RoleHubRead:
    """Create a new role. CRO only."""
    from app.models.role import Role, RolePermission

    # Check for duplicate name
    existing = await db.execute(select(Role).where(Role.name == data.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Role name '{data.name}' already exists")
    permissions = await validate_permission_ids(db, data.permission_ids)

    role = Role(
        name=data.name,
        display_name=data.display_name,
        description=data.description,
        is_system=False,
        is_active=True,
    )
    db.add(role)
    await db.flush()  # Get the role ID

    for perm in permissions:
        role_perm = RolePermission(role_id=role.id, permission_id=perm.id)
        db.add(role_perm)

    await run_config_create(
        db=db,
        actor=cro_user,
        audit_plan=build_config_audit_plan(
            action=ActivityAction.CREATE,
            entity_type=ActivityEntityType.ROLE,
            entity_id=role.id,
            entity_name=role.display_name,
            safe_entity_label=role.display_name,
            description=f"Created role: {role.display_name}",
        ),
        log_activity_func=log_activity,
    )

    # Reload with relationships
    result = await db.execute(
        select(Role)
        .options(selectinload(Role.permissions).selectinload(RolePermission.permission))
        .where(Role.id == role.id)
    )
    role = result.scalar_one()

    return role_to_read(role, user_count=0)


@router.patch("/roles/{id}", response_model=RoleHubRead)
async def update_role(
    id: int,
    data: RoleHubUpdate,
    db: AsyncSession = Depends(get_db),
    cro_user: User = Depends(get_cro_user),
) -> RoleHubRead:
    """Update a role. CRO only."""
    from app.models.role import Role, RolePermission

    role = await load_role_for_update(db, id)
    if not role.is_active:
        raise HTTPException(status_code=400, detail="Cannot update inactive role")

    # Core system roles are immutable
    if role.name in IMMUTABLE_SYSTEM_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"The {role.display_name} role is a core system role and cannot be modified.",
        )

    # Update basic fields
    if data.display_name is not None:
        role.display_name = data.display_name
    if data.description is not None:
        role.description = data.description

    # Update permissions if provided
    if data.permission_ids is not None:
        permissions = await validate_permission_ids(db, data.permission_ids)
        # Clear existing permissions
        await db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))

        for perm in permissions:
            role_perm = RolePermission(role_id=role.id, permission_id=perm.id)
            db.add(role_perm)

    await run_config_update(
        db=db,
        actor=cro_user,
        audit_plan=build_config_audit_plan(
            action=ActivityAction.UPDATE,
            entity_type=ActivityEntityType.ROLE,
            entity_id=role.id,
            entity_name=role.display_name,
            safe_entity_label=role.display_name,
            description=f"Updated role: {role.display_name}",
        ),
        log_activity_func=log_activity,
    )

    # Reload with relationships
    result = await db.execute(
        select(Role)
        .options(
            selectinload(Role.permissions).selectinload(RolePermission.permission),
        )
        .where(Role.id == role.id)
    )
    role = result.scalar_one()
    active_user_count = int(
        (
            await db.execute(
                select(func.count(User.id)).where(User.role_id == role.id, User.is_active.is_(True))
            )
        ).scalar()
        or 0
    )

    return role_to_read(role, user_count=active_user_count)


@router.delete("/roles/{id}")
async def delete_role(
    id: int,
    db: AsyncSession = Depends(get_db),
    cro_user: User = Depends(get_cro_user),
) -> dict:
    """Soft-delete a role. CRO only. Cannot delete system roles or roles with users."""
    role = await load_role_for_update(db, id)

    # Protected roles cannot be deleted
    if role.is_system or role.name in PROTECTED_SYSTEM_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete protected system role: {role.display_name}",
        )

    if not role.is_active:
        raise HTTPException(status_code=400, detail="Role is already deleted")

    active_user_count = int(
        (
            await db.execute(
                select(func.count(User.id)).where(User.role_id == role.id, User.is_active.is_(True))
            )
        ).scalar()
        or 0
    )
    if active_user_count:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete role with {active_user_count} active users. Reassign users first.",
        )

    role.is_active = False

    outcome = await run_config_delete(
        db=db,
        actor=cro_user,
        audit_plan=build_config_audit_plan(
            action=ActivityAction.DELETE,
            entity_type=ActivityEntityType.ROLE,
            entity_id=role.id,
            entity_name=role.display_name,
            safe_entity_label=role.display_name,
            description=f"Deleted role: {role.display_name}",
        ),
        entity=role,
        response_payload={"status": "deleted", "id": id},
        log_activity_func=log_activity,
    )

    return outcome.response_payload or {"status": "deleted", "id": id}


@router.post("/roles/{id}/restore", response_model=RoleHubRead)
async def restore_role(
    id: int,
    db: AsyncSession = Depends(get_db),
    cro_user: User = Depends(get_cro_user),
) -> RoleHubRead:
    """Restore a soft-deleted role. CRO only."""
    role = await load_role_for_update(db, id)

    if role.is_active:
        raise HTTPException(status_code=400, detail="Role is not deleted")

    role.is_active = True

    await run_config_restore(
        db=db,
        actor=cro_user,
        audit_plan=build_config_audit_plan(
            action=ActivityAction.UPDATE,
            entity_type=ActivityEntityType.ROLE,
            entity_id=role.id,
            entity_name=role.display_name,
            safe_entity_label=role.display_name,
            safe_description="Restored role",
            safe_description_siem="Restored role",
            description=f"Restored role: {role.display_name}",
        ),
        entity=role,
        refresh_entity=True,
        log_activity_func=log_activity,
    )

    return role_to_read(role, user_count=0)
