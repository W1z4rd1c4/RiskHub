"""RiskHub's typed task tools and safe model-visible responses."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.plugin_access import reauthentication_required

from .binding import Unavailable, contract
from .interactive import Invocation
from .reads import IDENTITY_ACTION, READ_HINTS, available_reads, check_limits, read, read_tools

IDENTITY = "riskhub_identity"
DESCRIBE = "riskhub_describe"


class ToolDenied(Exception):
    """Client-safe refusal with no record or field information."""


class ToolFailed(Exception):
    """The operation failed inside its isolated transaction."""


@dataclass(frozen=True)
class Result:
    operation: str
    data: dict
    outcome: str = "read"
    target: str | None = None


def descriptors() -> list[dict]:
    return [
        {
            "name": IDENTITY,
            "title": "My RiskHub account",
            "description": "Identify the linked account and its current access. Announce the lookup before calling.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": READ_HINTS,
        },
        {
            "name": DESCRIBE,
            "title": "RiskHub action inputs",
            "description": "Get the accepted fields and filters for an action before using a task tool.",
            "inputSchema": {
                "type": "object",
                "properties": {"operation": {"type": "string", "enum": sorted(available_reads())}},
                "required": ["operation"],
                "additionalProperties": False,
            },
            "annotations": READ_HINTS,
        },
        *read_tools(),
    ]


def _identity(context: Invocation) -> Result:
    check_limits(context, available_reads()[IDENTITY_ACTION])
    actor = context.actor
    grant = context.link.baseline
    return Result(
        IDENTITY_ACTION,
        {
            "name": actor.name,
            "email": actor.email,
            "role": actor.role.display_name,
            "department": actor.department.name if actor.department else None,
            "permissions": grant["permissions"],
            "restricted": grant["blocked"],
            "reauthenticate": reauthentication_required(actor, grant, context.policy.blocked),
            "profile": "native" if actor.local_enrollment_state else "entra",
            "source": "RiskHub",
        },
    )


async def call(db: AsyncSession, context: Invocation, name: str, arguments: dict) -> Result:
    try:
        if name == IDENTITY and not arguments:
            return _identity(context)
        if name == DESCRIBE and set(arguments) == {"operation"} and isinstance(arguments["operation"], str):
            operation = available_reads().get(arguments["operation"])
            if not operation:
                raise Unavailable
            check_limits(context, operation)
            return Result("tools.describe", {"action": operation.key, "parameters": contract(operation)["parameters"]})
        try:
            op, data = await read(db, context, name, arguments)
        except Unavailable:
            raise
        except Exception as exc:
            # The read savepoint was rolled back. Preserve the caller's replay
            # barrier and record a failure without reflecting internal details.
            raise ToolFailed from exc
        return Result(op.key, data)
    except Unavailable as exc:
        raise ToolDenied from exc
