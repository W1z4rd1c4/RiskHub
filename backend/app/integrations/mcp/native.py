"""Authenticated native account administration, never credential enrollment or exchange."""

from __future__ import annotations

from dataclasses import replace

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthorizationError
from app.services._local_auth.common import NativeContext, build_context
from app.services._local_auth.keys import unavailable
from app.services._local_auth.limiter import NativeRateLimiter

SEND = {"users.invite", "users.resend", "users.request_reset"}
LIFECYCLE = SEND | {"users.cancel"}
READS = {"users.status", "auth.account_security"}


def attach(db: AsyncSession, request: Request) -> None:
    """Capture only shared server dependencies, never the incoming browser session."""
    db.info["linked_runtime"] = {
        "redis": getattr(request.app.state, "redis", None),
        "started": getattr(request.app.state, "process_started_at", None),
    }


class Estimate(NativeRateLimiter):
    """Preview must not spend an invitation/reset attempt or send a credential."""

    async def count(self, scope: str, identifier: str, seconds: int) -> tuple[int, int]:
        try:
            used = await self.redis.get(self.key(scope, identifier))
            return int(used or 0) + 1, seconds
        except Exception:
            raise unavailable() from None


async def context(request: Request) -> NativeContext:
    # Called only by the isolated, unmounted router. The ordinary browser
    # adapters keep their Origin, CSRF, challenge and recent-proof checks.
    binding = request.state.binding
    if binding.operation.key not in LIFECYCLE | READS:
        raise AuthorizationError("Use the trusted account screen")
    runtime = binding.db.info.get("linked_runtime") or {}
    ctx = await build_context(
        binding.db, settings=binding.settings, redis=runtime.get("redis"), source=f"linked:{binding.actor.id}"
    )
    if not binding.db.info.get("linked_release"):
        return replace(ctx, limiter=Estimate(ctx.limiter.redis, ctx.installation_id))
    return ctx
