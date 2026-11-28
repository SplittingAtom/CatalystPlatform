"""Expose a loaded lake table to the query connection (C0-F1, CAT-216).

Each table is registered as an Arrow relation under a random, per-query name
and exposed as a zero-copy VIEW under ``"catalog"."namespace"."table"`` —
the only name caller SQL is expected to use. When a Shield policy applies,
the relation registered here is already filtered and masked
(core.data_policies.enforcement.apply_policy), so neither the view nor the
relation behind it ever holds raw rows.
"""

from __future__ import annotations

import logging
import secrets
from typing import Optional

import pyarrow as pa

from core.data_policies.enforcement import ArrowSource, TablePolicy, apply_policy

logger = logging.getLogger(__name__)


def _relation_name() -> str:
    return f"_rel_{secrets.token_hex(12)}"


def _qualified(db_name: str, schema_name: str, table_name: str) -> str:
    return f'"{db_name}"."{schema_name}"."{table_name}"'


def register_lake_table(
    con,
    db_name: str,
    schema_name: str,
    table_name: str,
    source: ArrowSource,
    *,
    hot: Optional[pa.Table] = None,
    policy: TablePolicy = TablePolicy(),
    streaming: bool = False,
) -> None:
    """Register ``source`` (+ fusion ``hot`` rows) as the table's view.

    The VIEW reads through to the registered Arrow relation — no second
    materialized copy inside DuckDB (C0-F1). With a non-empty ``policy`` the
    hot rows are merged first so the policy covers them too.
    """
    full_name = f"{db_name}.{schema_name}.{table_name}"
    if not policy.is_empty:
        if hot is not None:
            source = pa.concat_tables([source, hot])
            hot = None
        source = apply_policy(full_name, source, policy, streaming=streaming)
        logger.info("Applied data policy to %s at registration", full_name)

    relation = _relation_name()
    con.register(relation, source)
    select = f"SELECT * FROM {relation}"
    if hot is not None:
        hot_relation = _relation_name()
        con.register(hot_relation, hot)
        select += f" UNION ALL SELECT * FROM {hot_relation}"
        logger.info("Fusion merge: %s += %d hot rows", full_name, hot.num_rows)
    con.execute(f"CREATE VIEW {_qualified(db_name, schema_name, table_name)} AS {select}")
