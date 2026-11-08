"""Per-commit push credentials for the portal's Commit action (WS c234101b).

A Runtime's working copy carries whatever credential it was cloned with; for
Runtimes provisioned through the Foundry MCP that is compute's read-only clone
token, so ``git push origin`` answers 403. Instead of persisting a write token
in the Runtime, the commit route mints a short-lived ``write:repository`` token
for the caller's OWN shadow user (Forgejo still enforces their real repository
permission), pushes with it on the command line, and revokes it right after.
Best effort: without admin basic credentials the route falls back to pushing
with the stored remote. Tokens are never logged and never returned to clients.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from core.compute.forgejo_authz import PUSH_TOKEN_PREFIX, PUSH_TOKEN_SCOPES, forgejo_username_for
from services.compute import workspace_membership as wm
from services.compute.clone_token import CLONE_TOKEN_MAX_AGE

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushCredential:
    username: str
    token: str
    token_id: int


async def mint_push_token(user: Any) -> Optional[PushCredential]:
    """A fresh write-scoped token for ``user``'s shadow account, or None when
    the caller is a service account, Forgejo is not configured for minting,
    the shadow account is not theirs, or Forgejo refuses."""
    if wm.is_service_account(user):
        return None
    email = getattr(user, "email", "") or ""
    username = forgejo_username_for(email)
    if not username:
        return None
    try:
        forgejo = wm.get_forgejo()
        if not (forgejo.enabled and forgejo.basic_enabled):
            logger.info("push token skipped for %s: Forgejo admin credentials not set", username)
            return None
        if not await forgejo.ensure_user(username, email):
            logger.warning("push token skipped: shadow user %s is not active or not the caller", username)
            return None
        await forgejo.prune_clone_tokens(username, CLONE_TOKEN_MAX_AGE)
        minted = await forgejo.mint_token(username, prefix=PUSH_TOKEN_PREFIX, scopes=PUSH_TOKEN_SCOPES)
    except Exception as e:  # best effort; never echo bodies (may carry tokens)
        logger.warning("push token mint failed for %s: %s", username, type(e).__name__)
        return None
    if not minted:
        return None
    return PushCredential(username=username, token=minted[1], token_id=minted[0])


async def revoke_push_token(cred: PushCredential) -> bool:
    """Delete the token right after the push. Failures are logged, not raised:
    the stamped name lets the prune sweep collect it later."""
    try:
        return await wm.get_forgejo().delete_token(cred.username, cred.token_id)
    except Exception as e:
        logger.warning("push token revoke failed for %s: %s", cred.username, type(e).__name__)
        return False
