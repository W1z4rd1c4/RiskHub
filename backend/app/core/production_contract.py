from __future__ import annotations

import os
import re
import ssl
import stat
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from app.core.native_identity_files import (
    load_approver_material,
    load_keyring_material,
    read_native_secret,
)

if TYPE_CHECKING:
    from app.core.config import Settings


@dataclass(frozen=True)
class ProductionInvariant:
    key: str
    required_value: str | None = None
    description: str = ""


PRODUCTION_REQUIRED_CONFIG_KEYS: tuple[str, ...] = (
    "PUBLIC_URL",
    "ALLOWED_HOSTS",
    "AUTH_MODE",
    "DIRECTORY_PROVIDER",
    "BOOTSTRAP_ADMIN_EMAIL",
    "BOOTSTRAP_CRO_EMAIL",
)

PRODUCTION_REQUIRED_SECRET_MODES: tuple[str, ...] = (
    "ENTRA_CLIENT_SECRET_FILE",
    "ENTRA_CLIENT_CERTIFICATE_THUMBPRINT + ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE",
)

PRODUCTION_INVARIANTS: tuple[ProductionInvariant, ...] = (
    ProductionInvariant("DEBUG", "false", "Production must run without debug mode."),
    ProductionInvariant("MOCK_AUTH_ENABLED", "false", "Mock auth is forbidden in production."),
    ProductionInvariant(
        "AUTH_MODE",
        None,
        "Identity profile must match the installation binding and pass source release admission.",
    ),
    ProductionInvariant("DIRECTORY_PROVIDER", None, "Entra requires graph; native requires none."),
    ProductionInvariant(
        "ENTRA_JIT_PROVISIONING_ENABLED",
        "false",
        "Production requires pre-provisioning instead of JIT user creation.",
    ),
    ProductionInvariant(
        "AUTH_SSO_ALLOW_EMAIL_LINK",
        "false",
        "Production forbids fallback email-link matching for SSO account binding.",
    ),
    ProductionInvariant(
        "REFRESH_TOKEN_MIGRATION_GRACE",
        "false",
        "Production requires strict refresh-token audience and issuer claims.",
    ),
    ProductionInvariant(
        "ACCESS_TOKEN_EXPIRE_MINUTES",
        "30",
        "Production ordinary-user access tokens expire after 30 minutes.",
    ),
    ProductionInvariant(
        "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES",
        "15",
        "Production platform-administrator access tokens expire after 15 minutes.",
    ),
    ProductionInvariant("ALLOWED_HOSTS", None, "Production requires an explicit host allowlist."),
    ProductionInvariant("CORS_ORIGINS", None, "Production requires an explicit CORS allowlist."),
)

BOOTSTRAP_RUNTIME_ENFORCED_KEYS: tuple[str, ...] = (
    "MOCK_AUTH_ENABLED",
    "AUTH_MODE",
    "DIRECTORY_PROVIDER",
    "ENTRA_JIT_PROVISIONING_ENABLED",
    "AUTH_SSO_ALLOW_EMAIL_LINK",
    "REFRESH_TOKEN_MIGRATION_GRACE",
    "ACCESS_TOKEN_EXPIRE_MINUTES",
    "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES",
    "ALLOWED_HOSTS",
    "CORS_ORIGINS",
)

PRODUCTION_REFERENCE_REQUIRED_SNIPPETS: tuple[str, ...] = (
    "DIRECTORY_PROVIDER=graph",
    "DIRECTORY_PROVIDER=none",
    "LOCAL_MFA_POLICY=required",
    "LOCAL_MFA_POLICY=optional",
    "ENTRA_JIT_PROVISIONING_ENABLED=false",
    "AUTH_SSO_ALLOW_EMAIL_LINK=false",
    "ENTRA_CLIENT_SECRET_FILE",
    "ENTRA_CLIENT_CERTIFICATE_THUMBPRINT",
    "ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE",
    "ALLOWED_HOSTS",
    "TRUSTED_PROXIES",
    "ACCESS_TOKEN_EXPIRE_MINUTES=30",
    "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES=15",
)

PRODUCTION_ENV_EXPECTED_LINES: tuple[str, ...] = (
    "AUTH_MODE=microsoft_sso",
    "MOCK_AUTH_ENABLED=false",
    "DIRECTORY_PROVIDER=graph",
    "ENTRA_JIT_PROVISIONING_ENABLED=false",
    "AUTH_SSO_ALLOW_EMAIL_LINK=false",
    "REFRESH_TOKEN_MIGRATION_GRACE=false",
    "ACCESS_TOKEN_EXPIRE_MINUTES=30",
    "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES=15",
)


KNOWN_WEAK_SECRET_KEYS = {
    "dev-secret-key-not-for-production-use",
    "changeme",
    "dev-secret",
    "test-secret",
    "secret",
    "password",
}

IDENTITY_CONTRACT_VERSION = 1
IDENTITY_PROFILE_CHOICES: dict[str, tuple[str, str]] = {
    "entra": ("microsoft_sso", "graph"),
    "custom": ("password", "none"),
}
LOCAL_INVITATION_TTL_SECONDS = 24 * 60 * 60
LOCAL_RESET_TTL_SECONDS = 30 * 60
LOCAL_CHALLENGE_TTL_SECONDS = 5 * 60
LOCAL_FULL_AUTH_MAX_SECONDS = 8 * 60 * 60
LOCAL_PASSWORD_MIN_LENGTH = 15
LOCAL_PASSWORD_MAX_LENGTH = 128
LOCAL_KDF_SLOTS_PER_PROCESS = 2
LOCAL_KDF_MEMORY_MIB = 64


@dataclass(frozen=True)
class IdentityProfile:
    """Resolved deployment identity policy, not an independently writable setting."""

    auth_mode: Literal["microsoft_sso", "password"]
    directory_provider: Literal["graph", "none"]
    tenant_id: str | None


@dataclass(frozen=True)
class IdentityProfileInputs:
    """Normalized, dependency-free adapter for deployment tools.

    Credential presence is represented by a sentinel, never secret material.
    Runtime Settings and this adapter use the same resolver and release gate.
    """

    auth_mode: str
    directory_provider: str
    mock_auth_enabled: bool = False
    ad_emulator_base_url: str | None = None
    ad_emulator_api_key: str | None = None
    entra_jit_provisioning_enabled: bool = False
    auth_sso_allow_email_link: bool = False
    entra_tenant_id: str | None = None
    entra_client_id: str | None = None
    entra_certificate_credential_error: str | None = None
    entra_confidential_credential: bool | None = None
    normalized_entra_client_secret: bool | None = None
    normalized_entra_client_certificate_thumbprint: str | None = None
    normalized_entra_client_certificate_private_key: bool | None = None
    entra_credential_fingerprint: str | None = None
    entra_oidc_discovery_url: str | None = None
    entra_business_role_attribute_name: str | None = None
    entra_allowed_email_domains: tuple[str, ...] = ()


def resolve_identity_profile(settings: Settings | IdentityProfileInputs) -> IdentityProfile:
    """Validate an intended production identity tuple without admitting its release.

    This function deliberately also runs in component tests with DEBUG=true.
    DEBUG/runtime transport requirements remain owned by runtime validation.
    """
    if settings.mock_auth_enabled:
        raise ValueError("MOCK_AUTH_ENABLED must be false for a production identity profile")
    if settings.ad_emulator_base_url or settings.ad_emulator_api_key:
        raise ValueError("AD_EMULATOR configuration is not a production identity provider")
    if settings.entra_jit_provisioning_enabled:
        raise ValueError("ENTRA_JIT_PROVISIONING_ENABLED must be false")
    if settings.auth_sso_allow_email_link:
        raise ValueError("AUTH_SSO_ALLOW_EMAIL_LINK must be false")
    if settings.auth_mode == "microsoft_sso":
        if settings.directory_provider != "graph":
            raise ValueError("AUTH_MODE=microsoft_sso requires DIRECTORY_PROVIDER=graph")
        if not settings.entra_tenant_id or not settings.entra_client_id:
            raise ValueError("ENTRA_TENANT_ID and ENTRA_CLIENT_ID are required")
        if settings.entra_certificate_credential_error:
            raise ValueError(settings.entra_certificate_credential_error)
        if not settings.entra_confidential_credential:
            raise ValueError("An Entra Graph confidential credential is required")
        native = _configured_native_settings(settings)
        if native:
            raise ValueError(
                "Native identity configuration must be unset for the Entra identity method: " + ", ".join(native)
            )
        return IdentityProfile("microsoft_sso", "graph", settings.entra_tenant_id)
    if settings.auth_mode == "password":
        if settings.directory_provider != "none":
            raise ValueError("AUTH_MODE=password requires DIRECTORY_PROVIDER=none in production")
        configured_entra = [
            name
            for name, value in (
                ("ENTRA_TENANT_ID", settings.entra_tenant_id),
                ("ENTRA_CLIENT_ID", settings.entra_client_id),
                ("ENTRA_CLIENT_SECRET", settings.normalized_entra_client_secret),
                ("ENTRA_CLIENT_CERTIFICATE_THUMBPRINT", settings.normalized_entra_client_certificate_thumbprint),
                ("ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY", settings.normalized_entra_client_certificate_private_key),
                ("ENTRA_CREDENTIAL_FINGERPRINT", settings.entra_credential_fingerprint),
                ("ENTRA_OIDC_DISCOVERY_URL", settings.entra_oidc_discovery_url),
                ("ENTRA_BUSINESS_ROLE_ATTRIBUTE_NAME", settings.entra_business_role_attribute_name),
                ("ENTRA_ALLOWED_EMAIL_DOMAINS", settings.entra_allowed_email_domains),
            )
            if value and not _unset(value)
        ]
        configured_entra = list(dict.fromkeys([*configured_entra, *_configured_entra_settings(settings)]))
        if configured_entra:
            raise ValueError(
                "ENTRA configuration must be unset for the local identity profile: " + ", ".join(configured_entra)
            )
        return IdentityProfile("password", "none", None)
    raise ValueError("AUTH_MODE must be microsoft_sso or password for a production identity profile")


@dataclass(frozen=True)
class NativeSecureProfileInputs:
    """Dependency-free view of the native secure profile for deployment tools.

    Attribute names match ``Settings`` so runtime and render share one check.
    """

    public_url: str | None
    cors_origins: tuple[str, ...]
    allowed_hosts: tuple[str, ...]
    redis_url: str | None
    local_mfa_policy: str
    local_auth_keyring_file: str | None
    local_recovery_approvers_file: str | None
    local_smtp_host: str | None
    local_smtp_port: int
    local_smtp_security: str
    local_smtp_sender: str | None
    local_smtp_username: str | None
    local_smtp_password_file: str | None
    local_kdf_memory_budget_mib: int
    local_smtp_ca_file: str | None = None
    local_password_blocklist_file: str | None = None


def _https_origin(value: str | None) -> str | None:
    origin = (value or "").strip().rstrip("/")
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        return None
    return origin


def _readable_regular_file(path: str) -> bool:
    try:
        return stat.S_ISREG(os.stat(path).st_mode) and os.access(path, os.R_OK)
    except OSError:
        return False


_ADDR_SPEC_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*\Z")
_DNS_LABEL = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)\Z")


def _visible_text(value: str | None) -> bool:
    """Non-blank text without control, format, line/paragraph separator or non-ASCII space characters.

    ``str.isprintable`` rejects categories Cc, Cf, Cs, Co, Cn, Zl, Zp and every Zs
    character except the ASCII space, so a zero-width or soft-hyphen value cannot
    pass for configured operator text.
    """
    return bool((value or "").strip()) and (value or "").isprintable()


def _single_token(value: str | None) -> bool:
    """Visible text with no whitespace; blank is unset (ADR-019 section 3)."""
    return _visible_text(value) and " " not in (value or "")


def valid_redis_url(value: str | None) -> bool:
    """The REDIS_URL rule shared by startup, render and preflight (ADR-019 section 4).

    A ``redis://`` or ``rediss://`` URL with a host and, if given, a numeric port in
    1..65535. Userinfo must be percent-encoded (redis-py unquotes it); an unencoded
    ``#``, ``/``, ``?`` or space leaves no host or no single token and is refused.
    """
    if not value or not _single_token(value):
        return False
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    return parsed.scheme in {"redis", "rediss"} and bool(parsed.hostname) and (port is None or 1 <= port <= 65535)


def _addr_spec(value: str | None) -> bool:
    """One bare RFC 5322 dot-atom addr-spec with a multi-label DNS domain.

    Stdlib-only so deployment tools share it; tests pin agreement with the
    EmailStr check that mail delivery applies.
    """
    if not value or not value.isascii() or len(value) > 254 or value.count("@") != 1:
        return False
    local_part, domain = value.split("@")
    labels = domain.split(".")
    return (
        len(local_part) <= 64
        and _ADDR_SPEC_LOCAL.match(local_part) is not None
        and len(labels) >= 2
        and all(_DNS_LABEL.match(label) for label in labels)
        and labels[-1].isalpha()
    )


def _placeholder_secret(value: bytes) -> bool:
    """Blank, scaffold ``CHANGE_ME`` or known weak values, however disguised.

    The text is NFKC-normalized and stripped of format characters (category Cf:
    a byte-order mark, zero-width and soft-hyphen characters) before a casefolded
    comparison, so neither a BOM nor invisible characters hide a placeholder.
    """
    text = unicodedata.normalize("NFKC", value.decode("utf-8", "replace"))
    text = "".join(character for character in text if unicodedata.category(character) != "Cf")
    text = text.strip().casefold()
    return not text or text.startswith("change_me") or text in KNOWN_WEAK_SECRET_KEYS


def native_secure_profile_violations(
    settings: Settings | NativeSecureProfileInputs,
    *,
    api_workers: int | None = None,
    check_files: bool = True,
) -> tuple[str, ...]:
    """Name every missing native secure-profile requirement (ADR-019 section 4).

    Messages name configuration keys only; secret values never appear.
    ``check_files=False`` is for config-only callers whose secret files are
    validated separately before any service replacement.
    """
    violations: list[str] = []
    origin = _https_origin(settings.public_url)
    if origin is None:
        violations.append("PUBLIC_URL must be an explicit HTTPS origin without path, credentials or query")
    else:
        if origin not in settings.cors_origins:
            violations.append("CORS_ORIGINS must contain PUBLIC_URL")
        if urlsplit(origin).hostname not in settings.allowed_hosts:
            violations.append("ALLOWED_HOSTS must contain the PUBLIC_URL host")
    if not valid_redis_url(settings.redis_url):
        violations.append("REDIS_URL must configure the shared security-state backend as a redis:// or rediss:// URL")
    # Defense in depth: Settings already restricts this Literal; the deploy adapter does not.
    if settings.local_mfa_policy not in {"required", "optional"}:
        violations.append("LOCAL_MFA_POLICY must be required or optional")
    if not _single_token(settings.local_smtp_host):
        violations.append("LOCAL_SMTP_HOST must name the SMTP relay")
    if not _addr_spec(settings.local_smtp_sender):
        violations.append("LOCAL_SMTP_SENDER must be a valid sender address")
    if not _visible_text(settings.local_smtp_username):
        violations.append("LOCAL_SMTP_USERNAME must be set for authenticated SMTP delivery")
    if settings.local_smtp_security not in {"starttls", "tls"}:
        violations.append("LOCAL_SMTP_SECURITY must be starttls or tls")
    workers = max(api_workers or 1, 1)
    if settings.local_kdf_memory_budget_mib < workers * LOCAL_KDF_SLOTS_PER_PROCESS * LOCAL_KDF_MEMORY_MIB:
        violations.append(
            f"LOCAL_KDF_MEMORY_BUDGET_MIB must cover {LOCAL_KDF_SLOTS_PER_PROCESS * LOCAL_KDF_MEMORY_MIB} MiB "
            "per API worker"
        )
    if not check_files:
        return tuple(violations)
    try:
        load_keyring_material(settings.local_auth_keyring_file)
    except ValueError:
        violations.append(
            "LOCAL_AUTH_KEYRING_FILE must be an owner-only keyring with independent delivery, totp and action keys"
        )
    try:
        load_approver_material(settings.local_recovery_approvers_file)
    except ValueError:
        violations.append(
            "LOCAL_RECOVERY_APPROVERS_FILE must register at least two independent recovery approvers"
        )
    try:
        if _placeholder_secret(read_native_secret(settings.local_smtp_password_file)):
            raise ValueError("placeholder")
    except ValueError:
        violations.append("LOCAL_SMTP_PASSWORD_FILE must be a populated owner-only file")
    if settings.local_smtp_ca_file:
        try:
            ssl.create_default_context(cafile=settings.local_smtp_ca_file)
        except (OSError, ValueError, ssl.SSLError):
            violations.append("LOCAL_SMTP_CA_FILE must load as a PEM certificate bundle")
    if settings.local_password_blocklist_file and not _readable_regular_file(settings.local_password_blocklist_file):
        violations.append("LOCAL_PASSWORD_BLOCKLIST_FILE must be a readable regular file")
    return tuple(violations)


def enforce_identity_release_admission(
    profile: IdentityProfile,
    settings: Settings | NativeSecureProfileInputs,
    *,
    api_workers: int | None = None,
    check_files: bool = True,
) -> None:
    """Admit Entra unchanged; admit native only with the complete secure profile (#208, ADR-019).

    There is no environment, debug or mock override.
    """
    if profile.auth_mode == "microsoft_sso":
        return
    violations = native_secure_profile_violations(settings, api_workers=api_workers, check_files=check_files)
    if violations:
        raise RuntimeError(
            "AUTH_MODE=password production identity requires the complete secure native profile: "
            + "; ".join(violations)
        )


PRODUCTION_PROFILE_CONFIG_KEYS: dict[str, tuple[str, ...]] = {
    "entra": (
        "ENTRA_TENANT_ID",
        "ENTRA_CLIENT_ID",
        "ENTRA_JIT_PROVISIONING_ENABLED",
        "AUTH_SSO_ALLOW_EMAIL_LINK",
    ),
    "custom": (
        "LOCAL_MFA_POLICY",
        "LOCAL_AUTH_KEYRING_FILE",
        "LOCAL_RECOVERY_APPROVERS_FILE",
        "LOCAL_KDF_MEMORY_BUDGET_MIB",
        "LOCAL_SMTP_HOST",
        "LOCAL_SMTP_PORT",
        "LOCAL_SMTP_SECURITY",
        "LOCAL_SMTP_SENDER",
        "LOCAL_SMTP_USERNAME",
        "LOCAL_SMTP_PASSWORD_FILE",
    ),
}

# ADR-019: each deployment method owns these operator keys and protected secret
# files. Populated keys or present files of the other method fail closed.
IDENTITY_METHOD_CONFIG_KEYS: dict[str, tuple[str, ...]] = {
    "entra": (
        "ENTRA_TENANT_ID",
        "ENTRA_CLIENT_ID",
        "ENTRA_CLIENT_SECRET",
        "ENTRA_CLIENT_SECRET_FILE",
        "ENTRA_CLIENT_CERTIFICATE_THUMBPRINT",
        "ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY",
        "ENTRA_CLIENT_CERTIFICATE_PRIVATE_KEY_FILE",
        "ENTRA_BUSINESS_ROLE_ATTRIBUTE_NAME",
        "ENTRA_CREDENTIAL_FINGERPRINT",
        "ENTRA_OIDC_DISCOVERY_URL",
        "ENTRA_ALLOWED_EMAIL_DOMAINS",
        "ENTRA_ALLOWED_DOMAINS",
        "ENTRA_CLOCK_SKEW_SECONDS",
        "ENTRA_JIT_PROVISIONING_ENABLED",
        "AUTH_SSO_ALLOW_EMAIL_LINK",
        "AUTH_SSO_REQUIRE_CHALLENGE",
        "AUTH_SSO_CHALLENGE_TTL_SECONDS",
        "AD_DEPROVISION_CHECK_INTERVAL_MINUTES",
        "GRAPH_TIMEOUT_SECONDS",
        "BOOTSTRAP_ADMIN_EXTERNAL_ID",
        "BOOTSTRAP_CRO_EXTERNAL_ID",
    ),
    "custom": (
        "LOCAL_MFA_POLICY",
        "LOCAL_AUTH_KEYRING_FILE",
        "LOCAL_RECOVERY_APPROVERS_FILE",
        "LOCAL_PASSWORD_BLOCKLIST_FILE",
        "LOCAL_KDF_MEMORY_BUDGET_MIB",
        "LOCAL_SMTP_HOST",
        "LOCAL_SMTP_PORT",
        "LOCAL_SMTP_SECURITY",
        "LOCAL_SMTP_SENDER",
        "LOCAL_SMTP_USERNAME",
        "LOCAL_SMTP_PASSWORD",
        "LOCAL_SMTP_PASSWORD_FILE",
        "LOCAL_SMTP_CA_FILE",
        "LOCAL_SMTP_TIMEOUT_SECONDS",
    ),
}
IDENTITY_METHOD_SECRET_FILES: dict[str, tuple[str, ...]] = {
    "entra": ("entra_client_secret", "entra_client_certificate_private_key"),
    "custom": (
        "local_auth_keyring",
        "local_recovery_approvers",
        "local_smtp_password",
        "local_password_blocklist",
        "local_smtp_ca",
    ),
}
# Native Settings fields; an Entra runtime refuses any that is configured.
_NATIVE_SETTING_FIELDS: tuple[str, ...] = tuple(
    key.lower() for key in IDENTITY_METHOD_CONFIG_KEYS["custom"] if key != "LOCAL_SMTP_PASSWORD"
)


def _unset(value: object) -> bool:
    """ADR-019 section 3: None, empty or whitespace-only text and empty lists are unset.

    The one rule for render (``foreign_identity_method_inputs``) and startup
    (``_configured_entra_settings`` / ``_configured_native_settings``).
    """
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple)):
        return not value
    return value is None


def identity_method_for(auth_mode: str, directory_provider: str) -> str | None:
    """Map the canonical tuple to its deployment method name, if it is one."""
    return next(
        (name for name, pair in IDENTITY_PROFILE_CHOICES.items() if pair == (auth_mode, directory_provider)),
        None,
    )


def foreign_identity_method_inputs(
    method: str, config: Mapping[str, str], secret_files: Iterable[str] = ()
) -> tuple[str, ...]:
    """Names (never values) of the other method's populated keys and present secret files."""
    other = next(name for name in IDENTITY_PROFILE_CHOICES if name != method)
    present = set(secret_files)
    return (
        *(key for key in IDENTITY_METHOD_CONFIG_KEYS[other] if not _unset(config.get(key))),
        *(name for name in IDENTITY_METHOD_SECRET_FILES[other] if name in present),
    )


def identity_setting_field(fields: Mapping[str, object], key: str) -> str | None:
    """The Settings field an operator key populates: its own name or a validation alias."""
    if key.lower() in fields:
        return key.lower()
    for name, info in fields.items():
        alias = getattr(info, "validation_alias", None)
        choices = getattr(alias, "choices", None) or ([alias] if isinstance(alias, str) else [])
        if key in (str(choice) for choice in choices):
            return name
    return None


def _configured_entra_settings(settings: Settings | IdentityProfileInputs) -> tuple[str, ...]:
    """Entra-method keys whose Settings field is set explicitly or populated (ADR-019 section 3).

    Derived from ``IDENTITY_METHOD_CONFIG_KEYS["entra"]`` so render, preflight and
    startup share one list. An empty value is unset; names only, never values.
    """
    explicitly_set: set[str] = getattr(settings, "model_fields_set", set())
    declared = getattr(type(settings), "model_fields", {})
    configured = []
    for key in IDENTITY_METHOD_CONFIG_KEYS["entra"]:
        field_name = identity_setting_field(declared, key)
        if field_name is None:
            continue
        if _unset(getattr(settings, field_name, None)):
            continue
        if field_name in explicitly_set or declared[field_name].default is None:
            configured.append(key)
    return tuple(configured)


def _configured_native_settings(settings: Settings | IdentityProfileInputs) -> tuple[str, ...]:
    """Native fields set explicitly, or populated where the default is unset.

    An empty or whitespace-only value is unset (ADR-019 section 3).
    """
    explicitly_set: set[str] = getattr(settings, "model_fields_set", set())
    declared = getattr(type(settings), "model_fields", {})
    configured = []
    for field_name in _NATIVE_SETTING_FIELDS:
        info = declared.get(field_name)
        if info is None or _unset(getattr(settings, field_name, None)):
            continue
        if field_name in explicitly_set or info.default is None:
            configured.append(field_name.upper())
    return tuple(configured)
