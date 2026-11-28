"""Startup check for the hash-mask salt (security review M3).

Hash masks are ``sha256(salt || value)``. With the public default salt a
low-entropy value (SSN, phone) can be recovered offline, so production must set
``MASKING_HASH_SALT`` from a Secret. Failing closed at startup would take the
api down before the Secret exists, so this raises an ERROR log and a Prometheus
gauge (alert on ``catalyst_masking_default_salt_in_use == 1``) instead.
"""

from __future__ import annotations

import logging
import os

from prometheus_client import Gauge

logger = logging.getLogger(__name__)

# Must equal core.data_policies.enforcement._DEFAULT_SALT (asserted in tests).
DEFAULT_SALT = "catalyst-default-salt"

masking_default_salt_in_use = Gauge(
    "catalyst_masking_default_salt_in_use",
    "1 when hash masks use the public default salt (MASKING_HASH_SALT unset)",
)


def check_masking_salt() -> bool:
    """Log + gauge when the default salt is in use. Returns True if it is."""
    salt = os.environ.get("MASKING_HASH_SALT", "").strip()
    in_use = not salt or salt == DEFAULT_SALT
    masking_default_salt_in_use.set(1 if in_use else 0)
    if in_use:
        logger.error(
            "MASKING_HASH_SALT is unset or the public default: hash masks can be "
            "reversed offline for low-entropy values. Set Secret catalyst-masking-salt."
        )
    return in_use


ALLOW_DEFAULT_SALT_ENV = "MASKING_ALLOW_DEFAULT_SALT"


class DefaultSaltRefused(Exception):
    """A hash mask was requested while only the public default salt is available."""


REFUSAL_MESSAGE = (
    "Hash masking is disabled: MASKING_HASH_SALT is unset or the public default, "
    "so masked values could be recovered offline. Ask an administrator to set "
    "Secret catalyst-masking-salt."
)


def resolve_hash_salt(config: dict) -> str:
    """The salt for a hash mask: per-policy ``hash_salt``, else MASKING_HASH_SALT.

    Fails closed (DefaultSaltRefused) when neither is a real secret, unless the
    operator opts in with MASKING_ALLOW_DEFAULT_SALT=true (development only).
    """
    explicit = str(config.get("hash_salt") or "").strip()
    if explicit and explicit != DEFAULT_SALT:
        return str(config["hash_salt"])
    env = os.environ.get("MASKING_HASH_SALT", "")
    if env.strip() and env.strip() != DEFAULT_SALT:
        return env
    if os.environ.get(ALLOW_DEFAULT_SALT_ENV, "").strip().lower() in ("1", "true", "yes"):
        return DEFAULT_SALT
    raise DefaultSaltRefused(REFUSAL_MESSAGE)
