from __future__ import annotations

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import asc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import vendor_sub_outsourcing as audit_vendor_sub_outsourcing
from app.models import User, VendorSubOutsourcing
from app.models._archivable import archived_clause
from app.schemas.vendor_sub_outsourcing import (
    VendorSubOutsourcingCreate,
    VendorSubOutsourcingRead,
    VendorSubOutsourcingUpdate,
)
from app.services.transaction_boundary import commit_service_boundary

from .apply import apply_vendor_child_archive, apply_vendor_child_create, apply_vendor_child_edit
from .sub_outsourcing_policy import (
    acquire_sub_outsourcing_chain_lock,
    assert_chain_contract,
    assert_chain_predecessor,
    assert_sub_outsourcing_archive_allowed,
    assert_sub_outsourcing_mutation_vendor,
    assert_sub_outsourcing_restore_allowed,
    assert_sub_outsourcing_update_allowed,
    assert_sub_outsourcing_vendor_readable,
)
from .sub_outsourcing_projection import (
    serialize_sub_outsourcing_collection,
    serialize_sub_outsourcing_detail_with_derived,
)


async def create_vendor_sub_outsourcing_detail(
    *,
    db: AsyncSession,
    vendor_id: int,
    payload: VendorSubOutsourcingCreate,
    current_user: User,
) -> VendorSubOutsourcingRead | JSONResponse:
    vendor = await assert_sub_outsourcing_mutation_vendor(
        db, vendor_id=vendor_id, current_user=current_user
    )
    # Canonical lock order (matches approval resolution, vendor_resolution.py):
    # Vendor row FOR UPDATE first, THEN the chain advisory lock. The reverse
    # order deadlocks against a concurrent resolution on the same Vendor,
    # which holds the row lock while requesting the chain lock.
    await acquire_sub_outsourcing_chain_lock(db, vendor_id=vendor_id)
    await assert_chain_contract(db, vendor_id=vendor.id, contract_id=payload.contract_id)
    if payload.predecessor_id is not None:
        await assert_chain_predecessor(
            db,
            vendor_id=vendor.id,
            contract_id=payload.contract_id,
            predecessor_id=payload.predecessor_id,
        )
    from app.services._governed_mutations import (
        submit_vendor_child_mutation_if_required,
    )

    values = payload.model_dump(exclude={"request_reason"})
    proposed = jsonable_encoder(values)
    queued = await submit_vendor_child_mutation_if_required(
        db=db,
        vendor=vendor,
        mutation_kind="vendor.sub_outsourcing.create",
        child_id=None,
        before=None,
        after=proposed,
        current_user=current_user,
        request_reason=payload.request_reason,
    )
    if queued is not None:
        return queued

    entry = await apply_vendor_child_create(db, vendor=vendor, child_model=VendorSubOutsourcing, values=values)

    await audit_vendor_sub_outsourcing.vendor_sub_outsourcing_created(db, actor=current_user, entry=entry)
    await commit_service_boundary(db, boundary="vendor_sub_outsourcing_create")
    await db.refresh(entry)
    return await serialize_sub_outsourcing_detail_with_derived(
        db, entry, current_user=current_user, vendor=vendor
    )


async def list_vendor_sub_outsourcing_collection(
    *,
    db: AsyncSession,
    vendor_id: int,
    current_user: User,
    include_archived: bool,
) -> list[VendorSubOutsourcingRead]:
    vendor = await assert_sub_outsourcing_vendor_readable(
        db, vendor_id=vendor_id, current_user=current_user
    )

    query = select(VendorSubOutsourcing).where(VendorSubOutsourcing.vendor_id == vendor.id)
    if not include_archived:
        query = query.where(archived_clause(VendorSubOutsourcing, archived=False))
    rows = (await db.execute(query.order_by(asc(VendorSubOutsourcing.id)))).scalars().all()
    return await serialize_sub_outsourcing_collection(db, list(rows), current_user=current_user, vendor=vendor)


async def update_vendor_sub_outsourcing_detail(
    *,
    db: AsyncSession,
    vendor_id: int,
    entry_id: int,
    payload: VendorSubOutsourcingUpdate,
    current_user: User,
) -> VendorSubOutsourcingRead | JSONResponse:
    entry = await assert_sub_outsourcing_update_allowed(
        db, vendor_id=vendor_id, entry_id=entry_id, current_user=current_user
    )
    # Chain advisory lock AFTER the Vendor row lock (canonical order; see create).
    await acquire_sub_outsourcing_chain_lock(db, vendor_id=vendor_id)
    vendor = await assert_sub_outsourcing_vendor_readable(
        db, vendor_id=vendor_id, current_user=current_user
    )
    updates = {field: getattr(payload, field) for field in payload.model_fields_set}
    updates.pop("request_reason", None)
    if not updates:
        return await serialize_sub_outsourcing_detail_with_derived(
            db, entry, current_user=current_user, vendor=vendor
        )

    # Chain integrity holds for the entry's POST-mutation state.
    new_contract_id = updates.get("contract_id", entry.contract_id)
    new_predecessor_id = updates.get("predecessor_id", entry.predecessor_id)
    if "contract_id" in updates:
        await assert_chain_contract(db, vendor_id=vendor.id, contract_id=new_contract_id)
        if new_contract_id != entry.contract_id:
            child_on_other_contract = await db.scalar(
                select(VendorSubOutsourcing.id)
                .where(
                    VendorSubOutsourcing.predecessor_id == entry.id,
                    VendorSubOutsourcing.contract_id != new_contract_id,
                )
                .limit(1)
            )
            if child_on_other_contract is not None:
                from app.core.exceptions import ValidationError

                raise ValidationError(
                    "Cannot change contract_id while downstream sub-outsourcing entries "
                    "reference this entry as predecessor",
                    status_code=422,
                )
    if new_predecessor_id is not None and ("contract_id" in updates or "predecessor_id" in updates):
        await assert_chain_predecessor(
            db,
            vendor_id=vendor.id,
            contract_id=new_contract_id,
            predecessor_id=new_predecessor_id,
            entry_id=entry.id,
        )
    from app.services._governed_mutations import (
        submit_vendor_child_mutation_if_required,
    )

    before = {field: jsonable_encoder(getattr(entry, field)) for field in updates}
    after = jsonable_encoder(updates)
    queued = await submit_vendor_child_mutation_if_required(
        db=db,
        vendor=vendor,
        mutation_kind="vendor.sub_outsourcing.edit",
        child_id=entry.id,
        before=before,
        after=after,
        current_user=current_user,
        request_reason=payload.request_reason,
    )
    if queued is not None:
        return queued

    changes = audit_vendor_sub_outsourcing.vendor_sub_outsourcing_update_changes(entry, updates)
    apply_vendor_child_edit(vendor=vendor, child=entry, updates=updates)

    await audit_vendor_sub_outsourcing.vendor_sub_outsourcing_updated(
        db, actor=current_user, entry=entry, changes=changes
    )
    await commit_service_boundary(db, boundary="vendor_sub_outsourcing_update")
    await db.refresh(entry)
    return await serialize_sub_outsourcing_detail_with_derived(
        db, entry, current_user=current_user, vendor=vendor
    )


async def archive_vendor_sub_outsourcing_detail(
    *,
    db: AsyncSession,
    vendor_id: int,
    entry_id: int,
    current_user: User,
    request_reason: str | None = None,
) -> JSONResponse | None:
    entry = await assert_sub_outsourcing_archive_allowed(
        db, vendor_id=vendor_id, entry_id=entry_id, current_user=current_user
    )
    # Chain advisory lock AFTER the Vendor row lock (canonical order; see create).
    await acquire_sub_outsourcing_chain_lock(db, vendor_id=vendor_id)
    vendor = await assert_sub_outsourcing_vendor_readable(
        db, vendor_id=vendor_id, current_user=current_user
    )
    from app.services._governed_mutations import (
        submit_vendor_child_mutation_if_required,
    )

    queued = await submit_vendor_child_mutation_if_required(
        db=db,
        vendor=vendor,
        mutation_kind="vendor.sub_outsourcing.archive",
        child_id=entry.id,
        before={"is_archived": False},
        after={"is_archived": True},
        current_user=current_user,
        request_reason=request_reason,
    )
    if queued is not None:
        return queued
    changes = audit_vendor_sub_outsourcing.vendor_sub_outsourcing_archive_changes(entry)
    apply_vendor_child_archive(vendor=vendor, child=entry, actor=current_user)

    await audit_vendor_sub_outsourcing.vendor_sub_outsourcing_archived(
        db, actor=current_user, entry=entry, changes=changes
    )
    await commit_service_boundary(db, boundary="vendor_sub_outsourcing_archive")
    return None


async def restore_vendor_sub_outsourcing_detail(
    *,
    db: AsyncSession,
    vendor_id: int,
    entry_id: int,
    current_user: User,
) -> VendorSubOutsourcingRead:
    entry = await assert_sub_outsourcing_restore_allowed(
        db, vendor_id=vendor_id, entry_id=entry_id, current_user=current_user
    )
    # Chain advisory lock AFTER the Vendor row lock (canonical order; see create).
    await acquire_sub_outsourcing_chain_lock(db, vendor_id=vendor_id)
    vendor = await assert_sub_outsourcing_vendor_readable(
        db, vendor_id=vendor_id, current_user=current_user
    )
    from app.services._governed_mutations import assert_no_pending_vendor_mutation

    await assert_no_pending_vendor_mutation(db, vendor_id=vendor.id)
    changes = audit_vendor_sub_outsourcing.vendor_sub_outsourcing_restore_changes(entry)
    apply_vendor_child_archive(vendor=vendor, child=entry, actor=current_user, restore=True)

    await audit_vendor_sub_outsourcing.vendor_sub_outsourcing_restored(
        db, actor=current_user, entry=entry, changes=changes
    )
    await commit_service_boundary(db, boundary="vendor_sub_outsourcing_restore")
    await db.refresh(entry)
    return await serialize_sub_outsourcing_detail_with_derived(
        db, entry, current_user=current_user, vendor=vendor
    )
