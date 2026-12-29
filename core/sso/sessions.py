"""SSO session caps and revocation (spec §9).

An SSO session is an ordinary GoTrue session plus a ``public.sso_sessions``
row keyed by the access token's ``session_id``. Refresh is refused (and the
GoTrue session deleted) when the row is past ``expires_at``, its provider is
disabled, or the kill switch is on.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from core.sso.config import SsoConfig

logger = logging.getLogger(__name__)


def session_refusal(row: Any, config: SsoConfig, now: Optional[datetime] = None) -> Optional[str]:
    """Why an SSO session may no longer refresh, or None. ``row`` None = not SSO."""
    if row is None:
        return None
    if not config.enabled:
        return "kill_switch"
    if not row.provider_enabled:
        return "provider_disabled"
    now = now or datetime.now(timezone.utc)
    expires = row.expires_at
    if expires is not None:
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires <= now:
            return "expired"
    return None


def enforce_refresh(store: Any, session_id: Optional[str], config: SsoConfig,
                    now: Optional[datetime] = None) -> Optional[str]:
    """None when the refresh may proceed; else the reason, after purging the session."""
    if not session_id:
        return None
    row = store.get_session(str(session_id))
    reason = session_refusal(row, config, now)
    if reason is not None:
        store.purge_sessions("session", session_id=str(session_id), reason=reason)
        logger.info("SSO session refused at refresh: %s", reason)
    return reason


def purge_all_for_kill_switch(store: Any) -> int:
    count = store.purge_sessions("all", reason="kill_switch")
    if count:
        logger.warning("SSO kill switch: purged %d SSO session(s)", count)
    return count


def purge_provider(store: Any, provider_id: str, reason: str, actor_id: Optional[str]) -> int:
    return store.purge_sessions("provider", provider_id=provider_id, reason=reason, actor_id=actor_id)


def purge_user_provider(store: Any, user_id: str, provider_id: str, actor_id: Optional[str]) -> int:
    return store.purge_sessions("user_provider", user_id=user_id, provider_id=provider_id,
                                reason="unlinked", actor_id=actor_id)
