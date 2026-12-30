"""The lake tables an application declares in ``foundry.yaml`` (CAT-384).

    app:
      lake_tables:
        - baseball.mlb.batting

An application gets a lake key only for the tables listed here. Declaring
nothing means no key at all.
"""

from __future__ import annotations

import re
from typing import Any, Optional

MAX_DECLARED_TABLES = 50
_TABLE_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){2}$")

# Containers whose applications deploy models to Model Serving. They read nothing
# from the lake; their key can only deploy, in their own project.
DEPLOY_KEY_CONTAINERS = frozenset({"automl-studio"})

# Containers whose program pushes to the project with the credential stored in
# its clone ("Save to project"), so that one is left in place (CAT-417).
PUSHES_WITH_CLONE_CREDENTIAL = frozenset({"automl-studio"})


def declared_lake_tables(app: dict) -> Optional[tuple[str, ...]]:
    """The tables in the ``app`` mapping of foundry.yaml, or None when it has
    no ``lake_tables`` entry. Raises ValueError for anything malformed."""
    if "lake_tables" not in app:
        return None
    raw: Any = app["lake_tables"]
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise ValueError("foundry.yaml: app.lake_tables must be a list of table names")
    tables = tuple(dict.fromkeys(t.strip().lower() for t in raw))
    for table in tables:
        if not _TABLE_RE.match(table):
            raise ValueError(
                f"foundry.yaml: {table[:200]!r} in app.lake_tables is not a full table name "
                "(catalog.namespace.table; wildcards are not supported)")
    if len(tables) > MAX_DECLARED_TABLES:
        raise ValueError(f"foundry.yaml: app.lake_tables may list at most {MAX_DECLARED_TABLES} tables")
    return tables
