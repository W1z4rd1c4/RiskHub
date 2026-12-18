"""Stateless MCP Streamable HTTP. Only operator-approved private ingress reaches this route."""

from __future__ import annotations

import json
import math

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse, Response

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.transaction_boundary import commit_service_transaction

from . import native
from .authority import LinkDenied, touch_connection
from .interactive import authenticate
from .links import event
from .policy import active_registration
from .qualification import PLUGIN_VERSION
from .tools import ToolDenied, ToolFailed, call, descriptors
from .web import NO_STORE, bounded

router = APIRouter(include_in_schema=False)
MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER = {"name": "riskhub", "version": PLUGIN_VERSION, "title": "RiskHub"}
CAPABILITIES = {"tools": {"listChanged": False}}


def error(code: int, message: str, *, identifier=None, status: int = 400, data=None) -> Response:
    detail = {"code": code, "message": message}
    if data:
        detail["data"] = data
    return JSONResponse({"jsonrpc": "2.0", "id": identifier, "error": detail}, status_code=status, headers=NO_STORE)


def result(identifier, payload: dict, *, version: str | None = None, cacheable: bool = False) -> Response:
    if version == MODERN:
        # Discovery and listings must include MCP cache hints even though
        # HTTP caching is disabled. A policy change can take effect at once.
        payload = {**payload, "resultType": "complete"}
        if cacheable:
            payload.update(cacheScope="private", ttlMs=0)
    return JSONResponse({"jsonrpc": "2.0", "id": identifier, "result": payload}, headers=NO_STORE)


def unique_pairs(items: list[tuple[str, object]]) -> dict:
    if len(dict(items)) != len(items):
        raise ValueError("Duplicate key")
    return dict(items)


def invalid_number(value: str):
    raise ValueError("Expected finite number")


def finite_number(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Non-finite number")
    return value


def envelope_valid(request: Request, method: str, params: dict) -> bool:
    meta = params.get("_meta", {})
    if not isinstance(meta, dict):
        return False
    modern = request.headers.get("mcp-protocol-version") == MODERN
    declared = meta.get("io.modelcontextprotocol/protocolVersion")
    if modern:
        return bool(
            declared == MODERN
            and request.headers.get("mcp-method") == method
            and (method != "tools/call" or request.headers.get("mcp-name") == params.get("name"))
            and isinstance(meta.get("io.modelcontextprotocol/clientInfo"), dict)
            and isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict)
        )
    return declared is None and method != "server/discover"


@router.post("/mcp")
async def mcp(
    request: Request, db: AsyncSession = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    for header in (
        "authorization",
        "content-type",
        "origin",
        "mcp-protocol-version",
        "mcp-method",
        "mcp-name",
        "x-riskhub-interaction",
    ):
        if len(request.headers.getlist(header)) > 1:
            return Response(status_code=400, headers=NO_STORE)
    if request.url.query or request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
        return Response(status_code=415, headers=NO_STORE)
    try:
        body = await bounded(request, 262144)
        message = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_pairs,
            parse_constant=invalid_number,
            parse_float=finite_number,
        )
        # Reject unpaired Unicode surrogates before reflecting an identifier or
        # passing a value into business services.
        json.dumps(message, ensure_ascii=False).encode("utf-8")
    except (LinkDenied, ValueError, RecursionError):
        return error(-32700, "Invalid JSON")
    if not isinstance(message, dict) or set(message) - {"jsonrpc", "id", "method", "params"}:
        return error(-32600, "Invalid request")
    identifier, method, params = message.get("id"), message.get("method"), message.get("params", {})
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str) or not isinstance(params, dict):
        return error(-32600, "Invalid request")
    # Do not let a slow upload hold an installation lock across a disable request.
    setup = await active_registration(db, settings, lock=method == "tools/call")
    if not setup:
        return Response(status_code=404, headers=NO_STORE)
    policy, registration = setup
    if "origin" in request.headers and request.headers["origin"] != registration.issuer:
        return Response(status_code=403, headers=NO_STORE)
    notification = "id" not in message and method.startswith("notifications/")
    if not notification and (type(identifier) not in {str, int} or len(str(identifier)) > 128):
        return error(-32600, "Invalid request")
    version = request.headers.get("mcp-protocol-version")
    if version and version not in (*LEGACY, MODERN):
        return error(
            -32022, "Unsupported protocol version", identifier=identifier, data={"supported": [MODERN, *LEGACY]}
        )
    if not envelope_valid(request, method, params):
        return error(-32600, "Mismatched request metadata", identifier=identifier)
    if notification:
        return Response(status_code=202, headers=NO_STORE)
    if method == "initialize" and version != MODERN:
        selected = params.get("protocolVersion")
        return result(
            identifier,
            {
                "protocolVersion": selected if selected in LEGACY else LEGACY[0],
                "serverInfo": SERVER,
                "capabilities": CAPABILITIES,
            },
        )
    if method == "server/discover":
        return result(
            identifier,
            {"serverInfo": SERVER, "capabilities": CAPABILITIES, "supportedVersions": [MODERN, *LEGACY]},
            version=version,
            cacheable=True,
        )
    if method == "ping" and version != MODERN:
        return result(identifier, {})
    if method == "tools/list":
        return result(identifier, {"tools": descriptors()}, version=version, cacheable=True)
    if method != "tools/call":
        return error(-32601, "Method not found", identifier=identifier, status=404 if version == MODERN else 200)
    name, arguments = params.get("name"), params.get("arguments", {})
    if not isinstance(name, str) or not isinstance(arguments, dict) or params.keys() - {"name", "arguments", "_meta"}:
        return error(-32602, "Invalid parameters", identifier=identifier, status=200)
    try:
        invocation = await authenticate(
            db,
            settings,
            policy,
            registration,
            request.headers.get("authorization", ""),
            request.headers.get("x-riskhub-interaction", ""),
            body,
        )
    except LinkDenied:
        event(db, "tools.call", "denied", surface="mcp")
        await commit_service_transaction(db)
        challenge = f'Bearer resource_metadata="{registration.issuer}/.well-known/oauth-protected-resource/mcp"'
        return Response(status_code=401, headers={**NO_STORE, "WWW-Authenticate": challenge})
    try:
        native.attach(db, request)
        outcome = await call(db, invocation, name, arguments)
    except (ToolDenied, ToolFailed) as exc:
        link_denied = isinstance(exc.__cause__, LinkDenied)
        outcome_name = "failed" if isinstance(exc, ToolFailed) and not link_denied else "denied"
        if not link_denied:
            await touch_connection(
                db,
                connection_id=invocation.link.id,
                surface=invocation.surface,
                attenuated_baseline=invocation.link.baseline,
            )
        event(db, "tools.call", outcome_name, invocation.link, surface=invocation.surface)
        await commit_service_transaction(db)
        return result(
            identifier,
            {"isError": True, "content": [{"type": "text", "text": "Action unavailable."}]},
            version=version,
        )
    await touch_connection(
        db,
        connection_id=invocation.link.id,
        surface=invocation.surface,
        attenuated_baseline=invocation.link.baseline,
    )
    event(db, outcome.operation, outcome.outcome, invocation.link, surface=invocation.surface, target=outcome.target)
    await commit_service_transaction(db)
    return result(
        identifier,
        {
            "isError": False,
            "structuredContent": outcome.data,
            "content": [{"type": "text", "text": json.dumps(outcome.data, ensure_ascii=False)}],
        },
        version=version,
    )
