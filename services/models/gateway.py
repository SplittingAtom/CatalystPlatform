"""Thin client for the LiteLLM gateway (catalyst-models).

The adapter is the only consumer of the gateway's admin surface; the master
key never leaves this service. Responses are reduced to the fields the
catalog needs — provider credentials references are never forwarded.
"""

import logging
import os

import httpx

logger = logging.getLogger(__name__)

DEFAULT_GATEWAY_URL = "http://catalyst-models"


class GatewayClient:
    def __init__(self, base_url: str | None = None, master_key: str | None = None,
                 timeout: float = 10.0):
        self._base_url = (base_url or os.getenv("MODELS_GATEWAY_URL", DEFAULT_GATEWAY_URL)).rstrip("/")
        self._master_key = master_key or os.getenv("LITELLM_MASTER_KEY", "")
        self._timeout = timeout

    @property
    def base_url(self) -> str:
        return self._base_url

    async def model_info(self) -> list[dict]:
        """Registered routes with their backing model, reduced to safe fields."""
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.get(
                f"{self._base_url}/model/info",
                headers={"Authorization": f"Bearer {self._master_key}"},
            )
        resp.raise_for_status()
        entries = resp.json().get("data", [])
        reduced = []
        for e in entries:
            params = e.get("litellm_params") or {}
            reduced.append({
                "model_name": e.get("model_name", ""),
                "backing_model": str(params.get("model", "")),
            })
        return reduced

    async def alive(self) -> bool:
        """Gateway liveliness (shallow — does not probe the upstream provider)."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(f"{self._base_url}/health/liveliness")
            return resp.status_code == 200
        except httpx.HTTPError as e:
            logger.warning("gateway liveliness check failed: %s", e)
            return False

    # -- virtual key management (master-key-scoped admin surface) ----------

    def _admin_headers(self) -> dict:
        return {"Authorization": f"Bearer {self._master_key}"}

    async def generate_key(
        self, *, alias: str, tpm_limit: int, rpm_limit: int,
        metadata: dict, duration: str | None = None,
    ) -> str:
        """Mint a LiteLLM virtual key; return the raw key string.

        The raw key is returned to the caller and never persisted — the
        adapter tracks keys by their stable ``alias`` only.
        """
        body: dict = {
            "key_alias": alias,
            "tpm_limit": tpm_limit,
            "rpm_limit": rpm_limit,
            "metadata": metadata,
        }
        if duration:
            body["duration"] = duration
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/key/generate", headers=self._admin_headers(), json=body)
        resp.raise_for_status()
        return resp.json()["key"]

    async def delete_key_alias(self, alias: str) -> None:
        """Revoke a virtual key by its alias (idempotent)."""
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/key/delete", headers=self._admin_headers(),
                json={"key_aliases": [alias]})
        resp.raise_for_status()
