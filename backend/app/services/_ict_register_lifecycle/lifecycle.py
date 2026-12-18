from __future__ import annotations

from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import process as audit_process
from app.core.exceptions import NotFoundError, ValidationError
from app.models import Department, User
from app.schemas.process import ProcessCreate, ProcessRead, ProcessUpdate
from app.services._governed_mutations import (
    assert_no_pending_process_mutation,
    load_process_downstream_assets_for_update,
    submit_process_archive_if_required,
    submit_process_creation_if_required,
    submit_process_mutation_if_required,
)
from app.services._process_owner_lock import acquire_process_owner_identity_locks
from app.services.transaction_boundary import commit_service_boundary

from .lifecycle_adapters import (
    extract_updates,
)
from .policy import (
    assert_active_owning_department,
    assert_active_process_owner,
    assert_process_create_allowed,
    assert_process_lifecycle_mutation_allowed,
    assert_process_ordinary_mutation_allowed,
    assert_process_readable,
    assert_process_update_allowed,
    can_read_process_record,
    load_process,
)
from .process_apply import apply_process_archive, apply_process_create, apply_process_edit
from .projection import serialize_process_detail_with_derived


async def create_process_detail(
    *,
    db: AsyncSession,
    payload: ProcessCreate,
    current_user: User,
) -> ProcessRead | JSONResponse:
    await assert_process_create_allowed(current_user=current_user)
    owner = await assert_active_process_owner(db, user_id=payload.process_owner_user_id)
    department = await assert_active_owning_department(
        db,
        department_id=payload.owning_department_id,
    )

    queued = await submit_process_creation_if_required(
        db=db,
        payload=payload,
        current_user=current_user,
        owner=owner,
        department=department,
    )
    if queued is not None:
        return queued

    process = await apply_process_create(
        db,
        values=payload.model_dump(exclude={"request_reason"}),
        owner=owner,
        department=department,
    )

    await audit_process.process_created(db, actor=current_user, process=process)
    await commit_service_boundary(db, boundary="ict_register_process_create")
    reloaded = await load_process(db, process.id)
    if reloaded is None:
        raise AssertionError("The created record could not be reloaded")
    return await serialize_process_detail_with_derived(db, reloaded, current_user=current_user)


async def read_process_detail(
    *,
    db: AsyncSession,
    process_id: int,
    current_user: User,
) -> ProcessRead:
    process = await assert_process_readable(db, process_id=process_id, current_user=current_user)
    return await serialize_process_detail_with_derived(db, process, current_user=current_user)


async def update_process_detail(
    *,
    db: AsyncSession,
    process_id: int,
    payload: ProcessUpdate,
    current_user: User,
) -> ProcessRead | JSONResponse:
    process = await assert_process_update_allowed(
        db,
        process_id=process_id,
        current_user=current_user,
    )
    updates = extract_updates(
        payload,
        non_nullable_fields=(
            "l0_area",
            "l1_process",
            "process_owner_user_id",
            "owning_department_id",
        ),
    )
    request_reason = updates.pop("request_reason", None)
    if not updates:
        return await serialize_process_detail_with_derived(db, process, current_user=current_user)

    expected_owner_id = process.process_owner_user_id
    expected_owning_department_id = process.owning_department_id
    proposed_owner_id = (
        int(updates["process_owner_user_id"]) if "process_owner_user_id" in updates else expected_owner_id
    )
    # Canonical lock hierarchy: identity locks -> Department FOR UPDATE -> Process FOR UPDATE -> Asset FOR UPDATE.
    await acquire_process_owner_identity_locks(
        db,
        user_ids=(expected_owner_id, proposed_owner_id),
    )
    locked_departments: dict[int, Department] = {}
    if "owning_department_id" in updates:
        target_dept_id = int(updates["owning_department_id"])
        dept_ids = sorted(
            {dept_id for dept_id in (expected_owning_department_id, target_dept_id) if dept_id is not None}
        )
        if dept_ids:
            locked_dept_rows = (
                await db.execute(
                    select(Department)
                    .where(Department.id.in_(dept_ids))
                    .order_by(Department.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalars().all()
            locked_departments = {dept.id: dept for dept in locked_dept_rows}

    process = await assert_process_ordinary_mutation_allowed(
        db,
        process_id=process_id,
        current_user=current_user,
        expected_owner_user_id=expected_owner_id,
        expected_owning_department_id=expected_owning_department_id,
    )

    changed_fields = audit_process.process_update_changes(process, updates)
    updates = {field: value for field, value in updates.items() if field in changed_fields}
    if not updates:
        return await serialize_process_detail_with_derived(db, process, current_user=current_user)

    await assert_no_pending_process_mutation(db, process_id=process.id)

    new_owner = None
    if "process_owner_user_id" in updates:
        new_owner_id = int(updates["process_owner_user_id"])
        new_owner = await assert_active_process_owner(
            db,
            user_id=new_owner_id,
            acquire_identity_lock=False,
        )
    new_department = None
    if "owning_department_id" in updates:
        target_dept_id = int(updates["owning_department_id"])
        new_department = locked_departments.get(target_dept_id)
        if new_department is None or not new_department.is_active:
            raise ValidationError("Owning department must be active")

    queued = await submit_process_mutation_if_required(
        db=db,
        process=process,
        updates=updates,
        request_reason=request_reason,
        current_user=current_user,
        proposed_owner=new_owner,
        proposed_department=new_department,
    )
    if queued is not None:
        return queued

    downstream_assets = await load_process_downstream_assets_for_update(db, process_id=process.id)
    # Keep the old values captured before relationship assignments can autoflush.
    apply_process_edit(
        process=process,
        updates=updates,
        owner=new_owner,
        department=new_department,
        downstream_assets=downstream_assets,
    )
    await audit_process.process_updated(db, actor=current_user, process=process, changes=changed_fields)
    await commit_service_boundary(db, boundary="ict_register_process_update")
    await db.refresh(process)
    refreshed = await load_process(db, process.id)
    if refreshed is None:
        raise AssertionError("The updated record could not be reloaded")
    return await serialize_process_detail_with_derived(db, refreshed, current_user=current_user)


async def archive_process_detail(
    *,
    db: AsyncSession,
    process_id: int,
    current_user: User,
    request_reason: str | None = None,
) -> JSONResponse | None:
    process = await assert_process_lifecycle_mutation_allowed(
        db,
        process_id=process_id,
        current_user=current_user,
        restore=False,
    )
    if not can_read_process_record(current_user, process):
        raise NotFoundError("Process not found")
    await assert_no_pending_process_mutation(db, process_id=process.id)
    queued = await submit_process_archive_if_required(
        db=db,
        process=process,
        request_reason=request_reason,
        current_user=current_user,
    )
    if queued is not None:
        return queued
    downstream_assets = await load_process_downstream_assets_for_update(db, process_id=process.id)
    changes = audit_process.process_archive_changes(process)
    apply_process_archive(process=process, actor=current_user, downstream_assets=downstream_assets)
    await audit_process.process_archived(db, actor=current_user, process=process, changes=changes)
    await commit_service_boundary(db, boundary="ict_register_process_archive")
    return None


async def restore_process_detail(
    *,
    db: AsyncSession,
    process_id: int,
    current_user: User,
) -> ProcessRead:
    process = await assert_process_lifecycle_mutation_allowed(
        db,
        process_id=process_id,
        current_user=current_user,
        restore=True,
    )
    if not can_read_process_record(current_user, process):
        raise NotFoundError("Process not found")
    await assert_no_pending_process_mutation(db, process_id=process.id)
    downstream_assets = await load_process_downstream_assets_for_update(db, process_id=process.id)
    changes = audit_process.process_restore_changes(process)
    apply_process_archive(process=process, actor=current_user, downstream_assets=downstream_assets, restore=True)
    await audit_process.process_restored(db, actor=current_user, process=process, changes=changes)
    await commit_service_boundary(db, boundary="ict_register_process_restore")
    await db.refresh(process)
    restored = await load_process(db, process.id)
    if restored is None:
        raise AssertionError("The restored record could not be reloaded")
    return await serialize_process_detail_with_derived(db, restored, current_user=current_user)
