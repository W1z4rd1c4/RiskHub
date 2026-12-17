"""OAuthLib authorization code service for a single pre-registered private client."""

from __future__ import annotations

import base64
import hmac
import json
import re
import secrets
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote_plus, urlencode

import jwt
from cryptography.fernet import Fernet, InvalidToken
from oauthlib.oauth2 import OAuth2Error, RequestValidator, WebApplicationServer

from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.models.plugin import PluginConnection, PluginCredential

from .authority import LinkDenied, digest
from .registration import SCOPES, Registration

ACCESS_SECONDS = 300
REFRESH_LIFETIME = timedelta(days=30)
AUTH_PARAMS = frozenset(
    {
        "client_id",
        "response_type",
        "redirect_uri",
        "state",
        "code_challenge",
        "code_challenge_method",
        "scope",
        "resource",
    }
)


def parameters(raw: str) -> dict[str, str]:
    try:
        pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=12, errors="strict")
    except ValueError as exc:
        raise LinkDenied from exc
    if len(pairs) != len(dict(pairs)) or any(not v or not v.isascii() or not v.isprintable() for _, v in pairs):
        raise LinkDenied
    return dict(pairs)


def authorization_uri(config: Registration, raw: str) -> str:
    fields = parameters(raw)
    if (
        fields.keys() != AUTH_PARAMS
        or fields["client_id"] != config.client_id
        or fields["redirect_uri"] != config.callback
        or fields["resource"] != config.resource
        or fields["response_type"] != "code"
        or fields["code_challenge_method"] != "S256"
        or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", fields["code_challenge"])
        or len(fields["state"]) > 1024
        or sorted(fields["scope"].split()) != sorted(SCOPES)
    ):
        raise LinkDenied
    uri = config.issuer + "/api/oauth/authorize?" + urlencode(fields)
    if len(uri) > 4096:
        raise LinkDenied
    try:
        server(Validator(config)).validate_authorization_request(uri)
    except (OAuth2Error, ValueError) as exc:
        raise LinkDenied from exc
    return uri


def client_authenticated(config: Registration, header: str) -> bool:
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or len(encoded) > 1024:
        return False
    try:
        client, _, secret = base64.b64decode(encoded, validate=True).decode("ascii").partition(":")
        return (
            unquote_plus(client) == config.client_id
            and bool(secret)
            and hmac.compare_digest(digest(unquote_plus(secret)), config.client_secret_sha256)
        )
    except ValueError:
        return False


def token_request(config: Registration, raw: str) -> tuple[str, str]:
    fields = parameters(raw)
    if fields.get("resource") != config.resource or fields.get("client_id", config.client_id) != config.client_id:
        raise LinkDenied
    extras = fields.keys() - {"grant_type", "resource", "client_id"}
    if fields.get("grant_type") == "authorization_code":
        if (
            extras != {"code", "redirect_uri", "code_verifier"}
            or fields["redirect_uri"] != config.callback
            or not re.fullmatch(r"[a-zA-Z0-9._~-]{43,128}", fields["code_verifier"])
        ):
            raise LinkDenied
        return "code", fields["code"]
    if fields.get("grant_type") == "refresh_token" and extras in ({"refresh_token"}, {"refresh_token", "scope"}):
        if "scope" in fields and sorted(fields["scope"].split()) != sorted(SCOPES):
            raise LinkDenied
        return "refresh", fields["refresh_token"]
    raise LinkDenied


def _state_cipher(settings: Settings) -> Fernet:
    key = hmac.digest(settings.secret_key.encode(), b"RiskHub pending authorization v1", "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


def protect_request(settings: Settings, registration: Registration, uri: str) -> str:
    payload = (registration.fingerprint() + ":" + uri).encode()
    return _state_cipher(settings).encrypt(payload).decode("ascii")


def restore_request(settings: Settings, registration: Registration, encrypted: str) -> str:
    try:
        payload = _state_cipher(settings).decrypt(encrypted.encode(), ttl=600).decode("ascii")
    except (InvalidToken, ValueError) as exc:
        raise LinkDenied from exc
    fingerprint, _, uri = payload.partition(":")
    if fingerprint != registration.fingerprint() or not uri:
        raise LinkDenied
    return uri


def signing_key(settings: Settings) -> bytes:
    return hmac.digest(settings.secret_key.encode(), b"RiskHub delegated access v1", "sha256")


def decode_access(settings: Settings, config: Registration, raw: str) -> dict:
    try:
        claims = jwt.decode(
            raw,
            signing_key(settings),
            algorithms=["HS256"],
            issuer=config.issuer,
            audience=config.resource,
            options={"strict_aud": True, "require": ["iss", "aud", "iat", "exp", "sub", "jti"]},
        )
        if (
            claims.get("purpose") != "riskhub_mcp"
            or claims.get("client_id") != config.client_id
            or claims.get("scope") != " ".join(SCOPES[:2])
            or claims.get("registration") != config.fingerprint()
            or type(claims.get("generation")) is not int
            or not re.fullmatch(r"[a-f0-9-]{36}", claims["sub"])
        ):
            raise LinkDenied
        return claims
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise LinkDenied from exc


class Validator(RequestValidator):
    """Per-request authority. The caller locks, rechecks and persists the exact credential."""

    def __init__(
        self,
        config: Registration,
        link: PluginConnection | None = None,
        credential: PluginCredential | None = None,
        settings: Settings | None = None,
    ):
        self.config = config
        self.link = link
        self.credential = credential
        self.settings = settings
        self.client = SimpleNamespace(client_id=config.client_id)
        self.issued: PluginCredential | None = None

    def validate_client_id(self, client_id, request, *args, **kwargs):
        request.client = self.client
        return client_id == self.config.client_id

    def authenticate_client(self, request, *args, **kwargs):
        if not client_authenticated(self.config, request.headers.get("Authorization", "")):
            return False
        return self.validate_client_id(self.config.client_id, request)

    def validate_redirect_uri(self, client_id, redirect_uri, request, *args, **kwargs):
        return client_id == self.config.client_id and redirect_uri == self.config.callback

    def confirm_redirect_uri(self, client_id, code, redirect_uri, client, request, *args, **kwargs):
        return self.validate_redirect_uri(client_id, redirect_uri, request)

    def validate_response_type(self, client_id, response_type, client, request, *args, **kwargs):
        return response_type == "code"

    def validate_grant_type(self, client_id, grant_type, client, request, *args, **kwargs):
        return client_id == self.config.client_id and grant_type in {"authorization_code", "refresh_token"}

    def validate_scopes(self, client_id, scopes, client, request, *args, **kwargs):
        return sorted(scopes) == sorted(SCOPES)

    def is_pkce_required(self, client_id, request):
        return True

    def get_code_challenge(self, code, request):
        return self.credential.challenge if self.credential else None

    def get_code_challenge_method(self, code, request):
        return "S256"

    def save_authorization_code(self, client_id, code, request, *args, **kwargs):
        if not self.link:
            raise LinkDenied
        self.issued = PluginCredential(
            digest=digest(code["code"]),
            connection_id=self.link.id,
            generation=0,
            kind="code",
            challenge=request.code_challenge,
            expires_at=utc_now() + timedelta(seconds=90),
        )

    def _bind(self, value: str, kind: str, request) -> bool:
        stored = self.credential
        if not self.link or not stored or stored.kind != kind or not hmac.compare_digest(digest(value), stored.digest):
            return False
        request.user = self.link.id
        request.scopes = list(SCOPES)
        return True

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        return client_id == self.config.client_id and self._bind(code, "code", request)

    def invalidate_authorization_code(self, client_id, code, request, *args, **kwargs):
        if self.credential:
            self.credential.consumed_at = utc_now()

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        return self._bind(refresh_token, "refresh", request)

    def get_original_scopes(self, refresh_token, request, *args, **kwargs):
        return list(SCOPES)

    def access_token(self, request) -> str:
        if not self.link or not self.settings:
            raise LinkDenied
        now = utc_now()
        return jwt.encode(
            {
                "purpose": "riskhub_mcp",
                "iss": self.config.issuer,
                "aud": self.config.resource,
                "sub": self.link.id,
                "registration": self.link.registration,
                "generation": self.link.generation + 1,
                "client_id": self.config.client_id,
                "scope": " ".join(SCOPES[:2]),
                "iat": now,
                "exp": now + timedelta(seconds=ACCESS_SECONDS),
                "jti": secrets.token_hex(16),
            },
            signing_key(self.settings),
            algorithm="HS256",
            headers={"typ": "at+jwt"},
        )

    def save_token(self, token, request, *args, **kwargs):
        if not self.link or not self.credential or not token.get("refresh_token"):
            raise LinkDenied
        self.credential.consumed_at = utc_now()
        self.link.generation += 1
        self.link.expires_at = utc_now() + REFRESH_LIFETIME
        self.issued = PluginCredential(
            digest=digest(token["refresh_token"]),
            connection_id=self.link.id,
            generation=self.link.generation,
            kind="refresh",
            expires_at=self.link.expires_at,
        )


def server(validator: Validator) -> WebApplicationServer:
    return WebApplicationServer(
        validator,
        token_generator=validator.access_token,
        token_expires_in=ACCESS_SECONDS,
        refresh_token_generator=lambda _: secrets.token_urlsafe(48),
    )


def issue_code(validator: Validator, uri: str) -> str:
    headers, _, status = server(validator).create_authorization_response(uri, scopes=list(SCOPES))
    if (
        status != 302
        or not validator.issued
        or not headers.get("Location", "").startswith(validator.config.callback + "?")
    ):
        raise LinkDenied
    return headers["Location"]


def exchange(validator: Validator, raw: str, header: str) -> dict:
    try:
        _, body, status = server(validator).create_token_response(
            validator.config.issuer + "/api/oauth/token",
            http_method="POST",
            body=raw,
            headers={"Authorization": header, "Content-Type": "application/x-www-form-urlencoded"},
        )
    except (OAuth2Error, ValueError) as exc:
        raise LinkDenied from exc
    if status != 200 or validator.issued is None:
        raise LinkDenied
    return json.loads(body)
