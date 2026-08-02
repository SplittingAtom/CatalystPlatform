"""Version-scoped artifact pull tokens (spec fb278c86).

MLServer pods authenticate their startup artifact pull with a token that
grants exactly one version's artifact — never the internal token (which
would expose the whole router-config surface via pod env). Stateless:
HMAC-SHA256 over the version id keyed by the internal token, so any control
plane replica can verify without a lookup, and it survives pod restarts.
"""

from __future__ import annotations

import hashlib
import hmac


def pull_token_for(internal_token: str, version_id: str) -> str:
    if not internal_token:
        raise ValueError("internal token not configured")
    return hmac.new(
        internal_token.encode(), f"artifact:{version_id}".encode(), hashlib.sha256
    ).hexdigest()


def verify_pull_token(internal_token: str, version_id: str, presented: str) -> bool:
    if not (internal_token and presented):
        return False
    return hmac.compare_digest(pull_token_for(internal_token, version_id), presented)
