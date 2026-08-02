"""Per-key rate limiting (spec fb278c86 D11): default 50 RPS per key, hard
429 + Retry-After.

Valkey fixed-window counters (rl:{key_id}:{epoch_second}) so the limit holds
across router replicas; falls back to an in-process window if Valkey is
unavailable (fail-open to LOCAL enforcement, never to unlimited).
"""

from __future__ import annotations

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)


class RateLimiter:
    def __init__(self, *, valkey_host: str, valkey_port: int, valkey_db: int = 0):
        self._host = valkey_host
        self._port = valkey_port
        self._db = valkey_db
        self._client = None
        self._local: dict[tuple[str, int], int] = {}

    async def _valkey(self):
        if self._client is None:
            try:
                import redis.asyncio as aioredis
                self._client = aioredis.Redis(
                    host=self._host, port=self._port, db=self._db,
                    socket_connect_timeout=2, socket_timeout=2)
                await self._client.ping()
            except Exception as e:
                logger.warning("rate limiter Valkey unavailable (%s); "
                               "using per-replica windows", e)
                self._client = None
        return self._client

    async def allow(self, key_id: str, limit: int) -> bool:
        """True if this request fits the key's per-second budget."""
        if limit <= 0:
            return True
        second = int(time.time())
        client = await self._valkey()
        if client is not None:
            try:
                counter = f"rl:{key_id}:{second}"
                count = await client.incr(counter)
                if count == 1:
                    await client.expire(counter, 2)
                return int(count) <= limit
            except Exception as e:
                logger.warning("rate limiter Valkey error (%s); local fallback", e)
                self._client = None
        window = (key_id, second)
        # Drop stale windows so the dict never grows unbounded.
        self._local = {k: v for k, v in self._local.items() if k[1] >= second - 1}
        count = self._local.get(window, 0) + 1
        self._local = {**self._local, window: count}
        return count <= limit
