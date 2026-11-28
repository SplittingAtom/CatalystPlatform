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
