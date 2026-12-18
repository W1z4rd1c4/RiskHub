from __future__ import annotations

import hashlib
import math
import time
import uuid
import weakref
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from redis.exceptions import NoScriptError

RateLimitCheck = tuple[str, str, int, int]


@lru_cache(maxsize=256)
def _bucket_digest(bucket: str) -> str:
    return hashlib.sha256(bucket.encode("utf-8")).hexdigest()


def _lua_sha1(lua_source: str) -> str:
    return hashlib.sha1(lua_source.encode("utf-8"), usedforsecurity=False).hexdigest()


async def _eval_cached_lua(
    redis: Any,
    sha_cache: weakref.WeakKeyDictionary[object, str],
    lua_source: str,
    default_sha: str,
    keys: Sequence[str],
    args: Sequence[int | str],
) -> Any:
    evalsha = getattr(redis, "evalsha", None)
    script_load = getattr(redis, "script_load", None)
    if callable(evalsha) and callable(script_load):
        try:
            sha = sha_cache.get(redis) or default_sha
        except TypeError:
            sha = default_sha
        try:
            return await evalsha(sha, len(keys), *keys, *args)
        except NoScriptError:
            loaded = await script_load(lua_source)
            loaded_sha = loaded.decode("utf-8") if isinstance(loaded, bytes) else str(loaded)
            try:
                sha_cache[redis] = loaded_sha
            except TypeError:
                pass
            return await evalsha(loaded_sha, len(keys), *keys, *args)

    register_script = getattr(redis, "register_script", None)
    if callable(register_script):
        script = register_script(lua_source)
        return await script(keys=list(keys), args=list(args))

    return await redis.eval(lua_source, len(keys), *keys, *args)


@dataclass
class RateLimitState:
    """Tracks bounded in-memory rate limit state for an IP/path key."""

    requests: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0
    last_seen: float = 0.0


class InMemoryRateLimitBackend:
    MAX_STATE_KEYS = 10000
    STATE_TTL_SECONDS = 600

    def __init__(self) -> None:
        self.state: dict[str, RateLimitState] = {}
        self._last_eviction = time.time()

    def _clean_old_requests(self, state: RateLimitState, *, window: int, now: float) -> None:
        cutoff = now - window
        while state.requests and state.requests[0] <= cutoff:
            state.requests.popleft()

    def _evict_stale_entries(self, *, now: float) -> None:
        if now - self._last_eviction < 60:
            return
        self._last_eviction = now

        cutoff = now - self.STATE_TTL_SECONDS
        stale_keys = [key for key, value in self.state.items() if value.last_seen < cutoff]
        for key in stale_keys:
            del self.state[key]

        if len(self.state) > self.MAX_STATE_KEYS:
            sorted_keys = sorted(self.state.keys(), key=lambda key: self.state[key].last_seen)
            for key in sorted_keys[: len(self.state) - self.MAX_STATE_KEYS]:
                del self.state[key]

    def check(
        self,
        *,
        client_ip: str,
        path: str,
        max_requests: int,
        window: int,
        now: float,
    ) -> tuple[bool, int]:
        allowed, retry_after, _ = self.check_multi(
            ((client_ip, path, max_requests, window),),
            now=now,
        )
        return allowed, retry_after

    def check_multi(
        self,
        checks: Sequence[RateLimitCheck],
        *,
        now: float,
    ) -> tuple[bool, int, int]:
        """Atomically evaluate multiple buckets; only record timestamps when all pass."""
        self._evict_stale_entries(now=now)
        states: list[RateLimitState] = []

        for index, (client_ip, path, max_requests, window) in enumerate(checks):
            key = f"{client_ip}:{path}"
            state = self.state.setdefault(key, RateLimitState())
            state.last_seen = now
            self._clean_old_requests(state, window=window, now=now)

            if state.blocked_until > now:
                return False, max(0, math.ceil(state.blocked_until - now)), index

            if len(state.requests) >= max_requests:
                if state.requests:
                    oldest_request = state.requests[0]
                    state.blocked_until = oldest_request + window
                    retry_after = max(0, math.ceil(state.blocked_until - now))
                else:
                    retry_after = max(0, window)
                return False, retry_after, index

            states.append(state)

        for state in states:
            state.requests.append(now)
        return True, 0, -1


class RedisRateLimitBackend:
    _REDIS_LUA = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local member = ARGV[2]
    local window = tonumber(ARGV[3])
    local limit = tonumber(ARGV[4])
    local expire = tonumber(ARGV[5])

    redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
    local count = redis.call('ZCARD', key)
    if count >= limit then
      local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
      local oldestTs = tonumber(oldest[2])
      local retry = 0
      if oldestTs ~= nil then
        retry = math.ceil((oldestTs + window - now) / 1000)
        if retry < 0 then retry = 0 end
      end
      return {0, retry}
    end

    redis.call('ZADD', key, now, member)
    redis.call('EXPIRE', key, expire)
    return {1, 0}
    """

    _REDIS_MULTI_LUA = """
    local now = tonumber(ARGV[1])
    local member = ARGV[2]
    local n = #KEYS

    for i = 1, n do
      local key = KEYS[i]
      local base = 2 + (i - 1) * 3
      local window = tonumber(ARGV[base + 1])
      local limit = tonumber(ARGV[base + 2])
      redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
      local count = redis.call('ZCARD', key)
      if count >= limit then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local oldestTs = tonumber(oldest[2])
        local retry = 0
        if oldestTs ~= nil then
          retry = math.ceil((oldestTs + window - now) / 1000)
          if retry < 0 then retry = 0 end
        end
        return {0, retry, i}
      end
    end

    for i = 1, n do
      local key = KEYS[i]
      local base = 2 + (i - 1) * 3
      local expire = tonumber(ARGV[base + 3])
      redis.call('ZADD', key, now, member)
      redis.call('EXPIRE', key, expire)
    end

    return {1, 0, 0}
    """

    _REDIS_LUA_SHA = _lua_sha1(_REDIS_LUA)
    _REDIS_MULTI_LUA_SHA = _lua_sha1(_REDIS_MULTI_LUA)

    def __init__(self) -> None:
        self._single_script_shas: weakref.WeakKeyDictionary[object, str] = weakref.WeakKeyDictionary()
        self._multi_script_shas: weakref.WeakKeyDictionary[object, str] = weakref.WeakKeyDictionary()

    async def check(
        self,
        *,
        redis: Any,
        redis_key_prefix: str,
        client_ip: str,
        path: str,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        now_ms = int(time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        expire_seconds = int(window_seconds + 5)
        member = f"{now_ms}:{uuid.uuid4().hex}"
        key = f"{redis_key_prefix}:{client_ip}:{_bucket_digest(path)}"

        result = await _eval_cached_lua(
            redis,
            self._single_script_shas,
            self._REDIS_LUA,
            self._REDIS_LUA_SHA,
            [key],
            [now_ms, member, window_ms, max_requests, expire_seconds],
        )
        return bool(result[0]), int(result[1])

    async def check_rate_limits_multi(
        self,
        *,
        redis: Any,
        redis_key_prefix: str,
        checks: Sequence[RateLimitCheck],
    ) -> tuple[bool, int, int]:
        """Atomically check 1..N rate-limit buckets in one Redis EVALSHA round-trip."""
        if not checks:
            return True, 0, -1
        if len(checks) == 1:
            identity, bucket, max_requests, window_seconds = checks[0]
            allowed, retry_after = await self.check(
                redis=redis,
                redis_key_prefix=redis_key_prefix,
                client_ip=identity,
                path=bucket,
                max_requests=max_requests,
                window_seconds=window_seconds,
            )
            return allowed, retry_after, -1 if allowed else 0

        now_ms = int(time.time() * 1000)
        member = f"{now_ms}:{uuid.uuid4().hex}"
        keys: list[str] = []
        args: list[int | str] = [now_ms, member]
        for identity, bucket, max_requests, window_seconds in checks:
            keys.append(f"{redis_key_prefix}:{identity}:{_bucket_digest(bucket)}")
            args.append(int(window_seconds * 1000))
            args.append(int(max_requests))
            args.append(int(window_seconds + 5))

        result = await _eval_cached_lua(
            redis,
            self._multi_script_shas,
            self._REDIS_MULTI_LUA,
            self._REDIS_MULTI_LUA_SHA,
            keys,
            args,
        )

        allowed = bool(result[0])
        retry_after = int(result[1])
        if allowed:
            return True, 0, -1
        if len(result) >= 3 and int(result[2]) >= 1:
            denied_index = min(int(result[2]) - 1, len(checks) - 1)
        else:
            denied_index = 0
        return False, retry_after, denied_index
