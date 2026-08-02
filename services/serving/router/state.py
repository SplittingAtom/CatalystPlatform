"""Router config cache (spec fb278c86 D10).

Snapshot of every deployment (path → target, auth mode, signature, keys)
pulled from the control plane's /internal/serving/router-config. Short TTL
plus event-driven invalidation: a background task follows the
``events:serving`` stream (Event Hub Valkey DB) and drops the cache on any
serving.* event, so key revocation and traffic flips propagate immediately.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


class RouterConfig:
    """Immutable view over one config snapshot."""

    def __init__(self, snapshot: dict):
        self.deployments_by_path: dict[str, dict] = {}
        self.keys_by_hash: dict[str, dict] = {}
        # Second credential class (phase 3, D13): instance-bound serving
        # tokens, workspace-scoped, indexed by hash like deployment keys.
        self.instance_tokens_by_hash: dict[str, dict] = {
            t["token_hash"]: t for t in snapshot.get("instance_tokens", [])}
        for d in snapshot.get("deployments", []):
            sig = d.get("signature")
            if isinstance(sig, str):
                try:
                    sig = json.loads(sig)
                except json.JSONDecodeError:
                    sig = None
            entry = {**d, "signature": sig}
            self.deployments_by_path[d["path"]] = entry
            for k in d.get("keys", []):
                self.keys_by_hash[k["key_hash"]] = {
                    **k, "deployment_id": d["id"], "path": d["path"]}


class ConfigCache:
    def __init__(self, *, control_plane_url: str, internal_token: str,
                 ttl_seconds: float = 30.0):
        self._url = control_plane_url.rstrip("/")
        self._token = internal_token
        self._ttl = ttl_seconds
        self._config: Optional[RouterConfig] = None
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()
        self._listener_task: Optional[asyncio.Task] = None

    async def get(self) -> RouterConfig:
        if self._config is not None and (time.monotonic() - self._fetched_at) < self._ttl:
            return self._config
        async with self._lock:
            if self._config is not None and (time.monotonic() - self._fetched_at) < self._ttl:
                return self._config
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    resp = await client.get(
                        f"{self._url}/internal/serving/router-config",
                        headers={"X-Internal-Token": self._token})
                resp.raise_for_status()
                self._config = RouterConfig(resp.json())
                self._fetched_at = time.monotonic()
            except Exception as e:
                if self._config is None:
                    raise
                # Serve stale config over failing hard; the TTL retries.
                logger.warning("config refresh failed, serving stale: %s", e)
                self._fetched_at = time.monotonic()
            return self._config

    def invalidate(self) -> None:
        self._fetched_at = 0.0

    def start_event_listener(self, *, valkey_host: str, valkey_port: int,
                             valkey_db: int, stream: str = "events:serving") -> None:
        """Follow the serving event stream; any event invalidates the cache
        (revocation and traffic flips must not wait out the TTL)."""
        async def listen() -> None:
            import redis.asyncio as aioredis
            while True:
                try:
                    client = aioredis.Redis(
                        host=valkey_host, port=valkey_port, db=valkey_db,
                        decode_responses=True)
                    last_id = "$"
                    while True:
                        entries = await client.xread({stream: last_id}, block=15000)
                        for _stream, items in entries or []:
                            for entry_id, _fields in items:
                                last_id = entry_id
                            if items:
                                self.invalidate()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.warning("event listener reconnecting: %s", e)
                    await asyncio.sleep(5)

        self._listener_task = asyncio.create_task(listen())


def resolve_deployment(config: RouterConfig, workspace: str, project: str,
                       model: str) -> Optional[dict[str, Any]]:
    return config.deployments_by_path.get(f"{workspace}/{project}/{model}")
