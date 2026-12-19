"""Department metrics from scoped rows and canonical workbook derivations."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import has_permission
from app.models import Asset, Process, User, Vendor
from app.services._ict_register_lifecycle.asset_policy import asset_visibility_clause
from app.services._ict_register_lifecycle.asset_projection import (
    _viewer_filtered_asset_graph,
    load_asset_derived_blocks,
)
from app.services._ict_register_lifecycle.derivation import (
    ANO,
    CRITICALITY_CLASSES,
    TIER_CRITICAL,
    derive_ict_register,
)
from app.services._ict_register_lifecycle.derivation_inputs import load_ict_register_graph
from app.services._ict_register_lifecycle.policy import process_visibility_clause
from app.services._ict_register_lifecycle.projection import load_process_derived_blocks
from app.services._ict_register_reference.parameters import (
    IctWorkbookParameterSet,
    load_ict_workbook_parameter_set,
)
from app.services._register_listings import can_view_vendor_full_derivation
from app.services._vendor_workflow import apply_vendor_visibility_scope

_DEFAULT_LOAD_PROCESS_DERIVED_BLOCKS = load_process_derived_blocks
_DEFAULT_LOAD_ASSET_DERIVED_BLOCKS = load_asset_derived_blocks
_CRITICAL_ENGINE_CLASS = CRITICALITY_CLASSES[3]


@dataclass(frozen=True)
class DepartmentRegisterCounts:
    process_count: int = 0
    critical_process_count: int = 0
    cif_process_count: int = 0
    asset_count: int = 0
    critical_asset_count: int = 0
    legacy_asset_count: int = 0


@dataclass(frozen=True)
class DepartmentIctRegisterMetrics:
    register_counts: DepartmentRegisterCounts
    process_accountability_gap_count: int = 0
    asset_accountability_gap_count: int = 0
    vendor_count: int = 0
    critical_vendor_count: int | None = None
    dora_vendor_count: int = 0
    significant_vendor_count: int = 0
    parameters: IctWorkbookParameterSet | None = None


async def _load_department_register_metrics(
    db: AsyncSession,
    *,
    department_id: int,
    current_user: User,
    include_vendors: bool,
) -> DepartmentIctRegisterMetrics:
    can_read_processes = has_permission(current_user, "processes", "read")
    can_read_assets = has_permission(current_user, "assets", "read")
    can_read_vendors = include_vendors and has_permission(current_user, "vendors", "read")
    can_derive_vendors = can_read_vendors and can_view_vendor_full_derivation(current_user)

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
        vendor_query = apply_vendor_visibility_scope(
            select(Vendor),
            current_user,
            department_id=department_id,
        ).where(Vendor.live())
        vendors = list((await db.execute(vendor_query)).scalars().unique().all())

    process_count = len(processes)
    asset_count = len(assets)
    vendor_count = len(vendors)
    process_accountability_gap_count = sum(1 for process in processes if process.process_owner_user_id is None)
    asset_accountability_gap_count = sum(
        1
        for asset in assets
        if asset.business_owner_user_id is None or asset.ict_owner_user_id is None
    )
    dora_vendor_count = sum(1 for vendor in vendors if vendor.dora_relevant)
    significant_vendor_count = sum(1 for vendor in vendors if vendor.is_significant_vendor)

    critical_process_count = 0
    cif_process_count = 0
    critical_asset_count = 0
    legacy_asset_count = 0
    critical_vendor_count: int | None = 0 if can_derive_vendors else None

    process_loader_patched = load_process_derived_blocks is not _DEFAULT_LOAD_PROCESS_DERIVED_BLOCKS
    asset_loader_patched = load_asset_derived_blocks is not _DEFAULT_LOAD_ASSET_DERIVED_BLOCKS

    graph_processes = [] if process_loader_patched else processes
    graph_assets = [] if asset_loader_patched else assets
    graph_vendors = vendors if can_derive_vendors else []

    parameters: IctWorkbookParameterSet | None = None
    if graph_processes or graph_assets or graph_vendors:
        parameters = await load_ict_workbook_parameter_set(db)
        shared_graph = await load_ict_register_graph(
            db,
            processes=graph_processes,
            assets=graph_assets,
            vendors=graph_vendors,
        )
        if graph_processes or graph_vendors:
            full_derivation = derive_ict_register(shared_graph, parameters)
            if graph_processes:
                critical_process_count = sum(
                    full_derivation.processes[process.id].criticality_class == _CRITICAL_ENGINE_CLASS
                    for process in graph_processes
                )
                cif_process_count = sum(
                    full_derivation.processes[process.id].cif == ANO for process in graph_processes
                )
            if graph_vendors:
                critical_vendor_count = sum(
                    full_derivation.vendors[vendor.id].tier == TIER_CRITICAL for vendor in graph_vendors
                )
        if graph_assets:
            asset_graph = await _viewer_filtered_asset_graph(
                db,
                graph=shared_graph,
                target_asset_ids={asset.id for asset in graph_assets},
                current_user=current_user,
            )
            asset_derivation = derive_ict_register(asset_graph, parameters)
            critical_asset_count = sum(
                asset_derivation.assets[asset.id].resulting_criticality == _CRITICAL_ENGINE_CLASS
                for asset in graph_assets
            )
            legacy_asset_count = sum(
                asset_derivation.assets[asset.id].legacy == ANO for asset in graph_assets
            )

    if process_loader_patched and processes:
        process_blocks = await load_process_derived_blocks(db, processes, current_user=current_user)
        critical_process_count = sum(block.criticality_class == "critical" for block in process_blocks.values())
        cif_process_count = sum(block.cif == "yes" for block in process_blocks.values())

    if asset_loader_patched and assets:
        asset_blocks = await load_asset_derived_blocks(db, assets, current_user=current_user)
        critical_asset_count = sum(block.resulting_criticality == "critical" for block in asset_blocks.values())
        legacy_asset_count = sum(block.legacy == "yes" for block in asset_blocks.values())

    return DepartmentIctRegisterMetrics(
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
        parameters=parameters,
    )


async def load_department_register_counts(
    db: AsyncSession, *, department_id: int, current_user: User
) -> DepartmentRegisterCounts:
    """Count the live, visible owning-department population without list DTOs.

    The register's criticality/CIF/legacy facets keep the department and live
    filters. Reuse its derivations, including viewer-filtered Asset inputs,
    rather than counting entered fields. Pending proposals affect list metadata,
    not these operational values; rowless creations are outside this population.
    Linked archived rows still follow the canonical derivation loader's rules.
    """
    metrics = await _load_department_register_metrics(
        db,
        department_id=department_id,
        current_user=current_user,
        include_vendors=False,
    )
    return metrics.register_counts


async def load_department_ict_register_metrics(
    db: AsyncSession, *, department_id: int, current_user: User
) -> DepartmentIctRegisterMetrics:
    """Share one ICT register graph load across department process, asset, and vendor metrics."""
    return await _load_department_register_metrics(
        db,
        department_id=department_id,
        current_user=current_user,
        include_vendors=True,
    )
