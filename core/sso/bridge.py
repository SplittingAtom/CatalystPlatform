"""GoTrue session bridge (spec §3; proven on v2.143 in CAT-297).

1. Ensure a GoTrue user exists for the app user (no password, email confirmed)
   and that its email equals the app user's.
2. ``POST /admin/generate_link {"type":"magiclink"}`` (service key) -> hashed
   token; no email is sent.
3. ``POST /verify {"type":"magiclink","token_hash"}`` (anon key) -> session.

The magic-link token never leaves this process and is never logged.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

import httpx

from core.sso.errors import SsoFlowError

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 15.0

ClientFactory = Callable[[], httpx.AsyncClient]


def _default_factory() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=_TIMEOUT_SECONDS, follow_redirects=False)


class GoTrueBridge:
    def __init__(self, url: str, anon_key: str, service_key: str,
                 client_factory: ClientFactory = _default_factory) -> None:
        self._url = url.rstrip("/")
        self._anon_key = anon_key
        self._service_key = service_key
        self._factory = client_factory

    @classmethod
    def from_settings(cls) -> "GoTrueBridge":
        from core.identity.supabase_provider import get_supabase_client

        client = get_supabase_client()
        return cls(client.url, client.anon_key, client.service_key)

    def _admin_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._service_key}", "apikey": self._service_key,
                "Content-Type": "application/json"}

    async def _call(self, method: str, path: str, *, headers: dict[str, str],
                    json_body: Optional[dict[str, Any]] = None,
                    params: Optional[dict[str, Any]] = None) -> httpx.Response:
        try:
            async with self._factory() as client:
                return await client.request(method, f"{self._url}{path}", headers=headers,
                                            json=json_body, params=params)
        except httpx.HTTPError:
            logger.error("GoTrue unreachable during SSO bridge (%s)", path.split("?")[0])
            raise SsoFlowError("sign_in_failed") from None

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            return None

    async def get_user(self, gotrue_id: str) -> Optional[dict[str, Any]]:
        response = await self._call("GET", f"/admin/users/{gotrue_id}", headers=self._admin_headers())
        body = self._json(response)
        return body if response.status_code == 200 and isinstance(body, dict) else None

    async def create_user(self, email: str, display_name: Optional[str]) -> str:
        """A password-less, confirmed GoTrue user; returns its id."""
        response = await self._call(
            "POST", "/admin/users", headers=self._admin_headers(),
            json_body={"email": email, "email_confirm": True,
                       "user_metadata": {"display_name": display_name or ""}})
        body = self._json(response)
        if response.status_code not in (200, 201) or not isinstance(body, dict) or not body.get("id"):
            logger.error("GoTrue refused SSO user creation (HTTP %s)", response.status_code)
            raise SsoFlowError("sign_in_failed")
        return str(body["id"])

    async def update_email(self, gotrue_id: str, email: str) -> None:
        response = await self._call("PUT", f"/admin/users/{gotrue_id}", headers=self._admin_headers(),
                                    json_body={"email": email, "email_confirm": True})
        if response.status_code != 200:
            logger.error("GoTrue refused SSO email update (HTTP %s)", response.status_code)
            raise SsoFlowError("sign_in_failed")

    async def create_session(self, email: str) -> dict[str, Any]:
        """A fresh GoTrue session (access + refresh token) for ``email``."""
        response = await self._call("POST", "/admin/generate_link", headers=self._admin_headers(),
                                    json_body={"type": "magiclink", "email": email})
        body = self._json(response)
        hashed = body.get("hashed_token") if isinstance(body, dict) else None
        if not hashed and isinstance(body, dict) and isinstance(body.get("properties"), dict):
            hashed = body["properties"].get("hashed_token")
        if response.status_code != 200 or not isinstance(hashed, str) or not hashed:
            logger.error("GoTrue generate_link failed (HTTP %s)", response.status_code)
            raise SsoFlowError("sign_in_failed")
        response = await self._call(
            "POST", "/verify", headers={"apikey": self._anon_key, "Content-Type": "application/json"},
            json_body={"type": "magiclink", "token_hash": hashed})
        session = self._json(response)
        if (response.status_code != 200 or not isinstance(session, dict)
                or not session.get("access_token") or not session.get("refresh_token")):
            logger.error("GoTrue verify failed (HTTP %s)", response.status_code)
            raise SsoFlowError("sign_in_failed")
        return session
