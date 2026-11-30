"""Table-level access decision from a Shield /evaluate answer (L7b).

A table is readable only if Shield explicitly answered ``allowed=true`` for
it. A table missing from the answer — dropped by the client because it is not
``catalog.namespace.table``, or omitted by Shield — is denied, the same rule
rust-flight applies (``QueryExecutor::shield_denied_tables``). Shield answers
every requested table with ``table`` set to the identifier as sent
(shield/api/evaluate.go), so normal requests are unaffected.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

from core.data_policies.models import EvalResult

NOT_EVALUATED_REASON = "not evaluated by the data policy engine"


def access_denial(requested: Iterable[str], results: Sequence[EvalResult]) -> Optional[str]:
    """Return the PermissionError message for denied tables, or None if all are allowed."""
    by_table = {r.table.lower(): r for r in results}
    denied: list[str] = []
    reasons: list[str] = []
    for table in dict.fromkeys(requested):
        result = by_table.get(table.lower())
        if result is not None and result.allowed:
            continue
        denied.append(table)
        if result is None:
            reasons.append(f"Access denied to {table}: {NOT_EVALUATED_REASON}")
        else:
            reasons.append(result.denial_reason or f"Access denied to {table}")
    if not denied:
        return None
    return f"Access denied to table(s): {', '.join(denied)}. {'; '.join(reasons)}"
