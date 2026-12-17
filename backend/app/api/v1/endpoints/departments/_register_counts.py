"""Department metrics from scoped rows and canonical workbook derivations."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import has_permission, vendor_visibility_clause
from app.models import Asset, Process, User, Vendor
from app.services._ict_register_lifecycle.asset_policy import asset_visibility_clause
from app.services._ict_register_lifecycle.asset_projection import _viewer_filtered_asset_graph
from app.services._ict_register_lifecycle.derivation import (
    ANO,
    CRITICALITY_CLASSES,
    TIER_CRITICAL,
    derive_ict_register,
)
from app.services._ict_register_lifecycle.derivation_inputs import load_ict_register_graph
from app.services._ict_register_lifecycle.policy import process_visibility_clause
from app.services._ict_register_reference.parameters import (
    IctWorkbookParameterSet,
    load_ict_workbook_parameter_set,
)
from app.services._register_listings import can_view_vendor_full_derivation

_CLASS_CRITICAL = CRITICALITY_CLASSES[3]


@dataclass(frozen=True)
class DepartmentRegisterCounts:
    process_count: int = 0
    critical_process_count: int = 0
    cif_process_count: int = 0
    asset_count: int = 0
    critical_asset_count: int = 0
    legacy_asset_count: int = 0


@dataclass(frozen=True)
class DepartmentOperationalRegisterCounts:
    register_counts: DepartmentRegisterCounts
    process_accountability_gap_count: int = 0
    asset_accountability_gap_count: int = 0
    vendor_count: int = 0
    critical_vendor_count: int | None = None
    dora_vendor_count: int = 0
    significant_vendor_count: int = 0


async def load_department_operational_register_counts(
    db: AsyncSession,
    *,
    department_id: int,
    current_user: User,
    include_vendors: bool = True,
    parameters: IctWorkbookParameterSet | None = None,
) -> DepartmentOperationalRegisterCounts:
    """Count live, visible department Processes, Assets, and Vendors with at most one ICT graph load.

    The register's criticality/CIF/legacy/tier facets keep the department and live
    filters. Reuse canonical derivations, including viewer-filtered Asset inputs,
    rather than counting entered fields or invoking org-wide vendor listing.
    Pending proposals affect list metadata, not these operational values; rowless
    creations are outside this population. Linked archived rows still follow the
    canonical derivation loader's rules.
    """
    can_read_processes = has_permission(current_user, "processes", "read")
    can_read_assets = has_permission(current_user, "assets", "read")
    can_read_vendors = bool(include_vendors and has_permission(current_user, "vendors", "read"))

    processes: list[Process] = []
    if can_read_processes:
        process_query = select(Process).where(Process.owning_department_id == department_id, Process.live())
        process_visibility = process_visibility_clause(current_user)
        if process_visibility is not None:
            process_query = process_query.where(process_visibility)
        processes = list((await db.execute(process_query)).scalars().all())

    assets: list[Asset] = []
    if can_read_assets:
        asset_query = select(Asset).where(Asset.owning_department_id == department_id, Asset.live())
        asset_visibility = asset_visibility_clause(current_user)
        if asset_visibility is not None:
            asset_query = asset_query.where(asset_visibility)
        assets = list((await db.execute(asset_query)).scalars().all())

    vendors: list[Vendor] = []
    if can_read_vendors:
        vendor_query = select(Vendor).where(
            Vendor.department_id == department_id,
            Vendor.live(),
            vendor_visibility_clause(current_user, department_id=department_id),
        )
        vendors = list((await db.execute(vendor_query)).scalars().all())

    process_count = len(processes)
    process_accountability_gap_count = sum(1 for process in processes if process.process_owner_user_id is None)
    asset_count = len(assets)
    asset_accountability_gap_count = sum(
        1 for asset in assets if asset.business_owner_user_id is None or asset.ict_owner_user_id is None
    )
    vendor_count = len(vendors)
    significant_vendor_count = sum(1 for vendor in vendors if bool(vendor.is_significant_vendor))
    dora_vendor_count = sum(1 for vendor in vendors if bool(vendor.dora_relevant))

    can_derive_vendors = bool(can_read_vendors and can_view_vendor_full_derivation(current_user))
    vendors_to_derive = vendors if can_derive_vendors else []

    critical_process_count = 0
    cif_process_count = 0
    critical_asset_count = 0
    legacy_asset_count = 0
    critical_vendor_count: int | None = 0 if can_derive_vendors else None

    if processes or assets or vendors_to_derive:
        effective_parameters = (
            parameters if parameters is not None else await load_ict_workbook_parameter_set(db)
        )
        graph = await load_ict_register_graph(
            db,
            processes=processes,
            assets=assets,
            vendors=vendors_to_derive,
        )
        asset_graph_unrestricted = bool(
            process_visibility_clause(current_user) is None
            and asset_visibility_clause(current_user) is None
            and has_permission(current_user, "vendors", "read")
            and vendor_visibility_clause(current_user) is None
        )

        derivation = None
        if processes or vendors_to_derive or (assets and asset_graph_unrestricted):
            derivation = derive_ict_register(graph, effective_parameters)

        if processes and derivation is not None:
            critical_process_count = sum(
                1 for process in processes if derivation.processes[process.id].criticality_class == _CLASS_CRITICAL
            )
            cif_process_count = sum(1 for process in processes if derivation.processes[process.id].cif == ANO)

        if vendors_to_derive and derivation is not None:
            critical_vendor_count = sum(
                1 for vendor in vendors_to_derive if derivation.vendors[vendor.id].tier == TIER_CRITICAL
            )

        if assets:
            if asset_graph_unrestricted and derivation is not None:
                asset_derivation = derivation
            else:
                filtered_asset_graph = await _viewer_filtered_asset_graph(
                    db,
                    graph=graph,
                    target_asset_ids={asset.id for asset in assets},
                    current_user=current_user,
                )
                asset_derivation = derive_ict_register(filtered_asset_graph, effective_parameters)
            critical_asset_count = sum(
                1 for asset in assets if asset_derivation.assets[asset.id].resulting_criticality == _CLASS_CRITICAL
            )
            legacy_asset_count = sum(1 for asset in assets if asset_derivation.assets[asset.id].legacy == ANO)

    return DepartmentOperationalRegisterCounts(
        register_counts=DepartmentRegisterCounts(
            process_count=process_count,
            critical_process_count=critical_process_count,
            cif_process_count=cif_process_count,
            asset_count=asset_count,
            critical_asset_count=critical_asset_count,
            legacy_asset_count=legacy_asset_count,
        ),
        process_accountability_gap_count=process_accountability_gap_count,
        asset_accountability_gap_count=asset_accountability_gap_count,
        vendor_count=vendor_count,
        critical_vendor_count=critical_vendor_count,
        dora_vendor_count=dora_vendor_count,
        significant_vendor_count=significant_vendor_count,
    )


async def load_department_register_counts(
    db: AsyncSession, *, department_id: int, current_user: User
) -> DepartmentRegisterCounts:
    """Count the live, visible owning-department population without list DTOs."""
    operational = await load_department_operational_register_counts(
        db,
        department_id=department_id,
        current_user=current_user,
        include_vendors=False,
    )
    return operational.register_counts
