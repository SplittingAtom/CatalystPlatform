"""Ending a person's MCP connections when something about the person changes (CAT-360).

Deactivation ends them inside the deactivation's own transaction
(``revoke_user_grants_in_tx``, called from ``core.auth_repository``). The
events here happen outside a transaction of ours: a password change (the
password lives in the identity provider) and the SSO kill switch.

A revoked grant takes its tokens with it at once in the database. An MCP
server may reuse an earlier answer for at most 25 seconds, so access ends
within 30 (spec 4.5).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

REASON_USER = "user_revoked"
REASON_ADMIN = "admin_revoked"
REASON_DEACTIVATED = "user_deactivated"
REASON_PASSWORD = "password_changed"
REASON_SSO_DISABLED = "sso_disabled"


def _repository(repository: Optional[Any] = None) -> Optional[Any]:
    if repository is not None:
        return repository
    from config.settings import get_app_db_uri
    from core.oauth.repository import OAuthRepository

    uri = get_app_db_uri()
    return OAuthRepository(uri) if uri else None


def end_connections_after_password_change(user_id: Any, *, actor_id: Any = None,
                                          repository: Optional[Any] = None) -> int:
    """End every MCP connection of the person. Raises when it cannot: the
    caller must not report a password change as complete while applications
    that were approved under the old password stay connected."""
    repo = _repository(repository)
    if repo is None:
        return 0   # no application database: no connection can exist
    count = repo.revoke_user_grants(str(user_id), reason=REASON_PASSWORD,
                                    actor_id=str(actor_id) if actor_id else None)
    if count:
        logger.info("password change: ended %d MCP connection(s) of user %s", count, user_id)
    return count


def end_sso_only_connections_for_kill_switch(repository: Optional[Any] = None) -> int:
    """The SSO kill switch: people who can only sign in through SSO can no
    longer sign in at all, so their connections end too. People with a
    password keep theirs."""
    repo = _repository(repository)
    if repo is None:
        return 0
    count = repo.revoke_sso_only_grants(reason=REASON_SSO_DISABLED)
    if count:
        logger.warning("SSO kill switch: ended %d MCP connection(s) of SSO-only people", count)
    return count
