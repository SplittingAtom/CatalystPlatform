"""Limit a query to a fixed set of tables, on top of the caller's own rights.

Used for application keys (CAT-384). The query engine calls the resolver with
exactly the tables it is about to load, including those reached through saved
views, so a table outside the set is refused before any of its data is read.
"""

from __future__ import annotations

from typing import Collection

from core.data_policies.enforcement import PolicyResolver
from core.data_policies.principal import BoundResolver, viewer_of


def limit_to_tables(resolver: PolicyResolver, allowed: Collection[str]) -> BoundResolver:
    """``resolver``, but refusing any table that is not in ``allowed``."""
    allowed_lower = frozenset(t.lower() for t in allowed)

    def resolve(tables: frozenset[str]):
        undeclared = sorted(t for t in tables if t.lower() not in allowed_lower)
        if undeclared:
            raise PermissionError(
                f"Access denied to table(s): {', '.join(undeclared)}. This application's key only "
                "reads the tables listed under app.lake_tables in its foundry.yaml.")
        return resolver(tables)

    return BoundResolver(resolve, viewer_of(resolver))
