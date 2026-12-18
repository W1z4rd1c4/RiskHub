from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import can_read_risk_id
from app.models import Risk, RiskQuestionnaire, User
from app.models.risk_questionnaire import RiskQuestionnaireStatus
from app.models.role import RoleType

from .validation import OPEN_QUESTIONNAIRE_STATUSES


def _role_name(user: User) -> str | None:
    return getattr(getattr(user, "role", None), "name", None)


def can_send_questionnaire(current_user: User, risk: Risk | None = None) -> bool:
    if _role_name(current_user) not in {RoleType.RISK_MANAGER, RoleType.CRO}:
        return False
    if risk is not None:
        if risk.is_archived or risk.owner_id is None:
            return False
        if risk.owner is not None and not risk.owner.is_active:
            return False
    return True


async def can_read_questionnaire(db: AsyncSession, current_user: User, questionnaire: RiskQuestionnaire) -> bool:
    return await can_read_risk_id(db, current_user, questionnaire.risk_id)


def is_questionnaire_actor(current_user: User, questionnaire: RiskQuestionnaire) -> bool:
    risk = questionnaire.risk
    if risk is not None:
        if risk.owner_id == current_user.id:
            return True
        return (
            _role_name(current_user) == RoleType.DEPARTMENT_HEAD
            and current_user.department_id is not None
            and current_user.department_id == risk.department_id
        )
    return questionnaire.assigned_to_user_id == current_user.id


def can_act_on_questionnaire(current_user: User, questionnaire: RiskQuestionnaire) -> bool:
    risk = questionnaire.risk
    if risk is not None and risk.is_archived:
        return False
    return is_questionnaire_actor(current_user, questionnaire)


async def can_request_questionnaire_clarification(
    db: AsyncSession, current_user: User, questionnaire: RiskQuestionnaire
) -> bool:
    if questionnaire.risk is not None and questionnaire.risk.is_archived:
        return False
    return can_send_questionnaire(current_user) and await can_read_questionnaire(db, current_user, questionnaire)


async def questionnaire_capabilities(
    db: AsyncSession,
    current_user: User,
    questionnaire: RiskQuestionnaire,
    *,
    can_read_override: bool | None = None,
) -> dict[str, bool]:
    can_read = (
        can_read_override
        if can_read_override is not None
        else await can_read_questionnaire(db, current_user, questionnaire)
    )
    is_archived_risk = bool(questionnaire.risk is not None and questionnaire.risk.is_archived)
    can_act = can_read and not is_archived_risk and can_act_on_questionnaire(current_user, questionnaire)
    is_open = questionnaire.status in OPEN_QUESTIONNAIRE_STATUSES
    can_request_clarification = can_read and not is_archived_risk and can_send_questionnaire(current_user)
    return {
        "can_open": can_act and questionnaire.status == RiskQuestionnaireStatus.sent,
        "can_save_draft": can_act and is_open,
        "can_submit": can_act and is_open,
        "can_request_clarification": (
            can_request_clarification and questionnaire.status == RiskQuestionnaireStatus.submitted
        ),
        "can_respond_to_clarifications": can_act,
    }
