"""Small in-process TTL cache for short-lived aggregate API responses."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from copy import deepcopy
from threading import Lock
from time import monotonic
from typing import Generic, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Simple bounded TTL cache for per-process API response memoization."""

    def __init__(
        self,
        *,
        ttl_seconds: int,
        max_entries: int,
        copy_on_access: bool = True,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._copy_on_access = copy_on_access
        self._entries: OrderedDict[object, tuple[float, T]] = OrderedDict()
        self._lock = Lock()

    def get(self, key: object) -> T | None:
        now = monotonic()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            expires_at, value = item
            if expires_at <= now:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
        return deepcopy(value) if self._copy_on_access else value

    def set(self, key: object, value: T) -> T:
        now = monotonic()
        expires_at = now + self._ttl_seconds
        cached_value = deepcopy(value) if self._copy_on_access else value
        with self._lock:
            self._entries[key] = (expires_at, cached_value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return value

    def invalidate(self, key: object) -> bool:
        with self._lock:
            return self._entries.pop(key, None) is not None

    def invalidate_where(self, predicate: Callable[[object], bool]) -> int:
        with self._lock:
            keys_to_remove = [key for key in self._entries if predicate(key)]
            for key in keys_to_remove:
                self._entries.pop(key, None)
            return len(keys_to_remove)

    def invalidate_user(self, user_id: int) -> int:
        """Evict all entries keyed with permission-sensitive tuples starting with ``user_id``."""
        return self.invalidate_where(lambda key: isinstance(key, tuple) and len(key) > 0 and key[0] == user_id)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def expire_all(self) -> None:
        now = monotonic() - 1
        with self._lock:
            for key, (_, value) in list(self._entries.items()):
                self._entries[key] = (now, value)
