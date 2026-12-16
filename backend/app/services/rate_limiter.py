"""Rate limiting and TTL caching helpers to respect public OSM/OSRM usage policies."""

import asyncio
import time
from typing import Any


class AsyncRateLimiter:
    """Simple per-key minimum interval rate limiter for polite upstream API calls."""

    def __init__(self, min_interval_seconds: float = 1.05) -> None:
        self._min_interval = min_interval_seconds
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_call: dict[str, float] = {}

    async def wait(self, key: str) -> None:
        """Wait if needed so calls for `key` respect the minimum interval."""
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            last = self._last_call.get(key, 0.0)
            wait_for = self._min_interval - (now - last)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_call[key] = time.monotonic()


class TTLCache:
    """In-memory TTL cache with bounded size."""

    def __init__(self, default_ttl_seconds: int = 300, max_entries: int = 256) -> None:
        self._ttl = default_ttl_seconds
        self._max_entries = max_entries
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        """Return cached value if present and unexpired, else None."""
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        """Store value with TTL and evict oldest item if cache exceeds capacity."""
        if len(self._store) >= self._max_entries:
            oldest_key = next(iter(self._store))
            self._store.pop(oldest_key, None)
        ttl = self._ttl if ttl_seconds is None else ttl_seconds
        self._store[key] = (time.monotonic() + ttl, value)


rate_limiter = AsyncRateLimiter(min_interval_seconds=1.05)
api_cache = TTLCache(default_ttl_seconds=300, max_entries=256)
