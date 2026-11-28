"""Which user callers the Iceberg REST table routes vend S3 keys to (H1 interim, CAT-81).

The keys are bucket-wide, so handing them out bypasses GBAC, the lake-read
gate and Shield for every Parquet file the key can reach. Until credentials
are prefix-scoped (CAT-81), a JWT/user caller receives them for a table only
when BOTH hold:

* the lake-read gate (CAT-253) passes in its current mode — in ``audit`` a
  would-deny is logged and counted and does not block;
* Shield reports no deny, no mask and no row filter on that table for the
  caller (a table missing from Shield's answer is a deny; a Shield fault
  withholds the keys).

Otherwise the route answers with metadata only and the client's S3 reads
fail with 403, which is correct. Service accounts and personal keys are
decided by the caller (``api.routes.iceberg_rest.may_receive_storage_credentials``).

Residual (documented): a user who passes for table A still receives a key
that can read other tables in the same tier bucket.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _shield_clear(user: Any, table_id: str) -> bool:
    from core.data_policies.principal import _policies_enabled, evaluate_user_policies

    if not _policies_enabled():
        return True
    try:
        masking, row_filters = evaluate_user_policies(user, [table_id])
    except PermissionError:
        return False
    except Exception as exc:  # noqa: BLE001 - Shield fault: withhold keys (fail closed)
        logger.warning("Shield unavailable for credential vending on %s; withholding keys: %s", table_id, exc)
        return False
    return not masking and not row_filters


def user_may_receive_credentials(user: Any, table_id: Optional[str]) -> bool:
    """Decision for a JWT/user caller on one table (see module docstring)."""
    from core.lake_read_gate import lake_read_allowed

    if user is None or not table_id:
        return False
    if not lake_read_allowed(user, context=f"iceberg credentials {table_id}"):
        return False
    if _shield_clear(user, table_id):
        return True
    logger.info("Iceberg credentials withheld for %s on %s (Shield policy applies)",
                getattr(user, "id", None), table_id)
    return False
