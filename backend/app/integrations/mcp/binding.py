"""A closed set of typed actions bound to the exact web routes and dependency trees.

The web application's own dependency table is never modified. The private router
is stateless. Identity and database state travel only in the in-process ASGI scope.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache
from tempfile import SpooledTemporaryFile
from typing import Any, Literal, cast
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from starlette.types import Message, Scope

from app.api import deps
from app.core.config import Settings, get_settings
from app.core.exceptions import DomainError, domain_error_handler
from app.db.base import Base
from app.db.session import get_db
from app.models import User
from app.services.transaction_boundary import defer_service_boundary_commits

from .catalog import Operation

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DeferredInvalidation = tuple[
    Literal["config_cache", "shell_summary_user", "shell_summary_all", "orphan_overview"],
    int | None,
]


@asynccontextmanager
async def isolated_unit(db: AsyncSession, *, release: bool = False) -> AsyncIterator[AsyncSession]:
    """Keep control of rollback even for legacy services that commit their own session.

    The inner session owns only its own savepoints. An independent enclosing
    savepoint belongs to this adapter. On preview, read or any exception every
    inner commit is rolled back. On success the outer request transaction still
    owns both the effect and receipt.
    """
    connection = await db.connection()
    async with connection.begin_nested() as boundary:
        async with AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False
        ) as unit:
            unit.info["deferred_audits"] = []
            unit.info["deferred_invalidations"] = []
            unit.info["linked_runtime"] = db.info.get("linked_runtime")
            unit.info["linked_release"] = release
            unit.info["isolated_config"] = True
            try:
                yield unit
            except (IntegrityError, DataError) as exc:
                # A web schema may accept a value which a storage constraint
                # refuses. Never disclose a constraint name, statement or row.
                raise Unavailable from exc
        if not release:
            await boundary.rollback()


class Unavailable(Exception):
    """No web payload can be disclosed for this operation."""


async def read_row(
    db: AsyncSession,
    model: type[Base],
    identifier: int,
    *,
    lock: bool = False,
    **relations: int,
) -> dict:
    table = model.__table__
    query = select(table).where(table.c.id == identifier)
    for field, value in relations.items():
        query = query.where(table.c[field] == value)
    if lock:
        query = query.with_for_update()
    row = (await db.execute(query)).mappings().one_or_none()
    if not row:
        raise Unavailable
    return jsonable_encoder(dict(row))


async def flush_deferred_invalidations(tokens: Iterable[DeferredInvalidation]) -> None:
    """Execute cache invalidations collected inside an isolated savepoint strictly after commit."""
    items = tuple(tokens)
    if not items:
        return
    invalidate_config = False
    clear_all_shell = False
    shell_users: set[int] = set()
    clear_orphan_overview = False
    for kind, target_id in items:
        if kind == "config_cache":
            invalidate_config = True
        elif kind == "shell_summary_all":
            clear_all_shell = True
        elif kind == "shell_summary_user" and target_id is not None:
            shell_users.add(target_id)
        elif kind == "orphan_overview":
            clear_orphan_overview = True
    if invalidate_config:
        from app.models.global_config import invalidate_config_cache

        await invalidate_config_cache()
    if clear_orphan_overview:
        from app.api.v1.endpoints.orphaned_items import ORPHAN_OVERVIEW_CACHE

        ORPHAN_OVERVIEW_CACHE.clear()
    if clear_all_shell:
        from app.api.v1.endpoints.users.summary import invalidate_all_shell_summaries

        invalidate_all_shell_summaries()
    elif shell_users:
        from app.api.v1.endpoints.users.summary import invalidate_shell_summary_for_user

        for user_id in sorted(shell_users):
            invalidate_shell_summary_for_user(user_id)


@dataclass(frozen=True)
class Bound:
    operation: Operation
    actor: User
    db: AsyncSession
    settings: Settings


@dataclass(frozen=True)
class WebResult:
    status: int
    payload: Any
    media_type: str
    filename: str | None = None


async def _check_route(request: Request) -> None:
    op = request.state.binding.operation
    if (
        request.scope["endpoint"] is not endpoint(op).endpoint
        or request.method != op.method
        or request.scope["route"] is not endpoint(op)
    ):
        raise HTTPException(404)


async def _user(request: Request) -> User:
    return request.state.binding.actor


async def _db(request: Request) -> AsyncSession:
    return request.state.binding.db


async def _settings(request: Request) -> Settings:
    return request.state.binding.settings


async def _domain(request: Request, exc: Exception) -> Response:
    return await domain_error_handler(request, cast(DomainError, exc))


@cache
def router() -> FastAPI:
    from app.api.v1.endpoints.auth._local_transport import native_context, native_read_context
    from app.api.v1.router import api_router

    from . import native

    isolated = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    isolated.add_exception_handler(DomainError, _domain)
    isolated.dependency_overrides.update(
        {
            deps.get_current_user: _user,
            deps.get_current_user_optional: _user,
            get_db: _db,
            get_settings: _settings,
            native_context: native.context,
            native_read_context: native.context,
        }
    )
    isolated.include_router(api_router, dependencies=[Depends(_check_route)])
    return isolated


@cache
def endpoint(op: Operation) -> APIRoute:
    for route in iter_route_contexts(router().routes):
        original = route.original_route
        if not isinstance(original, APIRoute) or op.path != route.path or op.method not in (route.methods or ()):
            continue
        if original.name != op.action and (op.key, original.name) != ("kris.replace_kri", "update_kri"):
            break
        return original
    raise Unavailable


def inline_schema(schema: Any, seen: tuple[str, ...] = ()) -> Any:
    """Resolve local OpenAPI references for portable, bounded tool schemas."""
    if isinstance(schema, list):
        return [inline_schema(item, seen) for item in schema]
    if not isinstance(schema, dict):
        return schema
    ref = schema.get("$ref")
    if isinstance(ref, str):
        name = ref.removeprefix("#/components/schemas/")
        if name == ref or name in seen or len(seen) >= 12:
            raise Unavailable
        model = router().openapi()["components"]["schemas"][name]
        return inline_schema({**model, **{k: v for k, v in schema.items() if k != "$ref"}}, (*seen, name))
    return {k: inline_schema(v, seen) for k, v in schema.items()}


@cache
def contract(op: Operation) -> dict:
    if op.mode in {"handoff", "internal"}:
        raise Unavailable
    endpoint(op)
    item = router().openapi()["paths"][op.path][op.method.lower()]
    return {
        "parameters": {
            param["name"]: inline_schema(param)
            for param in item.get("parameters", [])
            if param["in"] in {"path", "query"}
        },
        "body": item.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema"),
        "required_body": item.get("requestBody", {}).get("required", False),
    }


def _parameter_type(value: Any, schema: dict) -> bool:
    if "anyOf" in schema:
        return any(_parameter_type(value, s) for s in schema["anyOf"])
    if "enum" in schema and value not in schema["enum"]:
        return False
    kind = schema.get("type")
    if kind == "array":
        return (
            isinstance(value, list)
            and 0 < len(value) <= 500
            and all(_parameter_type(v, schema["items"]) for v in value)
        )
    if kind == "integer":
        return type(value) is int and -(2**31) <= value < 2**31
    if kind == "number":
        return type(value) in (float, int)
    if kind == "boolean":
        return type(value) is bool
    return kind != "null" and isinstance(value, str) and len(value) <= 8192 and "\x00" not in value


def location(op: Operation, inputs: dict) -> tuple[str, bytes]:
    fields = contract(op)["parameters"]
    if inputs.keys() - fields.keys():
        raise Unavailable
    path = op.path
    query: dict[str, Any] = {}
    for name, field in fields.items():
        if name not in inputs:
            if field.get("required"):
                raise Unavailable
            continue
        value = inputs[name]
        if not _parameter_type(value, field["schema"]):
            raise Unavailable
        if field["in"] == "path":
            if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,255}", str(value)):
                raise Unavailable
            path = path.replace("{" + name + "}", str(value))
        else:
            query[name] = value
    encoded = urlencode(query, doseq=True).encode("ascii")
    if "{" in path or len(encoded) > 16384:
        raise Unavailable
    return path, encoded


async def dispatch(
    binding: Bound,
    inputs: dict,
    body: Any = None,
    *,
    language: str = "en",
    download: SpooledTemporaryFile[bytes] | None = None,
) -> WebResult:
    """Invoke only the reviewed operation. Never forward browser, host or chat credentials."""
    op = binding.operation
    path, query = location(op, inputs)
    if language not in ("en", "cs"):
        raise Unavailable
    if (body is not None and not contract(op)["body"]) or (body is None and contract(op)["required_body"]):
        raise Unavailable
    content = b"" if body is None else json.dumps(body, allow_nan=False).encode()
    headers = [
        (b"host", b"riskhub.invalid"),
        (b"accept-language", language.encode("ascii")),
        (b"content-length", str(len(content)).encode("ascii")),
    ]
    if content:
        headers.append((b"content-type", b"application/json"))
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": op.method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("ascii"),
        "root_path": "",
        "query_string": query,
        "headers": headers,
        "client": None,
        "server": ("riskhub.invalid", 443),
        "state": {"binding": binding},
    }
    received = False
    status = 0
    media_type = ""
    filename = None
    completed = False
    result = bytearray()

    async def receive() -> Message:
        nonlocal received
        if received:
            return {"type": "http.disconnect"}
        received = True
        return {"type": "http.request", "body": content, "more_body": False}

    async def send(message: Message) -> None:
        nonlocal status, media_type, filename, completed
        if message["type"] == "http.response.start":
            status = message["status"]
            media_type = dict(message["headers"]).get(b"content-type", b"").split(b";")[0].decode("ascii")
            if op.mode == "export":
                disposition = (
                    dict(message["headers"]).get(b"content-disposition", b"").decode("ascii", errors="replace")
                )
                safe = re.fullmatch(r'attachment; filename="?([A-Za-z0-9][A-Za-z0-9._-]{0,156}\.csv)"?', disposition)
                if safe:
                    filename = safe[1]
        if message["type"] == "http.response.body" and 200 <= status < 300:
            chunk = message.get("body", b"")
            completed = not message.get("more_body", False)
            if op.mode == "export":
                if download is not None and filename and media_type == "text/csv" and chunk:
                    await run_in_threadpool(download.write, chunk)
                return
            if len(result) + len(chunk) > MAX_RESPONSE_BYTES:
                raise Unavailable
            result.extend(chunk)

    with defer_service_boundary_commits(binding.db):
        await router()(scope, receive, send)
    if op.mode == "export":
        if status != 200 or not completed or media_type != "text/csv" or not filename:
            raise Unavailable
        return WebResult(status, None, media_type, filename)
    if not 200 <= status < 300 or (result and media_type != "application/json"):
        raise Unavailable
    return WebResult(status, json.loads(result) if result else None, media_type)
