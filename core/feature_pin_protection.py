"""Snapshot-pin protection for table maintenance (CAT-141, spec D1/D8).

Snapshot expiry must consult the feature registry before expiring: pins
belonging to training datasets younger than a configurable window (default
90 days, ``FEATURE_PIN_PROTECTION_DAYS``) are protected; older pins may
expire and the dataset page degrades honestly (pin health + Regenerate
disabled).

Fail-closed: when the registry cannot be consulted, expiry is refused
rather than silently destroying reproducibility.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_PIN_PROTECTION_DAYS = 90


class PinProtectionUnavailable(Exception):
    """The registry could not be consulted — expiry must not proceed."""


def pin_protection_window_days() -> int:
    try:
        return int(
            os.getenv("FEATURE_PIN_PROTECTION_DAYS", str(DEFAULT_PIN_PROTECTION_DAYS))
        )
    except ValueError:
        return DEFAULT_PIN_PROTECTION_DAYS


def collect_protected_pins(
    table_identifier: str,
    window_days: Optional[int] = None,
    repo: Any = None,
) -> dict[int, list[str]]:
    """Map of protected snapshot_id → dataset names for one table.

    ``repo`` is injectable for tests; by default a FeaturesRepository over
    the app DB is constructed. Raises PinProtectionUnavailable when the
    registry is unreachable (fail-closed).
    """
    window = window_days if window_days is not None else pin_protection_window_days()
    if repo is None:
        try:
            from config.settings import get_app_db_uri
            from core.features_repository import FeaturesRepository

            uri = get_app_db_uri()
            if not uri:
                raise PinProtectionUnavailable("application database not configured")
            repo = FeaturesRepository(uri)
        except PinProtectionUnavailable:
            raise
        except Exception as e:
            raise PinProtectionUnavailable(f"feature registry unavailable: {e}")

    try:
        rows = repo.pins_for_table(table_identifier, window)
    except Exception as e:
        raise PinProtectionUnavailable(f"feature registry query failed: {e}")

    protected: dict[int, list[str]] = {}
    for row in rows:
        pin = row.get("pinned_snapshot")
        if pin in (None, "", "null"):
            continue
        try:
            snapshot_id = int(pin)
        except (TypeError, ValueError):
            logger.warning(
                "Unparseable pin %r on %s (dataset %s)", pin, table_identifier, row.get("name")
            )
            continue
        protected.setdefault(snapshot_id, []).append(row.get("name") or str(row.get("id")))
    return protected
