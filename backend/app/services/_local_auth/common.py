"""Local identity orchestration context and shared transaction/audit contracts."""

from __future__ import annotations

import os
import stat
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_logger import log_activity
from app.core.config import Settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.identity_policy import has_active_role
from app.core.local_session import native_identity_selected
from app.core.password_policy import KDF_SLOTS_PER_PROCESS
from app.core.production_contract import LOCAL_KDF_MEMORY_MIB, resolve_identity_profile
from app.models import User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.services._auth_session_workflow.transactions import commit_auth_transaction
from app.services.identity_installation import IdentityBindingError, validate_installation_binding

from .keys import LocalKeyring, unavailable
from .limiter import NativeRateLimiter


def require_native_identity(settings: Settings) -> None:
    if not native_identity_selected(settings):
        raise AuthorizationError("This authentication method is disabled", code="AUTH_METHOD_DISABLED")
    try:
        resolve_identity_profile(settings)
    except ValueError:
        raise unavailable() from None


def invalid_proof() -> AuthenticationError:
    return AuthenticationError("Invalid or expired authentication proof", code="LOCAL_AUTH_INVALID")


@dataclass(frozen=True)
class NativeContext:
    settings: Settings = field(repr=False)
    installation_id: str
    keys: LocalKeyring = field(repr=False)
    limiter: NativeRateLimiter = field(repr=False)
    source: str
    public_url: str


_KEYRING_CACHE_MAX_BYTES = 65536
_KEYRING_CACHE_MAX_ENTRIES = 8
_KEYRING_CACHE: dict[tuple[str, int, int, int, int, int, int], LocalKeyring] = {}


def clear_keyring_cache() -> None:
    """Clear the process-local parsed native keyring cache."""
    _KEYRING_CACHE.clear()


def _evict_keyring_path(abspath: str) -> None:
    for existing_key in [key for key in _KEYRING_CACHE if key[0] == abspath]:
        _KEYRING_CACHE.pop(existing_key, None)


def load_cached_keyring(path: str | None) -> LocalKeyring:
    """Load LocalKeyring while caching by immutable stat metadata (never following symlinks)."""
    if not path:
        raise unavailable()
    abspath = os.path.abspath(path)
    try:
        info = os.lstat(path)
    except OSError:
        _evict_keyring_path(abspath)
        raise unavailable() from None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_mode & 0o077
        or info.st_size <= 0
        or info.st_size > _KEYRING_CACHE_MAX_BYTES
    ):
        _evict_keyring_path(abspath)
        raise unavailable()
    cache_key = (
        abspath,
        info.st_dev,
        info.st_ino,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_size,
        info.st_mode,
    )
    cached = _KEYRING_CACHE.get(cache_key)
    if cached is not None:
        return cached
    _evict_keyring_path(abspath)
    loaded = LocalKeyring.load(path)
    if len(_KEYRING_CACHE) >= _KEYRING_CACHE_MAX_ENTRIES:
        _KEYRING_CACHE.clear()
    _KEYRING_CACHE[cache_key] = loaded
    return loaded


async def build_context(db: AsyncSession, *, settings: Settings, redis, source: str) -> NativeContext:
    require_native_identity(settings)
    try:
        binding = await validate_installation_binding(db, settings=settings)
        parsed = urlsplit(settings.public_url or "")
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or parsed.scheme not in ({"http", "https"} if settings.debug else {"https"})
        ):
            raise ValueError("Invalid public origin")
        origin = (settings.public_url or "").rstrip("/")
        if origin not in settings.cors_origins or redis is None:
            raise ValueError("Missing local security dependencies")
        from app.core.scheduler_jobs import resolve_process_worker_count

        if (
            resolve_process_worker_count() * KDF_SLOTS_PER_PROCESS * LOCAL_KDF_MEMORY_MIB
            > settings.local_kdf_memory_budget_mib
        ):
            raise ValueError("KDF memory allowance is below the configured worker envelope")
        keys = load_cached_keyring(settings.local_auth_keyring_file)
        return NativeContext(
            settings, binding.installation_id, keys, NativeRateLimiter(redis, binding.installation_id), source, origin
        )
    except (IdentityBindingError, ValueError):
        raise unavailable() from None


def local_user_ready(user: User, *, enrollment: bool = False) -> bool:
    if (
        user.external_id is not None
        or user.restore_quarantined
        or user.local_suspended
        or user.local_recovery_pending
        or user.local_email_verified_at is None
        or not has_active_role(user)
    ):
        return False
    if enrollment:
        return user.local_enrollment_state == "password_set"
    return bool(user.is_active and user.local_enrollment_state == "enrolled")


@asynccontextmanager
async def atomic_local_work(db: AsyncSession) -> AsyncIterator[None]:
    """Rollback rejected multi-step changes; deliberate failure counters commit before denial."""
    try:
        yield
    except BaseException:
        await db.rollback()
        raise


async def audit_local(
    db: AsyncSession,
    user: User | None,
    event: str,
    *,
    actor: User | None = None,
    action: ActivityAction = ActivityAction.UPDATE,
    reason: str | None = None,
    evidence: dict | None = None,
    revoke_count: int | None = None,
    artifact_revoke_count: int | None = None,
) -> None:
    await log_activity(
        db=db,
        actor=actor,
        action=action,
        entity_type=ActivityEntityType.USER,
        entity_id=user.id if user else 0,
        entity_name=user.name if user else "local authentication",
        description=event,
        safe_description=event,
        safe_description_siem=event,
        changes={
            "security_event": event,
            **({"reason": reason} if reason is not None else {}),
            **(evidence or {}),
            **({"event_type": event, "revoke_count": revoke_count} if revoke_count is not None else {}),
            **({"event_type": event, "artifact_revoke_count": artifact_revoke_count}
               if artifact_revoke_count is not None else {}),
        },
    )


async def commit_local(db: AsyncSession, boundary: str) -> None:
    await commit_auth_transaction(db, boundary=f"local_{boundary}")
