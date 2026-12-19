"""Encrypted post-commit local-identity mail on the existing transactional outbox."""

from __future__ import annotations

import asyncio
import json
import os
import smtplib
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from email.message import EmailMessage
from uuid import uuid4

from pydantic import EmailStr, TypeAdapter
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.datetime_utils import coerce_utc, utc_now
from app.core.exceptions import ServiceFailure
from app.core.logging import get_logger
from app.models import LocalAuthDelivery, LocalAuthGrant, User
from app.services.outbox.errors import FatalOutboxError, RetryableOutboxError
from app.services.outbox.store import OutboxService

from .artifacts import grant_active
from .common import NativeContext, load_cached_keyring, native_identity_selected
from .keys import read_secret_file, unavailable

logger = get_logger("local_auth.delivery")
_EMAIL_ADAPTER: TypeAdapter[EmailStr] = TypeAdapter(EmailStr)
_DEFAULT_SSL_CONTEXT: ssl.SSLContext | None = None
_CAFILE_SSL_CACHE_MAX_ENTRIES = 8
_CAFILE_SSL_CACHE: dict[tuple[str, int, int, int, int, int], ssl.SSLContext] = {}


def clear_smtp_ssl_context_cache() -> None:
    """Reset cached SMTP SSL contexts (for tests or CA bundle refresh)."""
    global _DEFAULT_SSL_CONTEXT
    _DEFAULT_SSL_CONTEXT = None
    _CAFILE_SSL_CACHE.clear()


def _get_smtp_ssl_context(cafile: str | None) -> ssl.SSLContext:
    global _DEFAULT_SSL_CONTEXT
    if cafile is None:
        if _DEFAULT_SSL_CONTEXT is None:
            _DEFAULT_SSL_CONTEXT = ssl.create_default_context()
        return _DEFAULT_SSL_CONTEXT
    info = os.stat(cafile)
    abspath = os.path.abspath(cafile)
    cache_key = (
        abspath,
        info.st_dev,
        info.st_ino,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_size,
    )
    cached = _CAFILE_SSL_CACHE.get(cache_key)
    if cached is not None:
        return cached
    for existing_key in [key for key in _CAFILE_SSL_CACHE if key[0] == abspath]:
        _CAFILE_SSL_CACHE.pop(existing_key, None)
    context = ssl.create_default_context(cafile=cafile)
    if len(_CAFILE_SSL_CACHE) >= _CAFILE_SSL_CACHE_MAX_ENTRIES:
        _CAFILE_SSL_CACHE.clear()
    _CAFILE_SSL_CACHE[cache_key] = context
    return context


class _PermanentDeliveryError(RuntimeError):
    """Internal marker for non-retryable local-auth mail delivery failures."""

    def __init__(self, category: str, *, error_class: str, smtp_code: int | None = None) -> None:
        super().__init__(category)
        self.category = category
        self.error_class = error_class
        self.smtp_code = smtp_code


_TITLES = {
    "recovery": "RiskHub account recovery",
    "recovery_email": "Verify your RiskHub recovery address",
    "invitation": "RiskHub account invitation",
    "reset": "RiskHub password recovery",
    "email": "Verify your RiskHub email address",
    "email_requested": "RiskHub email change requested",
    "credentials_changed": "RiskHub account security changed",
}
_ROUTES = {
    "invitation": "enroll",
    "reset": "reset-password",
    "email": "verify-email",
    "recovery": "recover",
    "recovery_email": "recover-email",
}


def validate_mail_configuration(settings: Settings) -> None:
    try:
        if not settings.local_smtp_host or not settings.local_smtp_sender:
            raise ValueError("Missing mail configuration")
        _EMAIL_ADAPTER.validate_python(settings.local_smtp_sender)
        if settings.local_smtp_username:
            read_secret_file(settings.local_smtp_password_file)
        _get_smtp_ssl_context(settings.local_smtp_ca_file)
    except (ValueError, OSError):
        raise unavailable() from None


async def enqueue_mail(
    db: AsyncSession,
    ctx: NativeContext,
    user: User,
    *,
    recipient: str,
    kind: str,
    grant: LocalAuthGrant | None = None,
    credential: str | None = None,
    validate_config: bool = True,
) -> LocalAuthDelivery:
    if validate_config:
        validate_mail_configuration(ctx.settings)
    delivery_id = uuid4().hex
    payload = {"recipient": recipient, "kind": kind, "credential": credential, "origin": ctx.public_url}
    context = [ctx.installation_id, str(user.id), delivery_id, grant.id if grant else "notice"]
    key_id, encrypted = ctx.keys.encrypt("delivery", json.dumps(payload), context)
    expires = coerce_utc(grant.expires_at) if grant else utc_now() + timedelta(hours=24)
    if expires is None:
        raise unavailable()
    row = LocalAuthDelivery(
        id=delivery_id,
        user_id=user.id,
        installation_id=ctx.installation_id,
        grant_id=grant.id if grant else None,
        key_id=key_id,
        ciphertext=encrypted,
        status="pending",
        created_at=utc_now(),
        expires_at=expires,
    )
    db.add(row)
    await db.flush()
    await OutboxService.enqueue(
        db,
        event_type="local_auth.deliver",
        aggregate_type="user",
        aggregate_id=user.id,
        idempotency_key=f"local-auth-mail:{delivery_id}",
        payload={"delivery_id": delivery_id},
    )
    return row


@contextmanager
def smtp_connection(settings: Settings) -> Iterator[smtplib.SMTP]:
    """Shared verified TLS and authenticated transport for delivery and diagnostics."""
    validate_mail_configuration(settings)
    tls = _get_smtp_ssl_context(settings.local_smtp_ca_file)
    host = settings.local_smtp_host
    if host is None:
        raise unavailable()
    connection: smtplib.SMTP
    if settings.local_smtp_security == "tls":
        connection = smtplib.SMTP_SSL(
            host, settings.local_smtp_port, timeout=settings.local_smtp_timeout_seconds, context=tls
        )
    else:
        connection = smtplib.SMTP(host, settings.local_smtp_port, timeout=settings.local_smtp_timeout_seconds)
    with connection:
        connection.ehlo()
        if settings.local_smtp_security == "starttls":
            connection.starttls(context=tls)
            connection.ehlo()
        if settings.local_smtp_username:
            password = read_secret_file(settings.local_smtp_password_file).decode().rstrip("\r\n")
            connection.login(settings.local_smtp_username, password)
        yield connection


def send_smtp(settings: Settings, *, delivery_id: str, payload: dict) -> None:
    """Bounded verified TLS; caller gets sanitized failures, never SMTP content."""
    kind = payload["kind"]
    message = EmailMessage()
    message["From"] = settings.local_smtp_sender
    message["To"] = str(_EMAIL_ADAPTER.validate_python(payload["recipient"]))
    message["Subject"] = _TITLES[kind]
    message["Message-ID"] = f"<{delivery_id}@riskhub.local>"
    if payload["credential"]:
        link = f'{payload["origin"]}/auth/local/{_ROUTES[kind]}#{payload["credential"]}'
        message.set_content(
            f"{_TITLES[kind]}. Open this single-use link in RiskHub:\n\n{link}\n\n"
            "Do not forward this link. Contact your administrator if you did not request it."
        )
    else:
        message.set_content(
            "Your RiskHub account security settings changed or a change was requested. "
            "Contact your administrator immediately if this was not you."
        )
    with smtp_connection(settings) as connection:
        refused = connection.send_message(message)
        if refused:
            raise OSError("Delivery refused")


_RETRYABLE_SMTP_AUTH_CODES = frozenset({530, 534, 535})


def _classify_smtp_exception(exc: Exception) -> tuple[bool, str, int | None]:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False, "smtp_auth_error", int(exc.smtp_code)
    if isinstance(exc, smtplib.SMTPResponseException):
        code = int(exc.smtp_code)
        if code in _RETRYABLE_SMTP_AUTH_CODES:
            return False, "smtp_auth_error", code
        if 500 <= code < 600:
            return True, "smtp_permanent_error", code
        return False, "smtp_transient_error", code
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [int(code) for code, _ in exc.recipients.values()]
        if codes and all(500 <= code < 600 for code in codes):
            for code in codes:
                if code in _RETRYABLE_SMTP_AUTH_CODES:
                    return False, "smtp_auth_error", code
            return True, "smtp_permanent_error", codes[0]
        return False, "smtp_transient_error", codes[0] if codes else None
    if isinstance(exc, (ssl.SSLError, OSError, TimeoutError, smtplib.SMTPException)):
        return False, "transport_error", None
    if isinstance(exc, ServiceFailure):
        return False, "configuration_error", None
    return False, "delivery_error", None


async def deliver_mail(db: AsyncSession, delivery_id: str, *, settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    row = await db.get(LocalAuthDelivery, delivery_id)
    if row is None or row.ciphertext is None or row.sent_at is not None:
        return
    user = await db.get(User, row.user_id)
    grant = await db.get(LocalAuthGrant, row.grant_id) if row.grant_id else None
    expires = coerce_utc(row.expires_at)
    valid = native_identity_selected(settings) and user is not None and expires is not None and expires > utc_now()
    if row.grant_id:
        valid = valid and grant is not None and user is not None and grant_active(grant, user, row.installation_id)
    if not valid:
        row.ciphertext, row.status = None, "cancelled"
        return
    try:
        from app.services.identity_installation import validate_installation_binding

        binding = await validate_installation_binding(db, settings=settings)
        if binding.installation_id != row.installation_id:
            raise _PermanentDeliveryError("installation_mismatch", error_class="ValueError")
        keys = load_cached_keyring(settings.local_auth_keyring_file)
        try:
            plaintext = keys.decrypt(
                "delivery",
                row.key_id,
                row.ciphertext,
                [row.installation_id, str(row.user_id), row.id, row.grant_id or "notice"],
            )
        except ServiceFailure as exc:
            raise _PermanentDeliveryError("decryption_failed", error_class=type(exc).__name__) from None
        try:
            payload = json.loads(plaintext)
        except (ValueError, TypeError) as exc:
            raise _PermanentDeliveryError("invalid_payload", error_class=type(exc).__name__) from None
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("kind"), str)
            or payload["kind"] not in _TITLES
            or not isinstance(payload.get("recipient"), str)
        ):
            raise _PermanentDeliveryError("invalid_payload", error_class="ValueError")
        try:
            _EMAIL_ADAPTER.validate_python(payload["recipient"])
        except ValueError as exc:
            raise _PermanentDeliveryError("invalid_payload", error_class=type(exc).__name__) from None
        if payload.get("credential") and (
            payload["kind"] not in _ROUTES or not isinstance(payload.get("origin"), str)
        ):
            raise _PermanentDeliveryError("invalid_payload", error_class="ValueError")
        # No User/grant row locks are held across network I/O. A concurrently
        # revoked link can still be mailed, but can never be redeemed afterward.
        await asyncio.to_thread(send_smtp, settings, delivery_id=row.id, payload=payload)
    except _PermanentDeliveryError as exc:
        logger.warning(
            "local_auth_delivery_failed",
            delivery_id=row.id,
            user_id=row.user_id,
            error_category=exc.category,
            error_class=exc.error_class,
            permanent=True,
            smtp_code=exc.smtp_code,
        )
        raise FatalOutboxError("Local identity delivery permanently failed") from None
    except Exception as exc:
        is_permanent, category, smtp_code = _classify_smtp_exception(exc)
        logger.warning(
            "local_auth_delivery_failed",
            delivery_id=row.id,
            user_id=row.user_id,
            error_category=category,
            error_class=type(exc).__name__,
            permanent=is_permanent,
            smtp_code=smtp_code,
        )
        if is_permanent:
            raise FatalOutboxError("Local identity delivery permanently failed") from None
        raise RetryableOutboxError("Local identity delivery unavailable") from None
    row.sent_at, row.status, row.ciphertext = utc_now(), "sent", None
    db.add(row)


async def purge_expired_delivery_secrets(db: AsyncSession) -> None:
    await db.execute(
        update(LocalAuthDelivery)
        .execution_options(synchronize_session="fetch")
        .where(LocalAuthDelivery.expires_at <= utc_now(), LocalAuthDelivery.ciphertext.is_not(None))
        .values(ciphertext=None, status="expired")
    )
