"""Persistence for the Reaction primitive (spec 0caa3c5e Phase 2).

Durable so an armed Reaction survives a dispatcher restart (AC). match /
dispatch / guardrails round-trip as JSONB; the API layer validates them with
Pydantic on write.
"""

from __future__ import annotations

import json
from typing import Any, Optional
from uuid import UUID

from core.base_repository import BaseRepository
from models.reactions import (
    Reaction,
    ReactionCreate,
    ReactionGuardrails,
    ReactionMatch,
    ReactionStatus,
    ReactionUpdate,
)

_COLS = (
    "id, name, description, status, disarmed_reason, match, dispatch, guardrails, "
    "spawn_count, last_triggered_at, owner_id, created_at, updated_at"
)


def _row_to_reaction(row: dict[str, Any]) -> Reaction:
    def _j(v: Any) -> dict:
        return json.loads(v) if isinstance(v, str) else (v or {})
    return Reaction(
        id=row["id"],
        name=row["name"],
        description=row.get("description"),
        match=ReactionMatch(**_j(row["match"])),
        dispatch=_j(row["dispatch"]),
        guardrails=ReactionGuardrails(**_j(row.get("guardrails") or {})),
        status=ReactionStatus(row["status"]),
        disarmed_reason=row.get("disarmed_reason"),
        spawn_count=int(row.get("spawn_count") or 0),
        last_triggered_at=row.get("last_triggered_at"),
        owner_id=row["owner_id"],
        owner_name=row.get("owner_name"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class ReactionRepository(BaseRepository):
    def __init__(self, connection_string: str) -> None:
        super().__init__(connection_string, pool_type="app_db")

    def create(self, body: ReactionCreate, owner_id: UUID) -> Reaction:
        with self._get_cursor() as cur:
            cur.execute(
                f"""INSERT INTO reactions
                    (name, description, status, match, dispatch, guardrails, owner_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING {_COLS}""",
                (
                    body.name, body.description, body.status.value,
                    json.dumps(body.match.model_dump(mode="json")),
                    json.dumps(body.dispatch.model_dump(mode="json")),
                    json.dumps(body.guardrails.model_dump(mode="json")),
                    str(owner_id),
                ),
            )
            return _row_to_reaction(cur.fetchone())

    def get(self, reaction_id: UUID) -> Optional[Reaction]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT {_COLS} FROM reactions WHERE id = %s", (str(reaction_id),))
            row = cur.fetchone()
            return _row_to_reaction(row) if row else None

    def list(self, owner_id: Optional[UUID] = None,
             status: Optional[ReactionStatus] = None) -> list[Reaction]:
        clauses, params = [], []
        if owner_id is not None:
            clauses.append("owner_id = %s"); params.append(str(owner_id))
        if status is not None:
            clauses.append("status = %s"); params.append(status.value)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._get_cursor() as cur:
            cur.execute(f"SELECT {_COLS} FROM reactions{where} ORDER BY created_at DESC", tuple(params))
            return [_row_to_reaction(r) for r in cur.fetchall()]

    def list_armed(self) -> list[Reaction]:
        """The dispatcher's work list — every live Reaction."""
        return self.list(status=ReactionStatus.ARMED)

    def update(self, reaction_id: UUID, body: ReactionUpdate) -> Optional[Reaction]:
        sets, params = [], []
        if body.name is not None:
            sets.append("name = %s"); params.append(body.name)
        if body.description is not None:
            sets.append("description = %s"); params.append(body.description)
        if body.match is not None:
            sets.append("match = %s"); params.append(json.dumps(body.match.model_dump(mode="json")))
        if body.dispatch is not None:
            sets.append("dispatch = %s"); params.append(json.dumps(body.dispatch.model_dump(mode="json")))
        if body.guardrails is not None:
            sets.append("guardrails = %s"); params.append(json.dumps(body.guardrails.model_dump(mode="json")))
        if not sets:
            return self.get(reaction_id)
        params.append(str(reaction_id))
        with self._get_cursor() as cur:
            cur.execute(f"UPDATE reactions SET {', '.join(sets)} WHERE id = %s RETURNING {_COLS}",
                        tuple(params))
            row = cur.fetchone()
            return _row_to_reaction(row) if row else None

    def set_status(self, reaction_id: UUID, status: ReactionStatus,
                   *, disarmed_reason: Optional[str] = None) -> Optional[Reaction]:
        with self._get_cursor() as cur:
            cur.execute(
                f"UPDATE reactions SET status = %s, disarmed_reason = %s WHERE id = %s RETURNING {_COLS}",
                (status.value, disarmed_reason, str(reaction_id)),
            )
            row = cur.fetchone()
            return _row_to_reaction(row) if row else None

    def record_spawn(self, reaction_id: UUID) -> None:
        with self._get_cursor() as cur:
            cur.execute(
                "UPDATE reactions SET spawn_count = spawn_count + 1, last_triggered_at = NOW() "
                "WHERE id = %s", (str(reaction_id),))

    def delete(self, reaction_id: UUID) -> bool:
        with self._get_cursor() as cur:
            cur.execute("DELETE FROM reactions WHERE id = %s", (str(reaction_id),))
            return cur.rowcount > 0
