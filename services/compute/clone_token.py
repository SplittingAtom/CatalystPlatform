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
from datetime import timedelta
from typing import Any, Optional

from urllib.parse import urlsplit

from core.compute.config import get_compute_settings
from core.compute.forgejo_authz import forgejo_username_for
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


def _wants_token(payload: WorkspaceCreate, user: Any,
                 headless_service_account_id: Optional[Any]) -> bool:
    url = payload.project_clone_url or ""
    if not (url and not payload.project_git_token and headless_service_account_id is None
            and not wm.is_service_account(user)):
        return False
    if not _platform_git_url(url):
        logger.warning("clone token refused: %s is not a platform Git host", urlsplit(url).hostname)
        return False
    return True


async def _mint_for(username: str, email: str) -> Optional[str]:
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
        return await forgejo.mint_clone_token(username)
    except Exception as e:  # best effort; never echo bodies (may carry tokens)
        logger.warning("clone token mint failed for %s: %s", username, type(e).__name__)
        return None


async def with_clone_token(payload: WorkspaceCreate, user: Any, *,
                           headless_service_account_id: Optional[Any] = None) -> WorkspaceCreate:
    """``payload`` with a freshly minted ``project_git_token`` when one is
    needed and obtainable; otherwise ``payload`` unchanged (never mutated)."""
    if not _wants_token(payload, user, headless_service_account_id):
        return payload
    email = getattr(user, "email", "") or ""
    username = forgejo_username_for(email)
    if not username:
        return payload
    token = await _mint_for(username, email)
    return payload.model_copy(update={"project_git_token": token}) if token else payload
