"""Pydantic schemas for risk questionnaires."""

import json
from enum import Enum

from pydantic import BaseModel, Field, field_validator

from app.core.datetime_utils import UtcAwareDatetime

MAX_QUESTIONNAIRE_ANSWER_KEYS = 200
MAX_QUESTIONNAIRE_ANSWER_DEPTH = 6
MAX_QUESTIONNAIRE_ANSWERS_BYTES = 256 * 1024


def validate_questionnaire_answers_payload(answers: dict[str, object]) -> dict[str, object]:
    """Enforce key-count, nesting-depth, and serialized-size limits on questionnaire answers."""
    if len(answers) > MAX_QUESTIONNAIRE_ANSWER_KEYS:
        raise ValueError(f"answers must contain at most {MAX_QUESTIONNAIRE_ANSWER_KEYS} keys")

    stack: list[tuple[object, int]] = [(answers, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > MAX_QUESTIONNAIRE_ANSWER_DEPTH:
            raise ValueError(f"answers nesting depth must not exceed {MAX_QUESTIONNAIRE_ANSWER_DEPTH}")
        if isinstance(current, dict):
            for value in current.values():
                if isinstance(value, (dict, list)):
                    stack.append((value, depth + 1))
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))

    try:
        encoded = json.dumps(
            answers,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("answers must be JSON-serializable") from exc

    if len(encoded) > MAX_QUESTIONNAIRE_ANSWERS_BYTES:
        raise ValueError(f"answers payload must not exceed {MAX_QUESTIONNAIRE_ANSWERS_BYTES} bytes")

    return answers


class RiskQuestionnaireStatusEnum(str, Enum):
    sent = "sent"
    in_progress = "in_progress"
    submitted = "submitted"


class RiskQuestionnaireCapabilitiesRead(BaseModel):
    can_open: bool = False
    can_save_draft: bool = False
    can_submit: bool = False
    can_request_clarification: bool = False
    can_respond_to_clarifications: bool = False


class RiskQuestionnaireListItemRead(BaseModel):
    id: int
    risk_id: int
    risk_name: str | None = None
    assigned_to_user_id: int
    sent_by_user_id: int
    status: RiskQuestionnaireStatusEnum
    template_key: str
    template_version: str
    sent_at: UtcAwareDatetime
    due_at: UtcAwareDatetime
    submitted_at: UtcAwareDatetime | None = None
    submitted_by_user_id: int | None = None

    assigned_to_user_name: str | None = None
    sent_by_user_name: str | None = None
    submitted_by_user_name: str | None = None
    capabilities: RiskQuestionnaireCapabilitiesRead | None = None

    model_config = {"from_attributes": True}


class RiskQuestionnairePreviousSubmissionRead(BaseModel):
    id: int
    submitted_at: UtcAwareDatetime
    template_version: str
    answers: dict[str, object] | None = None


class RiskQuestionnaireRead(RiskQuestionnaireListItemRead):
    answers: dict[str, object] | None = None
    previous_submission: RiskQuestionnairePreviousSubmissionRead | None = None


class RiskQuestionnaireDraftUpdate(BaseModel):
    answers: dict[str, object]

    @field_validator("answers")
    @classmethod
    def _validate_answers(cls, value: dict[str, object]) -> dict[str, object]:
        return validate_questionnaire_answers_payload(value)


class RiskQuestionnaireSubmit(BaseModel):
    answers: dict[str, object]

    @field_validator("answers")
    @classmethod
    def _validate_answers(cls, value: dict[str, object]) -> dict[str, object]:
        return validate_questionnaire_answers_payload(value)


class RiskQuestionnaireClarificationCreate(BaseModel):
    section_key: str = Field(..., min_length=1, max_length=200)
    request_message: str
    question_keys: list[str] | None = Field(default=None, max_length=200)


class RiskQuestionnaireClarificationRespond(BaseModel):
    response_message: str


class RiskQuestionnaireClarificationRead(BaseModel):
    id: int
    questionnaire_id: int
    section_key: str
    question_keys: list[str] | None = None

    request_message: str
    requested_by_user_id: int
    requested_by_user_name: str | None = None
    requested_at: UtcAwareDatetime

    response_message: str | None = None
    responded_by_user_id: int | None = None
    responded_by_user_name: str | None = None
    responded_at: UtcAwareDatetime | None = None

    model_config = {"from_attributes": True}
