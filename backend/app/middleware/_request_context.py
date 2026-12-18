"""Per-request ASGI scope caching helpers for client IP and Bearer JWT decoding."""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

from starlette.types import Scope

from app.core.client_ip import ClientIPResolver
from app.core.config import Settings
from app.core.security import TokenDecodeError, decode_access_token

RESOLVED_CLIENT_IP_STATE_KEY = "resolved_client_ip"
_RESOLVED_CLIENT_IP_PROXIES_KEY = "_resolved_client_ip_proxies"
_DECODED_BEARER_CLAIMS_STATE_KEY = "_decoded_bearer_claims"

AccessTokenDecoder = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class _CachedTokenDecode:
    token: str
    secret_key: str
    decoder: AccessTokenDecoder
    payload: dict[str, Any] | None
    error: TokenDecodeError | None


def get_scope_header(scope: Scope, lower_name: bytes) -> str | None:
    """Return the first header value matching ``lower_name`` from an ASGI scope."""
    for raw_name, raw_value in scope.get("headers", ()):
        if raw_name == lower_name or raw_name.lower() == lower_name:
            return raw_value.decode("latin-1")
    return None


def get_joined_scope_header(scope: Scope, lower_name: bytes) -> str | None:
    """Return all header values matching ``lower_name`` joined per RFC 9110."""
    values = [
        raw_value.decode("latin-1")
        for raw_name, raw_value in scope.get("headers", ())
        if raw_name == lower_name or raw_name.lower() == lower_name
    ]
    if not values:
        return None
    return ", ".join(values)


def get_scope_state(scope: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Return the mutable ``state`` mapping attached to an ASGI scope."""
    state = scope.get("state")
    if isinstance(state, MutableMapping):
        return state
    new_state: dict[str, Any] = {}
    scope["state"] = new_state
    return new_state


def get_or_resolve_client_ip_from_scope(
    scope: Scope,
    *,
    resolver: ClientIPResolver,
    trusted_proxies: tuple[str, ...],
) -> str:
    """Resolve client IP once per request scope for matching trusted-proxy config."""
    state = get_scope_state(scope)
    if (
        state.get(_RESOLVED_CLIENT_IP_PROXIES_KEY) == trusted_proxies
        and RESOLVED_CLIENT_IP_STATE_KEY in state
    ):
        cached = state[RESOLVED_CLIENT_IP_STATE_KEY]
        if isinstance(cached, str):
            return cached

    client = scope.get("client")
    peer_ip = client[0] if client else "unknown"
    forwarded_for = get_joined_scope_header(scope, b"x-forwarded-for")
    resolved = resolver.resolve(peer_ip=peer_ip, forwarded_for=forwarded_for)
    state[RESOLVED_CLIENT_IP_STATE_KEY] = resolved
    state[_RESOLVED_CLIENT_IP_PROXIES_KEY] = trusted_proxies
    return resolved


def decode_access_token_cached(
    scope: MutableMapping[str, Any] | None,
    token: str,
    *,
    settings: Settings,
    decoder: AccessTokenDecoder | None = None,
) -> dict[str, Any]:
    """Decode a Bearer access token once per ASGI request scope."""
    active_decoder = decoder or decode_access_token
    state = get_scope_state(scope) if scope is not None else None
    if state is not None:
        cached = state.get(_DECODED_BEARER_CLAIMS_STATE_KEY)
        if (
            isinstance(cached, _CachedTokenDecode)
            and cached.token == token
            and cached.secret_key == settings.secret_key
            and cached.decoder is active_decoder
        ):
            if cached.error is not None:
                raise cached.error
            if cached.payload is not None:
                return dict(cached.payload)

    try:
        payload = active_decoder(token, settings=settings)
    except TokenDecodeError as exc:
        if state is not None:
            state[_DECODED_BEARER_CLAIMS_STATE_KEY] = _CachedTokenDecode(
                token=token,
                secret_key=settings.secret_key,
                decoder=active_decoder,
                payload=None,
                error=exc,
            )
        raise

    if state is not None:
        state[_DECODED_BEARER_CLAIMS_STATE_KEY] = _CachedTokenDecode(
            token=token,
            secret_key=settings.secret_key,
            decoder=active_decoder,
            payload=dict(payload),
            error=None,
        )
    return dict(payload)
