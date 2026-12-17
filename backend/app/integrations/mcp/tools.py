"""RiskHub's typed task tools and safe model-visible responses."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import get_effective_permissions

from .interactive import Invocation

IDENTITY = "riskhub_identity"


class ToolDenied(Exception):
    """Client-safe refusal with no record or field information."""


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
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "openWorldHint": False,
                "idempotentHint": True,
            },
        }
    ]


async def call(db: AsyncSession, context: Invocation, name: str, arguments: dict) -> Result:
    if name != IDENTITY or arguments or "auth.get_current_user_info" in context.policy.blocked:
        raise ToolDenied
    actor = context.actor
    return Result(
        "auth.get_current_user_info",
        {
            "name": actor.name,
            "email": actor.email,
            "role": actor.role.display_name,
            "department": actor.department.name if actor.department else None,
            "permissions": sorted(set(get_effective_permissions(actor)) & set(context.link.baseline["permissions"])),
            "profile": "native" if actor.local_enrollment_state else "entra",
            "source": "RiskHub",
        },
    )
