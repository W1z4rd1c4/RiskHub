"""Plan, re-preview, authorize and commit bounded changes with durable receipts."""

from __future__ import annotations

import secrets
from dataclasses import replace
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.logging import get_audit_logger
from app.models import User
from app.models.plugin import PluginPlan, PluginReceipt
from app.services.transaction_boundary import commit_service_boundary

from . import installation, material, platform
from .authority import LinkDenied, current_actor, verify_actor_for_commit
from .binding import Unavailable, flush_deferred_invalidations
from .effects import evaluate, verify_visibility
from .interactive import Invocation
from .links import configured, event
from .reads import audit_target, available_reads, citations
from .steps import PlanInput, Step


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decision: Literal["presented", "confirm", "cancel"]
    proof: str = Field(pattern=r"^[a-f0-9]{64}$")


def _open(row: PluginPlan, context: Invocation) -> dict:
    if (
        row.connection_id != context.link.id
        or row.user_id != context.actor.id
        or row.surface != context.surface
        or row.authority != material.binding(context)
        or (coerce_utc(row.expires_at) or utc_now()) <= utc_now()
    ):
        raise Unavailable
    data = material.restore(context.settings, row.id, row.material)
    if row.fingerprint != material.digest([row.id, row.authority, data]):
        raise Unavailable
    return data


async def _load(
    db: AsyncSession, context: Invocation, identifier: str, *, lock: bool = True
) -> tuple[PluginPlan, dict]:
    stmt = select(PluginPlan).where(
        PluginPlan.id == identifier,
        PluginPlan.connection_id == context.link.id,
        PluginPlan.user_id == context.actor.id,
    )
    if lock:
        stmt = stmt.with_for_update()
    row = await db.scalar(stmt.execution_options(populate_existing=True))
    if not row:
        raise Unavailable
    return row, _open(row, context)


async def _recheck(db: AsyncSession, context: Invocation, actions: list[dict]) -> None:
    for action in actions:
        expected = await evaluate(db, context, Step.model_validate(action["input"]))
        if expected.seal() != action["seal"]:
            raise Unavailable


def _preview(row: PluginPlan, data: dict) -> dict:
    return {
        "plan_id": row.id,
        "fingerprint": row.fingerprint,
        "expires_at": (coerce_utc(row.expires_at) or utc_now()).isoformat(),
        "steps": [a["preview"] for a in data["actions"]],
        "confirmation_required": data["confirmation_required"],
    }


async def retain(
    db: AsyncSession, context: Invocation, data: dict, *, state: Literal["waiting", "download"]
) -> PluginPlan:
    identifier = str(uuid4())
    authority = material.binding(context)
    row = PluginPlan(
        id=identifier,
        connection_id=context.link.id,
        user_id=context.actor.id,
        surface=context.surface,
        authority=authority,
        fingerprint=material.digest([identifier, authority, data]),
        material=material.protect(context.settings, identifier, data),
        state=state,
        expires_at=utc_now() + material.LIFETIME,
    )
    db.add(row)
    await db.flush()
    return row


async def plan(db: AsyncSession, context: Invocation, arguments: dict) -> dict:
    try:
        request = PlanInput.model_validate(arguments)
    except ValidationError as exc:
        raise Unavailable from exc
    actions: list[dict] = []
    invalid: list[int] = []
    targets: set[str] = set()
    for position, step in enumerate(request.steps, start=1):
        try:
            if step.operation in installation.TERMINAL and len(request.steps) != 1:
                raise Unavailable
            if set(step.depends_on).intersection(invalid):
                raise Unavailable
            outcome = await evaluate(db, context, step)
            key = material.digest(outcome.target)
            if key in targets:
                raise Unavailable
            targets.add(key)
            actions.append(
                {
                    "input": step.model_dump(),
                    "preview": outcome.preview,
                    "target": outcome.target,
                    "seal": outcome.seal(),
                }
            )
        except Unavailable:
            invalid.append(position)
    if invalid:
        return {
            "state": "blocked",
            "not_attempted": list(range(1, len(request.steps) + 1)),
            "unavailable": invalid,
            "eligible": [i for i in range(1, len(request.steps) + 1) if i not in invalid],
            "next": "No changes made. Offer a new plan for the eligible steps and review it separately.",
        }
    data = {
        "actions": actions,
        "confirmation_required": len(actions) > 1 or any(a["preview"]["confirmation_required"] for a in actions),
    }
    if len(material.canonical(data)) > 512 * 1024:
        raise Unavailable
    row = await retain(db, context, data, state="waiting")
    identifier = row.id
    return {
        **_preview(row, data),
        "state": row.state,
        "review_url": f"{context.registration.issuer}/settings?tab=connections&review={identifier}",
        "next": "Show all effects. Use RiskHub review unless the host attests presentation and consent.",
    }


async def browser_context(
    db: AsyncSession,
    settings: Settings,
    user: User,
    identifier: UUID,
    *,
    state: Literal["waiting", "download"] = "waiting",
    lock: bool = True,
) -> tuple[Invocation, PluginPlan, dict]:
    policy, registration = await configured(db, settings, lock=lock)
    hint = await db.scalar(select(PluginPlan).where(PluginPlan.id == str(identifier), PluginPlan.user_id == user.id))
    if not hint:
        raise Unavailable
    actor, link = await current_actor(db, settings, policy, registration, hint.connection_id, lock=False)
    if actor.id != user.id:
        raise Unavailable
    context = Invocation(actor, link, hint.surface, registration, policy, "", settings)
    row, data = await _load(db, context, str(identifier), lock=lock)
    if row.state != state or (state == "download") != ("export" in data):
        raise Unavailable
    return context, row, data


async def browser_preview(db: AsyncSession, settings: Settings, user: User, identifier: UUID, bearer: str) -> dict:
    context, row, data = await browser_context(db, settings, user, identifier, lock=False)
    await _recheck(db, context, data["actions"])
    return {
        **_preview(row, data),
        "surface": context.surface,
        "account": user.name,
        "proof": material.browser_proof(settings, row, bearer),
    }


async def browser_decide(
    db: AsyncSession, settings: Settings, user: User, identifier: UUID, bearer: str, review: Review
) -> dict:
    context, row, data = await browser_context(db, settings, user, identifier)
    if not bearer or not secrets.compare_digest(review.proof, material.browser_proof(settings, row, bearer)):
        raise Unavailable
    if review.decision == "cancel":
        row.state = "cancelled"
        row.material = None
    else:
        if data["confirmation_required"] != (review.decision == "confirm"):
            raise Unavailable
        await _recheck(db, context, data["actions"])
        _open(row, context)
        row.presented_at = utc_now()
        if review.decision == "confirm":
            row.confirmed_at = row.presented_at
        row.state = "reviewed"
    event(db, "plan.review", review.decision, context.link, surface="web", target=row.id)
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
    await commit_service_boundary(db, boundary="plugin.trusted_review")
    return {"state": row.state}


async def _refresh(db: AsyncSession, context: Invocation, connection: str, generation: int) -> Invocation:
    policy, config = await configured(db, context.settings, lock=True)
    actor, link = await current_actor(db, context.settings, policy, config, connection, lock=False)
    if link.generation != generation or context.access_expires <= utc_now().timestamp():
        raise LinkDenied
    return replace(context, actor=actor, link=link, policy=policy, registration=config)


async def _status(db: AsyncSession, context: Invocation, row: PluginPlan, data: dict) -> dict:
    receipts = list(
        await db.scalars(select(PluginReceipt).where(PluginReceipt.plan_id == row.id).order_by(PluginReceipt.position))
    )
    steps = []
    for receipt in receipts:
        result = material.restore(context.settings, f"{row.id}/{receipt.position}", receipt.result)
        links = []
        targets = result.pop("targets", [data["actions"][receipt.position - 1]["target"]])
        for target in targets:
            visible = await verify_visibility(db, context, target)
            links.extend(citations(available_reads()[target["action"]], visible, context.registration.issuer))
        approval_id = result.get("approval_id")
        if approval_id and not any(item["action"] == "approvals.get_approval_request" for item in targets):
            approval = {"action": "approvals.get_approval_request", "parameters": {"approval_id": approval_id}}
            shown = await verify_visibility(db, context, approval)
            links.extend(
                citations(available_reads()["approvals.get_approval_request"], shown, context.registration.issuer)
            )
        steps.append({"step": receipt.position, "operation": receipt.operation, "citations": links, **result})
    remainder = list(range(len(receipts) + 1, len(data["actions"]) + 1))
    failed = remainder.pop(0) if row.state == "failed" and remainder else None
    return {"plan_id": row.id, "state": row.state, "steps": steps, "not_attempted": remainder, "failed_step": failed}


def _host_review(row: PluginPlan, context: Invocation, required: bool) -> None:
    if not context.host_allowed:
        raise Unavailable
    if row.state == "waiting":
        if context.presented != row.fingerprint or (required and context.confirmed != row.fingerprint):
            raise Unavailable
        row.presented_at = utc_now()
        if required:
            row.confirmed_at = row.presented_at
        row.state = "reviewed"
    if row.state not in ("reviewed", "running") or not row.presented_at or (required and not row.confirmed_at):
        raise Unavailable


async def execute(db: AsyncSession, context: Invocation, identifier: str, *, status_only: bool = False) -> dict:
    row, data = await _load(db, context, identifier, lock=not status_only)
    if "actions" not in data:
        raise Unavailable
    if status_only or row.state in {"complete", "stale", "stopped", "failed"}:
        return await _status(db, context, row, data)
    # The most restrictive deadline also applies to the actual savepoint
    # release. Rechecking an earlier step can consume the rest of the lifetime.
    deadline = int((coerce_utc(row.expires_at) or utc_now()).timestamp())
    context = replace(context, access_expires=min(context.access_expires, deadline))
    initial_state, initial_presented_at, initial_confirmed_at = (
        row.state,
        row.presented_at,
        row.confirmed_at,
    )
    _host_review(row, context, data["confirmation_required"])
    connection, generation = context.link.id, context.link.generation
    if row.state == "reviewed":
        try:
            await _recheck(db, context, data["actions"])
        except Unavailable:
            row.state = "stale"
            return await _status(db, context, row, data)
        row.state = "running"
        await db.flush()
    while row.state == "running":
        done = {
            r.position: r.outcome
            for r in await db.scalars(
                select(PluginReceipt).where(PluginReceipt.plan_id == row.id).order_by(PluginReceipt.position)
            )
        }
        position = len(done) + 1
        if position > len(data["actions"]):
            raise Unavailable
        action = data["actions"][position - 1]
        step = Step.model_validate(action["input"])
        if any(done.get(i) not in {"applied", "approved"} for i in step.depends_on):
            row.state = "stopped"
            break
        try:
            outcome = await evaluate(db, context, step, expected=action["seal"])
        except LinkDenied:
            if position == 1:
                row.state = initial_state
                row.presented_at = initial_presented_at
                row.confirmed_at = initial_confirmed_at
                await db.flush()
            raise
        except Unavailable:
            row.state = "stale"
            break
        except Exception:
            # The savepoint was rolled back and no subsequent step is eligible.
            row.state = "failed"
            break
        receipt = PluginReceipt(
            plan_id=identifier,
            position=position,
            operation=step.operation,
            outcome=outcome.result["outcome"],
            result=material.protect(context.settings, f"{identifier}/{position}", outcome.result),
        )
        db.add(receipt)
        action_event = event(
            db,
            step.operation,
            receipt.outcome,
            context.link,
            surface=context.surface,
            target=audit_target(outcome.target["parameters"]),
        )
        action_event.correlation = identifier
        row.state = "complete" if position == len(data["actions"]) else "running"
        async with platform.rotation(outcome.rotation, outcome.prior_rotation):
            await commit_service_boundary(db, boundary="plugin.commit_step")
        await flush_deferred_invalidations(outcome.invalidations)
        if step.operation in installation.TERMINAL:
            # This single-step plan changed the authority to which it was
            # bound. Return only the fact that its own commit succeeded.
            # Do not reopen the grant or read protected data after shutdown.
            return {
                "plan_id": identifier,
                "state": "complete",
                "failed_step": None,
                "not_attempted": [],
                "steps": [{"step": position, "operation": step.operation, "outcome": "applied", "citations": []}],
            }
        for verb, fields in outcome.audits:
            try:
                get_audit_logger().info(verb, **fields, source=context.surface, plan=identifier, step=position)
            except Exception:
                # The durable business audit has already committed. A failed
                # external log sink must never replay the business effect.
                event(db, "plan.audit_forward", "failed", context.link, surface=context.surface, target=identifier)
        context = await _refresh(db, context, connection, generation)
        row, data = await _load(db, context, identifier)
    return await _status(db, context, row, data)
