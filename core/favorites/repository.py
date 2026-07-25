"""Persistence for Foundry stars (spec e9523fa8 D15).

One table, `compute.foundry_favorites`, holding (user, entity_type, entity_id).
Stars are private per user; nothing here aggregates across users except the
entity-purge used when the starred thing is deleted.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from core.base_repository import BaseRepository

ENTITY_TYPES = ("project", "workload")


class FavoritesRepository(BaseRepository):
    def __init__(self, connection_string: str) -> None:
        super().__init__(connection_string, pool_type="app_db")

    def list_for_user(self, user_id: UUID) -> list[dict[str, Any]]:
        """Every star for one user, newest first."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT entity_type, entity_id, created_at "
                "FROM foundry_favorites WHERE user_id = %s "
                "ORDER BY created_at DESC",
                (str(user_id),),
            )
            return [dict(row) for row in cur.fetchall()]

    def add(self, user_id: UUID, entity_type: str, entity_id: str) -> None:
        """Idempotent — starring twice is not an error."""
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO foundry_favorites (user_id, entity_type, entity_id) "
                "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (str(user_id), entity_type, entity_id),
            )

    def remove(self, user_id: UUID, entity_type: str, entity_id: str) -> None:
        """Idempotent — unstarring something unstarred is not an error."""
        with self._get_cursor() as cur:
            cur.execute(
                "DELETE FROM foundry_favorites "
                "WHERE user_id = %s AND entity_type = %s AND entity_id = %s",
                (str(user_id), entity_type, entity_id),
            )

    def purge_entity(self, entity_type: str, entity_id: str) -> int:
        """Drop EVERY user's star for one entity — called when the entity itself
        is deleted. Returns the number of rows removed."""
        with self._get_cursor() as cur:
            cur.execute(
                "DELETE FROM foundry_favorites WHERE entity_type = %s AND entity_id = %s",
                (entity_type, entity_id),
            )
            return cur.rowcount or 0
