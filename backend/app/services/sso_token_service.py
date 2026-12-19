from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
from jwt import InvalidSignatureError, PyJWTError

from app.core.activity_logger import audit_logger
from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.email import normalize_email
from app.core.external_identity_policy import require_sso
from app.core.logging import get_logger
from app.core.outbound_guard import (
    OutboundRequestError,
    build_outbound_client,
    extract_host,
    guard_resolved_outbound_url,
    guarded_get,
)

logger = get_logger("auth.sso_token_service")


class SsoTokenVerificationError(Exception):
    def __init__(self, *, code: str, detail: str):
        super().__init__(detail)
        self.code = code


class SsoProviderUnavailableError(Exception):
    pass


@dataclass(frozen=True)
class VerifiedIdentity:
    external_id: str
    tenant_id: str
    email: str | None
    name: str | None
    business_role: str | None = None
    nonce: str | None = None
    expires_at: datetime = field(default_factory=lambda: utc_now() + timedelta(hours=1))


def _jwks_has_kid(jwks: dict[str, Any], kid: str) -> bool:
    keys = jwks.get("keys")
    if not isinstance(keys, list):
        return False
    return any(isinstance(k, dict) and k.get("kid") == kid for k in keys)


def _extract_kid(token: str) -> str | None:
    try:
        header = jwt.get_unverified_header(token)
    except (PyJWTError, ValueError, TypeError):
        return None
    if not isinstance(header, dict):
        return None
    kid = header.get("kid")
    if isinstance(kid, str) and kid:
        return kid
    return None


class EntraTokenVerifier:
    DISCOVERY_TTL_SECONDS = 60 * 60 * 24  # 24h
    JWKS_TTL_SECONDS = 60 * 15  # 15m
    JWKS_REFRESH_INTERVAL_SECONDS = 60

    def __init__(self, *, settings: Settings):
        require_sso(settings)
        auth_settings = settings.auth
        if not auth_settings.entra_tenant_id or not auth_settings.entra_client_id:
            raise SsoProviderUnavailableError("Missing Entra configuration")
        self._settings = settings
        self._tenant_id = auth_settings.entra_tenant_id
        self._client_id = auth_settings.entra_client_id
        self._allowed_domains = [d.strip().lower() for d in auth_settings.entra_allowed_email_domains if d.strip()]
        self._clock_skew_seconds = int(settings.entra_clock_skew_seconds or 0)
        self._discovery_url = (
            settings.entra_oidc_discovery_url
            or f"https://login.microsoftonline.com/{self._tenant_id}/v2.0/.well-known/openid-configuration"
        )
        self._discovery_host = extract_host(self._discovery_url)
        self._issuer_host: str | None = None

        self._lock = asyncio.Lock()
        self._discovery: dict[str, Any] | None = None
        self._discovery_fetched_at: float = 0.0
        self._jwks: dict[str, Any] | None = None
        self._jwks_fetched_at: float = 0.0
        self._jwks_refresh_after: float = 0.0

    def _allowed_metadata_hosts(self) -> list[str] | None:
        hosts: list[str] = []
        for candidate in (self._discovery_host, self._issuer_host):
            if candidate and candidate not in hosts:
                hosts.append(candidate)
        return hosts or None

    async def _fetch_json(self, url: str) -> dict[str, Any]:
        allow_hosts = self._allowed_metadata_hosts()
        try:
            await guard_resolved_outbound_url(url=url, settings=self._settings, allowed_hosts=allow_hosts)
        except OutboundRequestError as exc:
            raise SsoProviderUnavailableError(str(exc)) from exc
        try:
            async with build_outbound_client(settings=self._settings, timeout_seconds=10.0) as client:
                res = await guarded_get(
                    client,
                    url=url,
                    settings=self._settings,
                    allowed_hosts=allow_hosts,
                )
                res.raise_for_status()
                data = res.json()
                if not isinstance(data, dict):
                    raise ValueError("Expected JSON object")
                return data
        except (httpx.HTTPError, OutboundRequestError, ValueError, TypeError) as e:
            raise SsoProviderUnavailableError(str(e)) from e

    async def _get_discovery(self, *, now: float) -> dict[str, Any]:
        # Valid cached metadata must not queue behind an unrelated JWKS refresh.
        if self._discovery and (now - self._discovery_fetched_at) < self.DISCOVERY_TTL_SECONDS:
            return self._discovery
        async with self._lock:
            now = asyncio.get_running_loop().time()
            if self._discovery and (now - self._discovery_fetched_at) < self.DISCOVERY_TTL_SECONDS:
                return self._discovery
            discovery = await self._fetch_json(self._discovery_url)
            issuer = discovery.get("issuer")
            jwks_uri = discovery.get("jwks_uri")
            if not issuer or not jwks_uri:
                raise SsoProviderUnavailableError("OIDC discovery missing issuer/jwks_uri")
            issuer_host = extract_host(str(issuer))
            allowed_hosts = list(dict.fromkeys(h for h in (self._discovery_host, issuer_host) if h))
            try:
                await guard_resolved_outbound_url(
                    url=str(jwks_uri),
                    settings=self._settings,
                    allowed_hosts=allowed_hosts or None,
                )
            except OutboundRequestError as exc:
                raise SsoProviderUnavailableError(str(exc)) from exc
            self._issuer_host = issuer_host
            self._discovery = discovery
            self._discovery_fetched_at = now
            return discovery

    async def _get_jwks(self, *, jwks_uri: str, force_refresh: bool = False) -> dict[str, Any]:
        now = asyncio.get_running_loop().time()
        if not force_refresh and self._jwks is not None and (now - self._jwks_fetched_at) < self.JWKS_TTL_SECONDS:
            return self._jwks
        async with self._lock:
            now = asyncio.get_running_loop().time()
            cache_is_fresh = self._jwks is not None and (now - self._jwks_fetched_at) < self.JWKS_TTL_SECONDS
            if not force_refresh and cache_is_fresh and self._jwks is not None:
                return self._jwks
            # Recheck under the lock: concurrent callers share the completed
            # refresh, including failed attempts. This also acts as a bounded
            # negative cache for every unknown kid, without storing attacker IDs.
            if now < self._jwks_refresh_after:
                if cache_is_fresh and self._jwks is not None:
                    return self._jwks
                raise SsoProviderUnavailableError("JWKS refresh temporarily unavailable; retry later")
            try:
                jwks = await self._fetch_json(jwks_uri)
                if not isinstance(jwks.get("keys"), list):
                    raise SsoProviderUnavailableError("JWKS payload missing keys")
                self._jwks = jwks
                self._jwks_fetched_at = asyncio.get_running_loop().time()
                return self._jwks
            finally:
                self._jwks_refresh_after = asyncio.get_running_loop().time() + self.JWKS_REFRESH_INTERVAL_SECONDS

    def _decode_claims(self, *, id_token: str, jwks: dict[str, Any], issuer: str, kid: str | None) -> dict[str, Any]:
        try:
            jwk_set = jwt.PyJWKSet.from_dict(jwks)
        except (PyJWTError, ValueError, TypeError) as e:
            raise SsoProviderUnavailableError(f"Invalid JWKS payload: {e}") from e

        candidates = list(jwk_set.keys)
        if kid:
            candidates = [key for key in candidates if key.key_id == kid]
            if not candidates:
                raise PyJWTError(f"No signing key found for kid: {kid}")

        last_error: Exception | None = None
        for candidate in candidates:
            try:
                return jwt.decode(
                    id_token,
                    candidate.key,
                    algorithms=["RS256"],
                    audience=self._client_id,
                    issuer=issuer,
                    leeway=self._clock_skew_seconds,
                )
            except PyJWTError as e:
                last_error = e

        if last_error:
            raise last_error
        raise PyJWTError("No signing keys available in JWKS")

    async def verify_id_token(self, *, id_token: str) -> VerifiedIdentity:
        if not id_token:
            raise SsoTokenVerificationError(code="missing_token", detail="Missing id_token")

        now = asyncio.get_running_loop().time()
        discovery = await self._get_discovery(now=now)
        issuer = str(discovery["issuer"])
        jwks_uri = str(discovery["jwks_uri"])
        jwks = await self._get_jwks(jwks_uri=jwks_uri)

        kid = _extract_kid(id_token)

        # Unknown keys and signature failures get at most one rate-bounded
        # fallback. A JWKS fetched by this verification already starts cooldown.
        unknown_kid = bool(kid and not _jwks_has_kid(jwks, kid))
        if unknown_kid:
            logger.info(
                "jwks_unknown_kid_refresh",
                kid=kid,
                jwks_uri=jwks_uri,
            )
            jwks = await self._get_jwks(jwks_uri=jwks_uri, force_refresh=True)

        try:
            claims = self._decode_claims(id_token=id_token, jwks=jwks, issuer=issuer, kid=kid)
        except PyJWTError as e:
            # Claim/expiry/algorithm errors cannot be fixed by fetching keys.
            if kid and not unknown_kid and isinstance(e, InvalidSignatureError):
                logger.warning(
                    "jwks_signature_fail_refresh",
                    kid=kid,
                    jwks_uri=jwks_uri,
                    error_message=str(e),
                )
                jwks = await self._get_jwks(jwks_uri=jwks_uri, force_refresh=True)
                try:
                    claims = self._decode_claims(id_token=id_token, jwks=jwks, issuer=issuer, kid=kid)
                except PyJWTError as refreshed_error:
                    logger.error(
                        "jwks_fallback_exhausted",
                        kid=kid,
                        jwks_uri=jwks_uri,
                        error_message=str(refreshed_error),
                    )
                    audit_logger.error(
                        "jwks_fallback_exhausted",
                        feature="audit",
                        event_type="jwks_fallback_exhausted",
                        entity_type="sso",
                        entity_id=0,
                        description="JWKS fallback exhausted",
                        kid=kid,
                        jwks_uri=jwks_uri,
                        error_message=str(refreshed_error),
                    )
                    raise SsoTokenVerificationError(code="invalid_token", detail=str(refreshed_error)) from e
            else:
                raise SsoTokenVerificationError(code="invalid_token", detail=str(e)) from e

        tenant_id = claims.get("tid")
        if tenant_id != self._tenant_id:
            raise SsoTokenVerificationError(code="tenant_mismatch", detail="Token tenant mismatch")

        external_id = claims.get("oid")
        if not external_id or not isinstance(external_id, str):
            raise SsoTokenVerificationError(code="missing_oid", detail="Token missing oid")

        email = normalize_email(claims.get("preferred_username") or claims.get("upn") or claims.get("email"))

        if self._allowed_domains:
            if not email or "@" not in email:
                raise SsoTokenVerificationError(code="email_required", detail="Email required for domain allowlist")
            domain = email.split("@", 1)[1].lower()
            if domain not in self._allowed_domains:
                raise SsoTokenVerificationError(code="email_domain_not_allowed", detail="Email domain not allowed")

        name = claims.get("name")
        if not name:
            given = claims.get("given_name")
            family = claims.get("family_name")
            candidate = " ".join([str(p).strip() for p in [given, family] if p])
            name = candidate or None
        if name is not None and not isinstance(name, str):
            name = None

        business_role = None
        business_role_claim = self._settings.entra_business_role_token_claim
        if business_role_claim:
            raw_business_role = claims.get(business_role_claim)
            if isinstance(raw_business_role, str):
                stripped_business_role = raw_business_role.strip()
                business_role = stripped_business_role or None

        nonce = claims.get("nonce")
        if nonce is not None and not isinstance(nonce, str):
            nonce = None

        exp = claims.get("exp")
        if not isinstance(exp, (int, float)):
            raise SsoTokenVerificationError(code="invalid_token", detail="Token missing exp")
        expires_at = datetime.fromtimestamp(exp, UTC)

        return VerifiedIdentity(
            external_id=external_id,
            tenant_id=self._tenant_id,
            email=email,
            name=name,
            business_role=business_role,
            nonce=nonce,
            expires_at=expires_at,
        )

    async def prefetch_signing_metadata(self) -> dict[str, object]:
        now = asyncio.get_running_loop().time()
        discovery = await self._get_discovery(now=now)
        issuer = str(discovery["issuer"])
        jwks_uri = str(discovery["jwks_uri"])
        jwks = await self._get_jwks(jwks_uri=jwks_uri, force_refresh=True)
        keys = jwks.get("keys")
        return {
            "issuer": issuer,
            "jwks_uri": jwks_uri,
            "key_count": len(keys) if isinstance(keys, list) else 0,
        }


_verifier_cache: dict[tuple[str, str, str, int, tuple[str, ...], str], EntraTokenVerifier] = {}


def _verifier_key(settings: Settings) -> tuple[str, str, str, int, tuple[str, ...], str]:
    auth_settings = settings.auth
    tenant_id = auth_settings.entra_tenant_id or ""
    client_id = auth_settings.entra_client_id or ""
    discovery_url = settings.entra_oidc_discovery_url or ""
    clock_skew = int(settings.entra_clock_skew_seconds or 0)
    allowed = tuple(sorted(d.strip().lower() for d in auth_settings.entra_allowed_email_domains if d.strip()))
    business_role_claim = settings.entra_business_role_token_claim or ""
    return (tenant_id, client_id, discovery_url, clock_skew, allowed, business_role_claim)


def _get_verifier(settings: Settings) -> EntraTokenVerifier:
    require_sso(settings)
    key = _verifier_key(settings)
    verifier = _verifier_cache.get(key)
    if verifier is None:
        verifier = EntraTokenVerifier(settings=settings)
        _verifier_cache[key] = verifier
    return verifier


def get_entra_verifier(settings: Settings) -> EntraTokenVerifier:
    """Return the cached Entra verifier used by request-time SSO validation."""
    return _get_verifier(settings)


async def verify_entra_id_token(*, id_token: str, settings: Settings) -> VerifiedIdentity:
    verifier = get_entra_verifier(settings)
    return await verifier.verify_id_token(id_token=id_token)
