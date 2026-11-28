"""Post-query column masking for Shield data policies.

Applies masking transformations to query result data based on masking directives
returned from Shield policy evaluation. Masking is applied after query execution
but before returning results to the client.

Supported masking functions:
- redact: Replace values with "***"
- hash: Salted SHA-256 truncated to 16 hex chars
- nullify: Replace values with None
- partial: Show last N characters, mask the rest
"""

import hashlib
import logging
import os
from typing import Any

from core.data_policies.models import MaskingDirective
from core.masking_salt_check import DefaultSaltRefused, resolve_hash_salt

logger = logging.getLogger(__name__)


def apply_masking(
    data: dict[str, list],
    directives: list[MaskingDirective],
    result_columns: list[str],
) -> dict[str, list]:
    """Apply masking directives to columnar query result data.

    Args:
        data: Columnar data dict (column_name -> list of values).
        directives: Masking directives from Shield evaluation.
        result_columns: Column names from the query result set.

    Returns:
        New data dict with masked columns. Unmatched columns are unchanged.
    """
    if not directives:
        return data

    # Build a lookup of column (lowercase) -> directive.
    directive_map: dict[str, MaskingDirective] = {}
    for d in directives:
        directive_map[d.column.lower()] = d

    # Build column name lookup (case-insensitive match).
    result = {}
    for col_name in result_columns:
        col_lower = col_name.lower()
        values = data.get(col_name, [])

        directive = directive_map.get(col_lower)
        if directive is None:
            result[col_name] = values
            continue

        try:
            result[col_name] = _apply_function(values, directive.function, directive.config)
        except DefaultSaltRefused as e:
            # L9: fail closed with an admin-facing message rather than a silent redact.
            from core.data_policies.enforcement import PolicyApplicationError

            raise PolicyApplicationError(str(e)) from e
        except Exception as e:
            logger.error(
                "Masking function '%s' failed for column '%s': %s — falling back to redact",
                directive.function, col_name, e,
            )
            result[col_name] = _mask_redact(values)

    # Copy any columns not in result_columns (shouldn't happen, but be safe).
    for col_name, values in data.items():
        if col_name not in result:
            result[col_name] = values

    return result


def _apply_function(
    values: list, function: str, config: dict[str, Any]
) -> list:
    """Apply a masking function to a list of values."""
    if function == "redact":
        return _mask_redact(values)
    elif function == "hash":
        return _mask_hash(values, config)
    elif function == "nullify":
        return _mask_nullify(values)
    elif function == "partial":
        show_last = max(0, min(int(config.get("show_last", 4)), 100))
        raw_mask_char = str(config.get("mask_char", "*"))
        mask_char = raw_mask_char[0] if raw_mask_char else "*"
        return _mask_partial(values, show_last, mask_char)
    else:
        # Unknown function — redact as fallback.
        return _mask_redact(values)


def _mask_redact(values: list) -> list:
    """Replace all non-null values with '***'."""
    return ["***" if v is not None else None for v in values]


def _mask_hash(values: list, config: dict[str, Any]) -> list:
    """Replace values with salted, truncated SHA-256 hash (16 hex chars).

    Salt is resolved from (in order):
    1. config["hash_salt"] (per-policy)
    2. MASKING_HASH_SALT env var (system-wide)
    3. "catalyst-default-salt" (fallback)
    """
    length = max(1, min(int(config.get("hash_length", 16)), 64))
    salt = resolve_hash_salt(config)  # raises DefaultSaltRefused (L9)
    result = []
    for v in values:
        if v is None:
            result.append(None)
        else:
            h = hashlib.sha256((salt + str(v)).encode("utf-8")).hexdigest()[:length]
            result.append(h)
    return result


def _mask_nullify(values: list) -> list:
    """Replace all values with None."""
    return [None] * len(values)


def _mask_partial(values: list, show_last: int, mask_char: str) -> list:
    """Show last N characters, mask the rest."""
    result = []
    for v in values:
        if v is None:
            result.append(None)
        else:
            s = str(v)
            if len(s) <= show_last:
                result.append(s)
            else:
                masked_len = len(s) - show_last
                result.append(mask_char * masked_len + s[-show_last:])
    return result
