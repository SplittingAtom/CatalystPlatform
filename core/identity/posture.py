"""Startup warning and health detail for the identity provider's signup posture (L5).

CAT-203 links an external identity to an existing user by email only when the
provider reports the email as confirmed (``email_confirmed_at``). That is sound
only while GoTrue autoconfirm is off and signup is closed; this module makes a
weaker setting loud instead of silent.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


async def posture_detail(provider: Any) -> Optional[dict[str, Any]]:
    """The provider's signup posture, or None if it does not expose one."""
    reader = getattr(provider, "signup_posture", None)
    if reader is None:
        return None
    return await reader()


async def log_identity_posture_at_startup(provider: Any) -> None:
    """Log each posture warning. Never raises (startup must not depend on it)."""
    try:
        detail = await posture_detail(provider)
    except Exception as exc:  # noqa: BLE001 - startup probe only
        logger.warning("Could not assess identity signup posture: %s", type(exc).__name__)
        return
    for warning in (detail or {}).get("warnings", []):
        logger.warning("Identity posture: %s", warning)
