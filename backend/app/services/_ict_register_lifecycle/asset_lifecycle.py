from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import asset as audit_asset
from app.core.exceptions import NotFoundError, ValidationError
from app.models import User
from app.schemas.asset import AssetCreate, AssetRead, AssetUpdate
from app.services._asset_owner_lock import acquire_asset_owner_identity_locks
from app.services.transaction_boundary import commit_service_boundary

from .asset_apply import apply_asset_archive, apply_asset_create, apply_asset_edit
from .asset_policy import (
    assert_active_asset_department,
    assert_active_asset_owner,
    assert_asset_archive_allowed,
    assert_asset_create_allowed,
    assert_asset_ordinary_mutation_allowed,
    assert_asset_readable,
    assert_asset_restore_allowed,
    assert_asset_update_allowed,
    can_read_asset_record,
    load_asset,
    load_asset_for_update,
)
from .asset_projection import (
    serialize_asset_detail_with_primary,
)
from .lifecycle_adapters import (
    extract_updates,
)


async def create_asset_detail(
    *,
    db: AsyncSession,
    payload: AssetCreate,
    current_user: User,
) -> AssetRead:
    await assert_asset_create_allowed(current_user=current_user)

    from app.services._governed_mutations import (
        acquire_asset_name_lock,
        duplicate_asset_display_name_exists,
        submit_asset_creation_if_required,
    )

    await acquire_asset_name_lock(db, asset_name=payload.name)
    await acquire_asset_owner_identity_locks(
        db,
        user_ids=(payload.business_owner_user_id, payload.ict_owner_user_id),
    )
    business_owner = await assert_active_asset_owner(
        db,
        user_id=payload.business_owner_user_id,
        acquire_identity_lock=False,
    )
    ict_owner = await assert_active_asset_owner(
        db,
        user_id=payload.ict_owner_user_id,
        acquire_identity_lock=False,
    )
    department = await assert_active_asset_department(
        db,
        department_id=payload.owning_department_id,
    )

    queued = await submit_asset_creation_if_required(
        db=db,
        payload=payload,
        current_user=current_user,
        business_owner=business_owner,
        ict_owner=ict_owner,
        department=department,
        name_lock_acquired=True,
    )
    if queued is not None:
        return queued

    # ``submit_asset_creation_if_required`` holds the rowless name lock even
    # when policy allows direct application. Recheck under that lock so a
    # concurrent approval resolution cannot create a duplicate display name.
    if await duplicate_asset_display_name_exists(db, asset_name=payload.name):
        raise ValidationError("An Asset with this name already exists")

    asset = await apply_asset_create(
        db, values=payload.model_dump(exclude={"request_reason"}),
        business_owner=business_owner, ict_owner=ict_owner, department=department,
    )

    await audit_asset.asset_created(db, actor=current_user, asset=asset)
    await commit_service_boundary(db, boundary="ict_register_asset_create")
    reloaded = await load_asset(db, asset.id)
    if reloaded is None:
        raise AssertionError("The created record could not be reloaded")
    # A freshly created Asset has no Link relations yet; the derived block
    # still rides the payload with its empty-links shape (compute-on-read).
    return await serialize_asset_detail_with_primary(db, reloaded, current_user=current_user)


async def read_asset_detail(
    *,
    db: AsyncSession,
    asset_id: int,
    current_user: User,
) -> AssetRead:
    asset = await assert_asset_readable(db, asset_id=asset_id, current_user=current_user)
    return await serialize_asset_detail_with_primary(db, asset, current_user=current_user)


async def update_asset_detail(
    *,
    db: AsyncSession,
    asset_id: int,
    payload: AssetUpdate,
    current_user: User,
) -> AssetRead:
    asset = await assert_asset_update_allowed(db, asset_id=asset_id, current_user=current_user)
    updates = extract_updates(
        payload,
        non_nullable_fields=(
            "name",
            "business_owner_user_id",
            "ict_owner_user_id",
            "owning_department_id",
        ),
    )
    if not updates:
        return await serialize_asset_detail_with_primary(db, asset, current_user=current_user)

    updates.pop("request_reason", None)
    updates = {
        field: value
        for field, value in updates.items()
        if getattr(asset, field) != value
    }
    if not updates:
        return await serialize_asset_detail_with_primary(
            db,
            asset,
            current_user=current_user,
        )

    from app.services._governed_mutations import (
        acquire_asset_name_lock,
        assert_no_pending_asset_mutation,
        duplicate_asset_display_name_exists,
        submit_asset_edit_if_required,
    )

    if "name" in updates:
        # A rename shares the asset name lock so a concurrent creation or
        # governed resolution cannot land the same display name.
        await acquire_asset_name_lock(db, asset_name=updates["name"])

    proposed_business_owner_id = (
        int(updates["business_owner_user_id"]) if "business_owner_user_id" in updates else asset.business_owner_user_id
    )
    proposed_ict_owner_id = (
        int(updates["ict_owner_user_id"]) if "ict_owner_user_id" in updates else asset.ict_owner_user_id
    )
    asset = await assert_asset_ordinary_mutation_allowed(
        db,
        asset_id=asset_id,
        current_user=current_user,
        additional_owner_user_ids=(
            proposed_business_owner_id,
            proposed_ict_owner_id,
        ),
    )
    updates = {
        field: value
        for field, value in updates.items()
        if getattr(asset, field) != value
    }
    if not updates:
        return await serialize_asset_detail_with_primary(
            db,
            asset,
            current_user=current_user,
        )

    await assert_no_pending_asset_mutation(db, asset_id=asset.id)

    # Validate name uniqueness and referenced owners/department before any
    # governed proposal is queued so invalid edits fail fast without locking.
    if "name" in updates and await duplicate_asset_display_name_exists(
        db,
        asset_name=updates["name"],
        exclude_asset_id=asset.id,
    ):
        raise ValidationError("An Asset with this name already exists")

    business_owner = None
    ict_owner = None
    department = None
    if "business_owner_user_id" in updates:
        business_owner = await assert_active_asset_owner(
            db,
            user_id=int(updates["business_owner_user_id"]),
            acquire_identity_lock=False,
        )
    if "ict_owner_user_id" in updates:
        ict_owner = await assert_active_asset_owner(
            db,
            user_id=int(updates["ict_owner_user_id"]),
            acquire_identity_lock=False,
        )
    if "owning_department_id" in updates:
        department = await assert_active_asset_department(
            db,
            department_id=int(updates["owning_department_id"]),
        )

    queued = await submit_asset_edit_if_required(
        db=db,
        asset=asset,
        payload=payload,
        current_user=current_user,
        updates=updates,
    )
    if queued is not None:
        return queued

    changes = audit_asset.asset_update_changes(asset, updates)
    apply_asset_edit(
        asset=asset, updates=updates, business_owner=business_owner, ict_owner=ict_owner, department=department,
    )
    await audit_asset.asset_updated(db, actor=current_user, asset=asset, changes=changes)
    await commit_service_boundary(db, boundary="ict_register_asset_update")
    await db.refresh(asset)
    refreshed = await load_asset(db, asset.id)
    if refreshed is None:
        raise AssertionError("The updated record could not be reloaded")
    return await serialize_asset_detail_with_primary(db, refreshed, current_user=current_user)


async def archive_asset_detail(
    *,
    db: AsyncSession,
    asset_id: int,
    current_user: User,
    request_reason: str | None = None,
) -> None:
    asset = await assert_asset_archive_allowed(db, asset_id=asset_id, current_user=current_user)
    from app.services._governed_mutations import (
        submit_asset_archive_if_required,
    )

    queued = await submit_asset_archive_if_required(
        db=db,
        asset=asset,
        current_user=current_user,
        request_reason=request_reason,
    )
    if queued is not None:
        return queued
    changes = audit_asset.asset_archive_changes(asset)
    apply_asset_archive(asset=asset, actor=current_user)
    await audit_asset.asset_archived(db, actor=current_user, asset=asset, changes=changes)
    await commit_service_boundary(db, boundary="ict_register_asset_archive")


async def restore_asset_detail(
    *,
    db: AsyncSession,
    asset_id: int,
    current_user: User,
) -> AssetRead:
    asset = await assert_asset_restore_allowed(db, asset_id=asset_id, current_user=current_user)
    locked_asset = await load_asset_for_update(db, asset.id)
    if locked_asset is None or not can_read_asset_record(current_user, locked_asset):
        raise NotFoundError("Asset not found")
    if not locked_asset.is_archived:
        raise ValidationError("Asset is not archived")
    asset = locked_asset
    from app.services._governed_mutations import (
        assert_no_pending_asset_mutation,
    )

    await assert_no_pending_asset_mutation(db, asset_id=asset.id)
    changes = audit_asset.asset_restore_changes(asset)
    apply_asset_archive(asset=asset, actor=current_user, restore=True)
    await audit_asset.asset_restored(db, actor=current_user, asset=asset, changes=changes)
    await commit_service_boundary(db, boundary="ict_register_asset_restore")
    await db.refresh(asset)
    restored = await load_asset(db, asset.id)
    if restored is None:
        raise AssertionError("The restored record could not be reloaded")
    return await serialize_asset_detail_with_primary(db, restored, current_user=current_user)
