"""Fixed-window rate limiters: in Redis for production, in memory for tests and local runs."""

from __future__ import annotations

import time
from typing import Protocol

from redis.asyncio import Redis


class RateLimiter(Protocol):
    async def hit(self, key: str, limit: int, window: int) -> bool:
        """Count one event. True if it is within `limit` events per `window` seconds."""
        ...


class MemoryLimiter:
    def __init__(self) -> None:
        self._windows: dict[str, tuple[int, float]] = {}

    async def hit(self, key: str, limit: int, window: int) -> bool:
        now = time.monotonic()
        count, reset_at = self._windows.get(key, (0, 0.0))
        if now >= reset_at:
            count, reset_at = 0, now + window
        count += 1
        self._windows[key] = (count, reset_at)
        if len(self._windows) > 50_000:  # drop expired windows so memory cannot grow forever
            self._windows = {k: v for k, v in self._windows.items() if v[1] > now}
        return count <= limit


class RedisLimiter:
    def __init__(self, redis: Redis, prefix: str = "rl:") -> None:
        self._redis = redis
        self._prefix = prefix

    async def hit(self, key: str, limit: int, window: int) -> bool:
        name = self._prefix + key
        # INCR and EXPIRE NX in one transaction: the key always gets a TTL, so it cannot stick.
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(name)
            pipe.expire(name, window, nx=True)
            count, _ = await pipe.execute()
        return int(count) <= limit
