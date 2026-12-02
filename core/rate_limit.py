"""In-process rate limiting for HTTP clients and the public API.

The API limiter is per-process, which is appropriate for the initial single-node
SQLite deployment. A Redis-backed limiter can replace it without changing route
code.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    """Thread-safe-enough sliding window limiter keyed by an arbitrary string."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, *, now: float | None = None) -> bool:
        """Record a hit and return whether the caller is under the limit."""
        current = time.monotonic() if now is None else now
        hits = self._hits[key]
        cutoff = current - self.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(current)
        return True

    def reset(self) -> None:
        self._hits.clear()


class AsyncRateLimiter:
    """Async minimum-interval limiter used by polite external-source clients."""

    def __init__(self, min_interval_seconds: float) -> None:
        self.min_interval_seconds = min_interval_seconds
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self.min_interval_seconds - (now - self._last)
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


# External-source policies. Nominatim's usage policy allows at most 1 req/s;
# Overpass asks clients to avoid parallel heavy queries.
NOMINATIM_LIMITER = AsyncRateLimiter(1.1)
OVERPASS_LIMITER = AsyncRateLimiter(2.0)
WIKIMEDIA_LIMITER = AsyncRateLimiter(0.5)
