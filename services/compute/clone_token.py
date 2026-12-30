"""Clone tokens for Project-scoped Runtimes (WS b4378503).

Forgejo refuses anonymous clones, so a Runtime created with ``project_clone_url``
and no ``project_git_token`` used to start empty. After the membership gate has
passed, compute mints a short-lived ``read:repository`` token for the caller's
OWN shadow user (so it can read exactly what they can), pruning that user's
``catalyst-clone-*`` tokens older than 24 h first. Best effort: missing admin
basic credentials or any Forgejo failure degrade to the old behaviour (no
token). The token is never logged and never returned.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, AsyncIterator, Optional

from urllib.parse import urlsplit

from core.compute.config import get_compute_settings
from core.compute.forgejo_authz import CLONE_TOKEN_PREFIX, CLONE_TOKEN_SCOPES, forgejo_username_for
from models.compute import WorkspaceCreate
from services.compute import workspace_membership as wm

logger = logging.getLogger(__name__)

CLONE_TOKEN_MAX_AGE = timedelta(hours=24)


def allowed_clone_hosts() -> frozenset[str]:
    """Hosts a clone token may be sent to: the public Git host and the
    in-cluster Forgejo service (lower-cased hostnames, no ports)."""
    s = get_compute_settings()
    hosts = (s.forgejo_public_host, urlsplit(s.forgejo_url).hostname or "")
    return frozenset(h.strip().lower() for h in hosts if h and h.strip())


def _platform_git_url(url: str) -> bool:
    """True iff ``url`` names one of our own Git hosts (the token must never
    reach a foreign host, which the membership gate alone would allow)."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return bool(host) and host in allowed_clone_hosts()


def _wants_token(payload: WorkspaceCreate, user: Any) -> bool:
    url = payload.project_clone_url or ""
    if not (url and not payload.project_git_token and not wm.is_service_account(user)):
        return False
    if not _platform_git_url(url):
        logger.warning("clone token refused: %s is not a platform Git host", urlsplit(url).hostname)
        return False
    return True


async def _mint_for(username: str, email: str) -> "Optional[tuple[int, str]]":
    try:
        forgejo = wm.get_forgejo()
        if not (forgejo.enabled and forgejo.basic_enabled):
            logger.warning("clone token skipped for %s: Forgejo admin credentials not set",
                           username)
            return None
        if not await forgejo.ensure_user(username, email):
            logger.warning("clone token skipped: shadow user %s is not active", username)
            return None
        await forgejo.prune_clone_tokens(username, CLONE_TOKEN_MAX_AGE)
        return await forgejo.mint_token(username, prefix=CLONE_TOKEN_PREFIX,
                                        scopes=CLONE_TOKEN_SCOPES)
    except Exception as e:  # best effort; never echo bodies (may carry tokens)
        logger.warning("clone token mint failed for %s: %s", username, type(e).__name__)
        return None


async def _revoke(username: str, token_id: int) -> None:
    try:
        if await wm.get_forgejo().delete_token(username, token_id):
            return
        why = "refused"
    except Exception as e:
        why = type(e).__name__
    logger.warning("clone token of %s not revoked (%s); the next one made for them "
                   "removes it once it is a day old", username, why)


@asynccontextmanager
async def with_clone_token(payload: WorkspaceCreate, user: Any) -> AsyncIterator[WorkspaceCreate]:
    """``payload`` with a freshly minted ``project_git_token`` when one is
    needed and obtainable; otherwise ``payload`` unchanged (never mutated).
    The token is revoked when the block, which creates the Runtime, fails."""
    email = getattr(user, "email", "") or ""
    username = forgejo_username_for(email) if _wants_token(payload, user) else ""
    minted = await _mint_for(username, email) if username else None
    if not minted:
        yield payload
        return
    try:
        yield payload.model_copy(update={"project_git_token": minted[1]})
    except BaseException:
        await _revoke(username, minted[0])
        raise
