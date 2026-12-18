"""One private download of a native RiskHub export, re-authorized at collection."""

from __future__ import annotations

import secrets
from functools import cache
from tempfile import SpooledTemporaryFile
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.permissions import has_permission
from app.models import User
from app.services.transaction_boundary import commit_service_transaction

from . import material, plans
from .authority import verify_actor_for_commit
from .binding import Bound, Unavailable, dispatch, isolated_unit
from .catalog import Operation, operations
from .effects import subject
from .interactive import Invocation
from .links import event
from .reads import check_limits
from .usage import reserve
from .web import NO_STORE

NAME = "riskhub_prepare_download"


class Collection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    proof: str = Field(pattern=r"^[a-f0-9]{64}$")


@cache
def actions() -> dict[str, Operation]:
    return {op.key: op for op in operations() if op.mode == "export" and op.ticket == "389"}


def descriptor() -> dict:
    return {
        "name": NAME,
        "title": "Prepare a RiskHub download",
        "description": (
            "Request one native CSV. Use riskhub_describe for exact filters. "
            "Only the same person can collect it in RiskHub. No forwarding or external delivery."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": sorted(actions())},
                "parameters": {"type": "object", "description": "Named report criteria and filters."},
            },
            "required": ["operation"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
            "idempotentHint": False,
        },
    }


def authorized(context: Invocation, key: str) -> Operation:
    op = actions().get(key)
    if not op:
        raise Unavailable
    check_limits(context, op)
    blocked = set(context.policy.blocked) | set(context.link.baseline.get("blocked", ()))
    if op.action == "export_kris" and "module:risks" in blocked:
        raise Unavailable
    if "module:reports" in blocked:
        raise Unavailable
    if op.action == "download_summary_export" and blocked.intersection(
        {"module:risks", "module:vendors", "module:controls", "module:dashboard"}
    ):
        raise Unavailable
    if op.action == "download_audit_trail_export" and blocked.intersection(
        {"module:controls", "module:executions", "module:risks"}
    ):
        raise Unavailable
    # Register and report URLs must not substitute for each other when a
    # specific export or either of its source modules has been disabled.
    family = "vendors" if op.module == "vendor_reports" else op.action.removeprefix("export_")
    for route in (family + ".export_" + family, "reports.export_" + family):
        if route in actions():
            check_limits(context, actions()[route])
    return op


async def render(
    db: AsyncSession,
    context: Invocation,
    op: Operation,
    params: dict,
    output: SpooledTemporaryFile[bytes] | None = None,
) -> str:
    async with isolated_unit(db) as reader:
        actor = await subject(reader, context)
        # Some unified report URLs require only reports:read at the route
        # level. A named register export must also have its own source right.
        source = None
        if op.action.startswith("export_"):
            source = op.action.removeprefix("export_")
            if source == "kris":
                source = "risks"
        elif op.module == "vendor_reports":
            source = "vendors"
        elif op.action == "download_audit_trail_export":
            source = "controls"
        if not has_permission(actor, "reports", "read") or (source and not has_permission(actor, source, "read")):
            raise Unavailable
        result = await dispatch(Bound(op, actor, reader, context.settings), params, download=output)
    if not result.filename:
        raise Unavailable
    return result.filename


async def prepare(db: AsyncSession, context: Invocation, arguments: dict) -> tuple[Operation, dict]:
    params = arguments.get("parameters", {})
    key = arguments.get("operation")
    if set(arguments) - {"operation", "parameters"} or not isinstance(key, str) or not isinstance(params, dict):
        raise Unavailable
    op = authorized(context, key)
    await reserve(db, context, "reports")
    filename = await render(db, context, op, params)
    if utc_now().timestamp() >= context.access_expires:
        raise Unavailable
    row = await plans.retain(db, context, {"export": key, "parameters": params, "filename": filename}, state="download")
    return op, {
        "filename": filename,
        "source": "RiskHub",
        "download_id": row.id,
        "url": context.registration.issuer + "/settings?tab=connections&download=" + row.id,
        "expires_at": row.expires_at.isoformat(),
        "external_delivery": False,
        "handling": "Personal download only. RiskHub checks current access and generates a fresh file on collection.",
    }


async def inspect(db: AsyncSession, settings: Settings, user: User, identifier: UUID, bearer: str) -> dict:
    context, row, data = await plans.browser_context(db, settings, user, identifier, state="download")
    authorized(context, data["export"])
    return {
        "download_id": row.id,
        "account": user.name,
        "filename": data["filename"],
        "surface": row.surface,
        "expires_at": (coerce_utc(row.expires_at) or utc_now()).isoformat(),
        "proof": material.browser_proof(settings, row, bearer),
    }


async def collect(
    db: AsyncSession, settings: Settings, user: User, identifier: UUID, bearer: str, body: Collection
) -> StreamingResponse:
    context, row, data = await plans.browser_context(db, settings, user, identifier, state="download")
    if not secrets.compare_digest(material.browser_proof(settings, row, bearer), body.proof):
        raise Unavailable
    op = authorized(context, data["export"])
    # Avoid exposing partial content when report generation or permission
    # checks fail. Large native files spill to a private, unlinked file.
    output = SpooledTemporaryFile(max_size=2 * 1024 * 1024, mode="w+b")
    try:
        filename = await render(db, context, op, data["parameters"], output)
        if filename != data["filename"] or (coerce_utc(row.expires_at) or utc_now()) <= utc_now():
            raise Unavailable
        output.seek(0)
        row.state = "downloaded"
        row.material = None
        event(db, op.key, "downloaded", context.link, surface="web", target=row.id)
        await verify_actor_for_commit(
            db,
            settings=settings,
            policy=context.policy,
            registration=context.registration,
            user_id=context.actor.id,
            connection_id=context.link.id,
            generation=context.link.generation,
            expected_baseline=context.link.baseline,
        )
        await commit_service_transaction(db)
        return StreamingResponse(
            iter(lambda: output.read(65536), b""),
            media_type="text/csv; charset=utf-8",
            headers={**NO_STORE, "Content-Disposition": f'attachment; filename="{filename}"'},
            background=BackgroundTask(output.close),
        )
    except BaseException:
        output.close()
        raise
