from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval_request import ApprovalRequest, ApprovalResourceType, ApprovalStatus
from app.models.asset import Asset
from app.models.control import Control
from app.models.governed_mutation import GovernedMutationProposal
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.process import Process
from app.models.risk import Risk
from app.models.vendor import Vendor


async def count_pending_approvals(db: AsyncSession, department_ids: list[int] | None) -> int:
    pending_status_values = [ApprovalStatus.PENDING.value, ApprovalStatus.PENDING_PRIVILEGED.value]
    pending_approval_conditions = [cast(ApprovalRequest.status, String).in_(pending_status_values)]

    if department_ids is None:
        return await db.scalar(select(func.count(ApprovalRequest.id)).where(*pending_approval_conditions)) or 0
    if not department_ids:
        return 0

    pending_risks = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(
            Risk,
            (ApprovalRequest.resource_type == ApprovalResourceType.RISK) & (ApprovalRequest.resource_id == Risk.id),
        )
        .where(*pending_approval_conditions, Risk.department_id.in_(department_ids))
    )
    pending_controls = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(
            Control,
            (ApprovalRequest.resource_type == ApprovalResourceType.CONTROL)
            & (ApprovalRequest.resource_id == Control.id),
        )
        .where(*pending_approval_conditions, Control.department_id.in_(department_ids))
    )
    pending_kris = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(
            KeyRiskIndicator,
            (ApprovalRequest.resource_type == ApprovalResourceType.KRI)
            & (ApprovalRequest.resource_id == KeyRiskIndicator.id),
        )
        .join(Risk, KeyRiskIndicator.risk_id == Risk.id)
        .where(*pending_approval_conditions, Risk.department_id.in_(department_ids))
    )
    pending_processes = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(
            Process,
            (ApprovalRequest.resource_type == ApprovalResourceType.PROCESS)
            & (ApprovalRequest.resource_id == Process.id),
        )
        .where(*pending_approval_conditions, Process.owning_department_id.in_(department_ids))
    )
    pending_assets = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(
            Asset,
            (ApprovalRequest.resource_type == ApprovalResourceType.ASSET)
            & (ApprovalRequest.resource_id == Asset.id),
        )
        .where(*pending_approval_conditions, Asset.owning_department_id.in_(department_ids))
    )
    pending_vendors = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(
            Vendor,
            (ApprovalRequest.resource_type == ApprovalResourceType.VENDOR)
            & (ApprovalRequest.resource_id == Vendor.id),
        )
        .where(*pending_approval_conditions, Vendor.department_id.in_(department_ids))
    )
    pending_rowless_process_creates = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(GovernedMutationProposal, GovernedMutationProposal.approval_request_id == ApprovalRequest.id)
        .where(
            *pending_approval_conditions,
            ApprovalRequest.resource_type == ApprovalResourceType.PROCESS,
            ApprovalRequest.resource_id.is_(None),
            GovernedMutationProposal.proposed_changes["after"]["owning_department_id"]
            .as_integer()
            .in_(department_ids),
        )
    )
    pending_rowless_asset_creates = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(GovernedMutationProposal, GovernedMutationProposal.approval_request_id == ApprovalRequest.id)
        .where(
            *pending_approval_conditions,
            ApprovalRequest.resource_type == ApprovalResourceType.ASSET,
            ApprovalRequest.resource_id.is_(None),
            GovernedMutationProposal.proposed_changes["after"]["owning_department_id"]
            .as_integer()
            .in_(department_ids),
        )
    )
    pending_rowless_vendor_creates = await db.scalar(
        select(func.count(ApprovalRequest.id))
        .join(GovernedMutationProposal, GovernedMutationProposal.approval_request_id == ApprovalRequest.id)
        .where(
            *pending_approval_conditions,
            ApprovalRequest.resource_type == ApprovalResourceType.VENDOR,
            ApprovalRequest.resource_id.is_(None),
            GovernedMutationProposal.proposed_changes["after"]["department_id"]
            .as_integer()
            .in_(department_ids),
        )
    )

    return (
        (pending_risks or 0)
        + (pending_controls or 0)
        + (pending_kris or 0)
        + (pending_processes or 0)
        + (pending_assets or 0)
        + (pending_vendors or 0)
        + (pending_rowless_process_creates or 0)
        + (pending_rowless_asset_creates or 0)
        + (pending_rowless_vendor_creates or 0)
    )
