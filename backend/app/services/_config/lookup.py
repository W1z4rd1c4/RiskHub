from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Mapping
from contextvars import ContextVar, Token
from copy import deepcopy
from typing import TYPE_CHECKING, Any, Final, TypeVar, overload

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

T = TypeVar("T")

_MISSING: Final = object()
_cache_generation: int = 0
_config_cache: dict[str, tuple[Any, float]] = {}
_config_entry_cache: dict[str, tuple[tuple[Any, str], float]] = {}
_CACHE_TTL_SECONDS = 60

_REDIS_EPOCH_KEY = "riskhub:config:cache_epoch"
_configured_redis: Any | None = None
_observed_redis_epoch: str | None = None
_pending_invalidation_tasks: set[asyncio.Task[None]] = set()


class _RequestEpochSyncState:
    """Per-HTTP-request state tracking which Redis clients have synced at a cache generation."""

    __slots__ = ("synced", "lock")

    def __init__(self) -> None:
        self.synced: set[tuple[int, int]] = set()
        self.lock: asyncio.Lock | None = None


_request_epoch_sync_state: ContextVar[_RequestEpochSyncState | None] = ContextVar(
    "config_cache_request_epoch_sync_state",
    default=None,
)


def begin_config_cache_request_scope() -> Token[_RequestEpochSyncState | None]:
    """Start a per-HTTP-request Redis epoch deduplication scope."""
    return _request_epoch_sync_state.set(_RequestEpochSyncState())


def end_config_cache_request_scope(token: Token[_RequestEpochSyncState | None]) -> None:
    """End a per-HTTP-request Redis epoch deduplication scope."""
    _request_epoch_sync_state.reset(token)


def _clone_if_mutable(value: Any) -> Any:
    if isinstance(value, (int, float, str, bool, type(None))):
        return value
    return deepcopy(value)


def _clear_local_caches() -> None:
    global _cache_generation
    _cache_generation += 1
    _config_cache.clear()
    _config_entry_cache.clear()


def configure_config_cache_redis(redis: Any | None) -> None:
    """Attach (or detach) an explicit Redis client for cross-worker config cache invalidation."""
    global _configured_redis, _observed_redis_epoch
    _clear_local_caches()
    _configured_redis = redis
    _observed_redis_epoch = None


def _resolve_redis_client(explicit_redis: Any | None = None) -> Any | None:
    if explicit_redis is not None:
        return explicit_redis
    if _configured_redis is not None:
        return _configured_redis
    main_module = sys.modules.get("app.main")
    if main_module is None:
        return None
    app_obj = getattr(main_module, "app", None)
    state = getattr(app_obj, "state", None)
    return getattr(state, "redis", None)


async def _fetch_and_apply_redis_epoch(get_fn: Any) -> bool:
    global _observed_redis_epoch
    try:
        raw_epoch = await get_fn(_REDIS_EPOCH_KEY)
    except Exception:
        return False
    if raw_epoch is None:
        epoch = None
    elif isinstance(raw_epoch, bytes):
        epoch = raw_epoch.decode("utf-8")
    else:
        epoch = str(raw_epoch)
    if epoch != _observed_redis_epoch:
        _clear_local_caches()
        _observed_redis_epoch = epoch
    return True


async def _sync_redis_epoch(redis: Any | None = None) -> None:
    client = _resolve_redis_client(redis)
    if client is None:
        return
    get_fn = getattr(client, "get", None)
    if not callable(get_fn):
        return

    request_state = _request_epoch_sync_state.get()
    if request_state is not None:
        client_id = id(client)
        if (client_id, _cache_generation) in request_state.synced:
            return
        if request_state.lock is None:
            request_state.lock = asyncio.Lock()
        async with request_state.lock:
            if (client_id, _cache_generation) in request_state.synced:
                return
            if await _fetch_and_apply_redis_epoch(get_fn):
                request_state.synced.add((client_id, _cache_generation))
        return

    await _fetch_and_apply_redis_epoch(get_fn)


async def _bump_redis_epoch(client: Any) -> None:
    global _observed_redis_epoch
    incr_fn = getattr(client, "incr", None)
    if not callable(incr_fn):
        return
    try:
        new_epoch = await incr_fn(_REDIS_EPOCH_KEY)
    except Exception:
        return
    _clear_local_caches()
    _observed_redis_epoch = str(new_epoch)


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class ConfigDefaults:
    """Default values for global configuration keys."""

    MEDIUM_RISK_MIN_NET_SCORE = 5
    HIGH_RISK_MIN_NET_SCORE = 10
    CRITICAL_RISK_MIN_NET_SCORE = 16
    MAX_NET_SCORE = 25
    TOTAL_ASSETS_VALUE = 10_000_000_000
    ADVANCE_REMINDER_DAYS = 7
    OVERDUE_REMINDER_WEEKS = 1
    DUPLICATE_LOOKBACK_DAYS = 7

    QUESTIONNAIRE_PRE_DUE_REMINDER_DAYS = 2
    QUESTIONNAIRE_OVERDUE_REMINDER_WEEKDAY = 0

    NEAR_BREACH_THRESHOLD = 0.80

    CONTROL_EXECUTION_STALE_DAYS = 365
    KRI_WARNING_UPPER_MARGIN_RATIO = 0.10


def parse_global_config_value(value: str, value_type: str) -> Any:
    if value_type == "int":
        return int(value)
    if value_type == "bool":
        return value.lower() in ("true", "1", "yes")
    if value_type == "json":
        return json.loads(value)
    return value


async def get_risk_thresholds(db: "AsyncSession") -> tuple[int, int, int]:
    values = await get_config_values(
        db,
        {
            "medium_risk_min_net_score": ConfigDefaults.MEDIUM_RISK_MIN_NET_SCORE,
            "high_risk_min_net_score": ConfigDefaults.HIGH_RISK_MIN_NET_SCORE,
            "critical_risk_min_net_score": ConfigDefaults.CRITICAL_RISK_MIN_NET_SCORE,
        },
    )
    return (
        _coerce_int(values["medium_risk_min_net_score"], ConfigDefaults.MEDIUM_RISK_MIN_NET_SCORE),
        _coerce_int(values["high_risk_min_net_score"], ConfigDefaults.HIGH_RISK_MIN_NET_SCORE),
        _coerce_int(values["critical_risk_min_net_score"], ConfigDefaults.CRITICAL_RISK_MIN_NET_SCORE),
    )


def build_risk_level_ranges(medium: int, high: int, critical: int) -> dict[str, tuple[int, int]]:
    if not (1 <= medium < high < critical <= ConfigDefaults.MAX_NET_SCORE):
        raise ValueError("non-increasing thresholds")
    return {
        "critical": (critical, ConfigDefaults.MAX_NET_SCORE),
        "high": (high, critical - 1),
        "medium": (medium, high - 1),
        "low": (1, medium - 1),
    }


def _is_isolated_config(db: "AsyncSession") -> bool:
    # A caller evaluating a proposed change must not publish uncommitted
    # values or verify its own updates against an earlier process cache.
    info = getattr(db, "info", None)
    return bool(isinstance(info, Mapping) and info.get("isolated_config", False))


async def get_config_values(
    db: "AsyncSession",
    keys_with_defaults: Mapping[str, Any],
    *,
    redis: Any | None = None,
) -> dict[str, Any]:
    """Fetch multiple global configuration keys in at most one DB query."""
    from sqlalchemy import select

    from app.models.global_config import GlobalConfig

    if not keys_with_defaults:
        return {}

    use_cache = not _is_isolated_config(db)
    resolved: dict[str, Any] = {}
    missing_keys: list[str] = []

    if use_cache:
        await _sync_redis_epoch(redis)
        now = time.time()
        for key in keys_with_defaults:
            cached = _config_cache.get(key)
            if cached is not None:
                value, cached_at = cached
                if now - cached_at < _CACHE_TTL_SECONDS:
                    resolved[key] = _clone_if_mutable(keys_with_defaults[key] if value is _MISSING else value)
                    continue
            missing_keys.append(key)
    else:
        missing_keys = list(keys_with_defaults)

    if missing_keys:
        gen = _cache_generation
        result = await db.execute(select(GlobalConfig).where(GlobalConfig.key.in_(missing_keys)))
        rows_by_key = {row.key: row for row in result.scalars().all()}
        can_populate = use_cache and _cache_generation == gen
        write_now = time.time()
        for key in missing_keys:
            config = rows_by_key.get(key)
            if config is not None:
                typed_value = parse_global_config_value(config.value, config.value_type)
                if can_populate:
                    _config_cache[key] = (typed_value, write_now)
                    _config_entry_cache[key] = ((typed_value, config.value_type), write_now)
                resolved[key] = _clone_if_mutable(typed_value)
            else:
                if can_populate:
                    _config_cache[key] = (_MISSING, write_now)
                resolved[key] = _clone_if_mutable(keys_with_defaults[key])

    return resolved


async def get_config_entry(
    db: "AsyncSession",
    key: str,
    *,
    redis: Any | None = None,
) -> tuple[Any, str] | None:
    """Fetch a persisted ``(typed_value, value_type)`` config entry using the shared TTL cache."""
    from sqlalchemy import select

    from app.models.global_config import GlobalConfig

    use_cache = not _is_isolated_config(db)
    if use_cache:
        await _sync_redis_epoch(redis)
        now = time.time()
        cached = _config_entry_cache.get(key)
        if cached is not None:
            (typed_value, value_type), cached_at = cached
            if now - cached_at < _CACHE_TTL_SECONDS:
                return _clone_if_mutable(typed_value), value_type

    gen = _cache_generation
    result = await db.execute(select(GlobalConfig).where(GlobalConfig.key == key))
    config = result.scalar_one_or_none()
    if config is None:
        return None

    typed_value = parse_global_config_value(config.value, config.value_type)
    if use_cache and _cache_generation == gen:
        write_now = time.time()
        _config_entry_cache[key] = ((typed_value, config.value_type), write_now)
        _config_cache[key] = (typed_value, write_now)
    return _clone_if_mutable(typed_value), config.value_type


@overload
async def get_config_value(db: "AsyncSession", key: str) -> Any | None: ...


@overload
async def get_config_value(db: "AsyncSession", key: str, default: T) -> T: ...


async def get_config_value(
    db: "AsyncSession",
    key: str,
    default: T | None = None,
    *,
    redis: Any | None = None,
) -> T | Any | None:
    from sqlalchemy import select

    from app.models.global_config import GlobalConfig

    use_cache = not _is_isolated_config(db)
    if use_cache:
        await _sync_redis_epoch(redis)
        now = time.time()
        if key in _config_cache:
            value, cached_at = _config_cache[key]
            if now - cached_at < _CACHE_TTL_SECONDS:
                return _clone_if_mutable(default if value is _MISSING else value)

    gen = _cache_generation
    result = await db.execute(select(GlobalConfig).where(GlobalConfig.key == key))
    config = result.scalar_one_or_none()

    if config:
        typed_value = parse_global_config_value(config.value, config.value_type)
        if use_cache and _cache_generation == gen:
            write_now = time.time()
            _config_cache[key] = (typed_value, write_now)
            _config_entry_cache[key] = ((typed_value, config.value_type), write_now)
        return _clone_if_mutable(typed_value)

    if use_cache and _cache_generation == gen:
        _config_cache[key] = (_MISSING, time.time())
    return _clone_if_mutable(default)


async def get_config_int(db: "AsyncSession", key: str, default: int) -> int:
    value = await get_config_value(db, key, default)
    return _coerce_int(value, default)


async def get_config_float(db: "AsyncSession", key: str, default: float) -> float:
    value = await get_config_value(db, key, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


async def invalidate_config_cache(redis: Any | None = None) -> None:
    """Clear local config caches and await Redis invalidation epoch bump when available."""
    global _observed_redis_epoch
    _clear_local_caches()
    client = _resolve_redis_client(redis)
    if client is not None and callable(getattr(client, "incr", None)):
        await _bump_redis_epoch(client)
    else:
        _observed_redis_epoch = None


def clear_config_cache() -> None:
    global _observed_redis_epoch
    _clear_local_caches()
    client = _resolve_redis_client()
    if client is not None and callable(getattr(client, "incr", None)):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _observed_redis_epoch = None
            return
        task = loop.create_task(_bump_redis_epoch(client))
        _pending_invalidation_tasks.add(task)
        task.add_done_callback(_pending_invalidation_tasks.discard)
    else:
        _observed_redis_epoch = None
