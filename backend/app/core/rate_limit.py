"""Sliding-window rate limiter.

Uses Redis when available; falls back to an in-process store so local
development works without Redis installed.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque

from app.core.config import settings


class RateLimiter:
    def __init__(self) -> None:
        self._memory: dict[str, deque[float]] = defaultdict(deque)
        self._redis = None
        try:
            import redis

            self._redis = redis.Redis.from_url(
                settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1
            )
            self._redis.ping()
        except Exception:  # noqa: BLE001 - Redis is optional in Phase 1
            self._redis = None

    @property
    def backend(self) -> str:
        return "redis" if self._redis else "memory"

    def hit(self, key: str, *, limit: int, window_seconds: int = 60) -> int:
        """Record a hit. Returns remaining quota, or -1 when exhausted."""
        now = time.time()
        if self._redis is not None:
            try:
                pipe = self._redis.pipeline()
                rkey = f"rl:{key}"
                pipe.zremrangebyscore(rkey, 0, now - window_seconds)
                pipe.zadd(rkey, {f"{now}": now})
                pipe.zcard(rkey)
                pipe.expire(rkey, window_seconds + 5)
                count = pipe.execute()[2]
                return limit - int(count)
            except Exception:  # noqa: BLE001 - degrade to memory
                self._redis = None

        bucket = self._memory[key]
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        bucket.append(now)
        return limit - len(bucket)


rate_limiter = RateLimiter()
