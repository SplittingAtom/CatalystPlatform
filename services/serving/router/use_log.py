"""Which deployments were called, and by which Runtimes (CAT-400).

Kept in memory and reported to the control plane every minute, like the
last-used times of keys. A report that fails is kept for the next one, so a
control plane that restarts loses nothing; the ids are few.
"""

from __future__ import annotations

import logging
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


class UseLog:

    def __init__(self) -> None:
        self.deployments: set[str] = set()
        self.instances: set[tuple[str, str]] = set()   # (deployment id, token id)

    def saw(self, deployment: dict, key: Optional[dict]) -> None:
        """An authenticated request to ``deployment``."""
        self.deployments.add(deployment["id"])
        if (key or {}).get("kind") == "instance_token":
            self.instances.add((deployment["id"], key["id"]))

    async def report(self, control_plane_url: str, internal_token: str) -> bool:
        deployments, self.deployments = self.deployments, set()
        instances, self.instances = self.instances, set()
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    f"{control_plane_url}/internal/serving/use",
                    json={"deployment_ids": sorted(deployments),
                          "instance_calls": sorted(instances)},
                    headers={"X-Internal-Token": internal_token})
            resp.raise_for_status()
            return True
        except Exception as e:
            self.deployments |= deployments
            self.instances |= instances
            logger.warning("use report failed, kept for the next one: %s", type(e).__name__)
            return False
