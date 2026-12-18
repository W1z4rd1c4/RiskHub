from sqlalchemy import String, and_, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.approval_request import ApprovalRequest, ApprovalResourceType, ApprovalStatus
from app.models.asset import Asset
from app.models.control import Control
from app.models.governed_mutation import GovernedMutationProposal
from app.models.key_risk_indicator import KeyRiskIndicator
from app.models.process import Process
from app.models.risk import Risk
from app.models.user import User
from app.models.vendor import Vendor


def _pending_status_clause(db: AsyncSession):
    bind = getattr(db, "bind", None)
    dialect_name = getattr(getattr(bind, "dialect", None), "name", None)
    if dialect_name == "postgresql":
        return ApprovalRequest.status.in_(
            (
                ApprovalStatus.PENDING,
                ApprovalStatus.PENDING_PRIVILEGED,
                cast(literal("pending_privileged"), ApprovalRequest.status.type),
            )
        )
    return ApprovalRequest.status.in_(
        (ApprovalStatus.PENDING, ApprovalStatus.PENDING_PRIVILEGED)
    )


def _create_proposal_department_clause(
    *,
    dept_field: str,
    requester,
    department_id_strings: list[str],
):
    target_department = func.coalesce(
        GovernedMutationProposal.proposed_changes[("after", dept_field)].as_string(),
        ApprovalRequest.pending_changes[(dept_field, "new")].as_string(),
        cast(requester.department_id, String),
    )
    return and_(
        ApprovalRequest.resource_id.is_(None),
        target_department.in_(department_id_strings),
    )


async def count_pending_approvals(db: AsyncSession, department_ids: list[int] | None) -> int:
    pending_status = _pending_status_clause(db)

    if department_ids is None:
        return await db.scalar(select(func.count(ApprovalRequest.id)).where(pending_status)) or 0
    if not department_ids:
        return 0

    department_id_strings = [str(dept_id) for dept_id in department_ids]
    kri_risk = aliased(Risk)
    requester = aliased(User)
    stmt = (
        select(func.count(ApprovalRequest.id))
        .select_from(ApprovalRequest)
        .outerjoin(
            Risk,
            and_(
                ApprovalRequest.resource_type == ApprovalResourceType.RISK,
                ApprovalRequest.resource_id == Risk.id,
            ),
        )
        .outerjoin(
            Control,
            and_(
                ApprovalRequest.resource_type == ApprovalResourceType.CONTROL,
                ApprovalRequest.resource_id == Control.id,
            ),
        )
        .outerjoin(
            KeyRiskIndicator,
            and_(
                ApprovalRequest.resource_type == ApprovalResourceType.KRI,
                ApprovalRequest.resource_id == KeyRiskIndicator.id,
            ),
        )
        .outerjoin(kri_risk, KeyRiskIndicator.risk_id == kri_risk.id)
        .outerjoin(
            Process,
            and_(
                ApprovalRequest.resource_type == ApprovalResourceType.PROCESS,
                ApprovalRequest.resource_id == Process.id,
            ),
        )
        .outerjoin(
            Asset,
            and_(
                ApprovalRequest.resource_type == ApprovalResourceType.ASSET,
                ApprovalRequest.resource_id == Asset.id,
            ),
        )
        .outerjoin(
            Vendor,
            and_(
                ApprovalRequest.resource_type == ApprovalResourceType.VENDOR,
                ApprovalRequest.resource_id == Vendor.id,
            ),
        )
        .outerjoin(
            GovernedMutationProposal,
            GovernedMutationProposal.approval_request_id == ApprovalRequest.id,
        )
        .outerjoin(requester, ApprovalRequest.requested_by_id == requester.id)
        .where(
            pending_status,
            or_(
                and_(
                    ApprovalRequest.resource_type == ApprovalResourceType.RISK,
                    Risk.department_id.in_(department_ids),
                ),
                and_(
                    ApprovalRequest.resource_type == ApprovalResourceType.CONTROL,
                    Control.department_id.in_(department_ids),
                ),
                and_(
                    ApprovalRequest.resource_type == ApprovalResourceType.KRI,
                    kri_risk.department_id.in_(department_ids),
                ),
                and_(
                    ApprovalRequest.resource_type == ApprovalResourceType.PROCESS,
                    or_(
                        Process.owning_department_id.in_(department_ids),
                        _create_proposal_department_clause(
                            dept_field="owning_department_id",
                            requester=requester,
                            department_id_strings=department_id_strings,
                        ),
                    ),
                ),
                and_(
                    ApprovalRequest.resource_type == ApprovalResourceType.ASSET,
                    or_(
                        Asset.owning_department_id.in_(department_ids),
                        _create_proposal_department_clause(
                            dept_field="owning_department_id",
                            requester=requester,
                            department_id_strings=department_id_strings,
                        ),
                    ),
                ),
                and_(
                    ApprovalRequest.resource_type == ApprovalResourceType.VENDOR,
                    or_(
                        Vendor.department_id.in_(department_ids),
                        _create_proposal_department_clause(
                            dept_field="department_id",
                            requester=requester,
                            department_id_strings=department_id_strings,
                        ),
                    ),
                ),
                ApprovalRequest.resource_type == ApprovalResourceType.THREAT,
            ),
        )
    )
    return await db.scalar(stmt) or 0
