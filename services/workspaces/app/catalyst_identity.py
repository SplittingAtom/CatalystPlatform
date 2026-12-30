"""The Catalyst user id of a signed-in person (CAT-391).

A person has two ids, and they are different values:

  * the sign-in subject: the ``sub`` claim of the session token, which is all
    the BFF's ``CatalystUser`` carries. Catalyst stores it in
    ``users.supabase_id``.
  * the Catalyst user id: ``users.id``, which the api, compute and serving
    services call ``user.id``. Every owner is recorded with this one: a
    Runtime's ``owner_id``, a deployment's ``created_by`` / ``owner_id``, a
    deployment key's ``created_by``.

An owner check must therefore compare the Catalyst user id, never ``sub``.
The BFF has no user table of its own to map one to the other, so it asks the
api who the token belongs to (``GET /auth/me``): the same resolution, by the
same code, that produced the id the owner was recorded with.

Fail closed: any failure answers ``None``, and a caller must treat ``None``
as "not the owner". Nothing here reads an id from a request header, and
nothing falls back to the subject or to an email.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import httpx

from .http_client import get_client

logger = logging.getLogger(__name__)

CATALYST_API_URL = os.getenv("CATALYST_API_URL", "http://api:8000").rstrip("/")


async def catalyst_user_id(token: str, subject: str) -> Optional[str]:
    """The Catalyst user id (``users.id``) the session ``token`` belongs to,
    or ``None`` when it cannot be established.

    ``token`` is the session token the BFF has already validated and
    ``subject`` its ``sub`` claim. The api's answer is used only if it is
    about that same subject, so an answer about anybody else is refused.
    """
    if not token or not subject:
        return None
    try:
        resp = await get_client().get(
            f"{CATALYST_API_URL}/auth/me",
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(10.0, connect=5.0))
    except httpx.HTTPError:
        logger.warning("catalyst user id lookup failed: api unreachable")
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    user_id, answered_for = data.get("id"), data.get("supabase_id")
    if not isinstance(user_id, str) or not user_id:
        return None
    if not isinstance(answered_for, str) or answered_for.lower() != str(subject).lower():
        return None
    return user_id


def bearer_token(authorization: str) -> str:
    """The token of an ``Authorization: Bearer`` header, or ``""``."""
    if authorization.startswith("Bearer "):
        return authorization.removeprefix("Bearer ")
    return ""
