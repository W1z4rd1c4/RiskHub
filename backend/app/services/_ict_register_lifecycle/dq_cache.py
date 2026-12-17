"""Short-lived, revision-aware caches for register-global DQ and committee evaluations."""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ActivityEntityType, ActivityLog
from app.services._ict_register_reference.parameters import (
    IctWorkbookParameterSet,
    load_ict_workbook_parameter_set,
)

from .committee import IctRegisterCommittee, derive_ict_register_committee
from .derivation_inputs import load_ict_register_committee_graph, load_ict_register_dq_graph
from .dq import (
    DQ_CHECK_CATALOG,
    PRODUCTION_INERT_REASONS,
    IctRegisterDqResult,
    derive_ict_register_dq,
)

DQ_CACHE_TTL_SECONDS = 15.0
COMMITTEE_CACHE_TTL_SECONDS = 15.0
_MAX_CACHE_REVISIONS = 8
_MAX_REVISION_LOCKS = 32
_RELEVANT_ACTIVITY_TYPES = (
    ActivityEntityType.PROCESS,
    ActivityEntityType.PROCESS_LINK,
    ActivityEntityType.ASSET,
    ActivityEntityType.ASSET_LINK,
    ActivityEntityType.VENDOR,
    ActivityEntityType.VENDOR_LINK,
    ActivityEntityType.VENDOR_CONTRACT,
    ActivityEntityType.VENDOR_SUB_OUTSOURCING,
    ActivityEntityType.RISK,
    ActivityEntityType.RISK_LINK,
    ActivityEntityType.APPROVAL,
    ActivityEntityType.CONFIG,
)
_COMMITTEE_ACTIVITY_TYPES = (
    *_RELEVANT_ACTIVITY_TYPES,
    ActivityEntityType.THREAT,
    ActivityEntityType.THREAT_LINK,
)
DQ_CATALOG_VERSION = hashlib.sha256(
    repr((DQ_CHECK_CATALOG, tuple(PRODUCTION_INERT_REASONS.items()))).encode("utf-8")
).hexdigest()

_RevisionKey = tuple[int, int, int, str, str, str]


@dataclass(frozen=True)
class _CacheEntry:
    expires_at: float
    result: IctRegisterDqResult


@dataclass(frozen=True)
class _CommitteeCacheEntry:
    expires_at: float
    result: IctRegisterCommittee


_cache: dict[_RevisionKey, _CacheEntry] = {}
_revision_locks: dict[_RevisionKey, asyncio.Lock] = {}
_committee_cache: dict[_RevisionKey, _CommitteeCacheEntry] = {}
_committee_revision_locks: dict[_RevisionKey, asyncio.Lock] = {}


def clear_caches() -> None:
    """Clear both DQ and committee revision caches and single-flight locks."""
    _cache.clear()
    _revision_locks.clear()
    _committee_cache.clear()
    _committee_revision_locks.clear()


def _parameter_values_digest(parameter_set: IctWorkbookParameterSet) -> str:
    canonical = tuple(
        sorted((name, type(value).__name__, str(value)) for name, value in parameter_set.values.items())
    )
    return hashlib.sha256(repr(canonical).encode("utf-8")).hexdigest()


async def _activity_revision(
    db: AsyncSession,
    entity_types: tuple[ActivityEntityType, ...],
) -> tuple[int, int]:
    row = (
        await db.execute(
            select(func.max(ActivityLog.id), func.count(ActivityLog.id)).where(
                ActivityLog.entity_type.in_(entity_types)
            )
        )
    ).one()
    return int(row[0] or 0), int(row[1] or 0)


async def _revision_key(
    db: AsyncSession,
) -> tuple[_RevisionKey, IctWorkbookParameterSet]:
    parameter_set = await load_ict_workbook_parameter_set(db)
    maximum_activity_id, activity_count = await _activity_revision(db, _RELEVANT_ACTIVITY_TYPES)
    bind = db.get_bind()
    return (
        (
            id(bind),
            maximum_activity_id,
            activity_count,
            parameter_set.version,
            _parameter_values_digest(parameter_set),
            DQ_CATALOG_VERSION,
        ),
        parameter_set,
    )


async def _committee_revision_key(
    db: AsyncSession,
) -> tuple[_RevisionKey, IctWorkbookParameterSet]:
    parameter_set = await load_ict_workbook_parameter_set(db)
    maximum_activity_id, activity_count = await _activity_revision(db, _COMMITTEE_ACTIVITY_TYPES)
    bind = db.get_bind()
    return (
        (
            id(bind),
            maximum_activity_id,
            activity_count,
            parameter_set.version,
            _parameter_values_digest(parameter_set),
            DQ_CATALOG_VERSION,
        ),
        parameter_set,
    )


def _prune(now: float) -> None:
    for key, entry in tuple(_cache.items()):
        if entry.expires_at <= now:
            _cache.pop(key, None)
    while len(_cache) > _MAX_CACHE_REVISIONS:
        oldest_key = min(_cache, key=lambda key: _cache[key].expires_at)
        _cache.pop(oldest_key, None)
    if len(_revision_locks) > _MAX_REVISION_LOCKS:
        for key, lock in tuple(_revision_locks.items()):
            if len(_revision_locks) <= _MAX_REVISION_LOCKS:
                break
            if key not in _cache and not lock.locked():
                _revision_locks.pop(key, None)


def _prune_committee(now: float) -> None:
    for key, entry in tuple(_committee_cache.items()):
        if entry.expires_at <= now:
            _committee_cache.pop(key, None)
    while len(_committee_cache) > _MAX_CACHE_REVISIONS:
        oldest_key = min(_committee_cache, key=lambda key: _committee_cache[key].expires_at)
        _committee_cache.pop(oldest_key, None)
    if len(_committee_revision_locks) > _MAX_REVISION_LOCKS:
        for key, lock in tuple(_committee_revision_locks.items()):
            if len(_committee_revision_locks) <= _MAX_REVISION_LOCKS:
                break
            if key not in _committee_cache and not lock.locked():
                _committee_revision_locks.pop(key, None)


async def get_cached_global_dq_result(db: AsyncSession) -> IctRegisterDqResult:
    """Return one immutable global result per activity/catalog revision."""
    key, parameter_set = await _revision_key(db)
    now = time.monotonic()
    _prune(now)
    cached = _cache.get(key)
    if cached is not None:
        return cached.result

    lock = _revision_locks.setdefault(key, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        cached = _cache.get(key)
        if cached is not None and cached.expires_at > now:
            return cached.result

        graph = await load_ict_register_dq_graph(db)
        result = derive_ict_register_dq(graph, parameter_set)
        completed_at = time.monotonic()
        _cache[key] = _CacheEntry(
            expires_at=completed_at + DQ_CACHE_TTL_SECONDS,
            result=result,
        )
        _prune(completed_at)
        return result


async def get_cached_global_committee_result(db: AsyncSession) -> IctRegisterCommittee:
    """Return one immutable committee result per activity/catalog revision."""
    key, parameter_set = await _committee_revision_key(db)
    now = time.monotonic()
    _prune_committee(now)
    cached = _committee_cache.get(key)
    if cached is not None:
        return cached.result

    lock = _committee_revision_locks.setdefault(key, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        cached = _committee_cache.get(key)
        if cached is not None and cached.expires_at > now:
            return cached.result

        committee_graph = await load_ict_register_committee_graph(db)
        result = derive_ict_register_committee(committee_graph, parameter_set)
        completed_at = time.monotonic()
        _committee_cache[key] = _CommitteeCacheEntry(
            expires_at=completed_at + COMMITTEE_CACHE_TTL_SECONDS,
            result=result,
        )
        _prune_committee(completed_at)
        return result
