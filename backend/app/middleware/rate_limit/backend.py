from __future__ import annotations

import hashlib
import math
import time
import uuid
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from weakref import WeakKeyDictionary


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

    def check_many(
        self,
        *,
        checks: Sequence[tuple[str, str, int, int]],
        now: float,
    ) -> tuple[bool, int, int]:
        """Atomically check all buckets before recording the request in any bucket."""
        self._evict_stale_entries(now=now)
        resolved_states: list[RateLimitState] = []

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
                    retry_after = max(0, int(window))
                return False, retry_after, index

            resolved_states.append(state)

        for state in resolved_states:
            state.requests.append(now)
        return True, 0, -1

    def check(
        self,
        *,
        client_ip: str,
        path: str,
        max_requests: int,
        window: int,
        now: float,
    ) -> tuple[bool, int]:
        allowed, retry_after, _ = self.check_many(
            checks=((client_ip, path, max_requests, window),),
            now=now,
        )
        return allowed, retry_after


class RedisRateLimitBackend:
    _REDIS_LUA = """
    local now = tonumber(ARGV[1])
    local member = ARGV[2]
    local num_keys = #KEYS

    for i = 1, num_keys do
      local key = KEYS[i]
      local base = 2 + (i - 1) * 3
      local window = tonumber(ARGV[base + 1])
      local limit = tonumber(ARGV[base + 2])

      redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
      local count = redis.call('ZCARD', key)
      if count >= limit then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local retry = 0
        if oldest[2] ~= nil then
          local oldestTs = tonumber(oldest[2])
          retry = math.ceil((oldestTs + window - now) / 1000)
          if retry < 0 then retry = 0 end
        end
        return {0, retry, i}
      end
    end

    for i = 1, num_keys do
      local key = KEYS[i]
      local base = 2 + (i - 1) * 3
      local expire = tonumber(ARGV[base + 3])
      redis.call('ZADD', key, now, member)
      redis.call('EXPIRE', key, expire)
    end

    return {1, 0, 0}
    """

    def __init__(self) -> None:
        self._registered_scripts: WeakKeyDictionary[Any, Any] = WeakKeyDictionary()

    def _get_registered_script(self, redis: Any) -> Any | None:
        register = getattr(redis, "register_script", None)
        if not callable(register):
            return None
        try:
            script = self._registered_scripts.get(redis)
            if script is None:
                script = register(self._REDIS_LUA)
                self._registered_scripts[redis] = script
            return script
        except TypeError:
            return register(self._REDIS_LUA)

    async def check_many(
        self,
        *,
        redis: Any,
        redis_key_prefix: str,
        checks: Sequence[tuple[str, str, int, int]],
    ) -> tuple[bool, int, int]:
        """Atomically check and update multiple sliding-window buckets in one Redis round-trip."""
        now_ms = int(time.time() * 1000)
        member = f"{now_ms}:{uuid.uuid4().hex}"
        keys: list[str] = []
        args: list[object] = [now_ms, member]
        for client_ip, path, max_requests, window_seconds in checks:
            bucket_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
            keys.append(f"{redis_key_prefix}:{client_ip}:{bucket_digest}")
            args.extend(
                (
                    int(window_seconds * 1000),
                    int(max_requests),
                    int(window_seconds + 5),
                )
            )

        script = self._get_registered_script(redis)
        if script is not None:
            raw_result = await script(keys=keys, args=args)
        else:
            raw_result = await redis.eval(self._REDIS_LUA, len(keys), *keys, *args)

        if len(raw_result) >= 3:
            allowed, retry_after, failed_bucket_1based = raw_result[0], raw_result[1], int(raw_result[2])
            failed_index = failed_bucket_1based - 1 if failed_bucket_1based > 0 else -1
        else:
            allowed, retry_after = raw_result[0], raw_result[1]
            failed_index = 0 if not allowed else -1
        return bool(allowed), int(retry_after), failed_index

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
        allowed, retry_after, _ = await self.check_many(
            redis=redis,
            redis_key_prefix=redis_key_prefix,
            checks=((client_ip, path, max_requests, window_seconds),),
        )
        return allowed, retry_after
