"""Persistence for Catalyst-minted virtual keys (the adapter owns the
``models`` schema). One row per logical key; the LiteLLM key_alias is our
join key back to attribution (workspace / instance owner) for the events
bridge and usage rollups. The raw key value is never stored — only its
alias, binding metadata, and limits.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID, uuid4

from core.base_repository import BaseRepository

logger = logging.getLogger(__name__)

_DDL = """
CREATE SCHEMA IF NOT EXISTS models;
CREATE TABLE IF NOT EXISTS models.catalyst_virtual_keys (
    id            UUID PRIMARY KEY,
    current_alias TEXT UNIQUE NOT NULL,
    rotation      INT  NOT NULL DEFAULT 0,
    key_type      TEXT NOT NULL,
    workspace     TEXT,
    instance_id   TEXT,
    owner_id      TEXT,
    owner_name    TEXT,
    tpm_limit     INT,
    rpm_limit     INT,
    status        TEXT NOT NULL DEFAULT 'active',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_cvk_alias  ON models.catalyst_virtual_keys (current_alias);
CREATE INDEX IF NOT EXISTS idx_cvk_wspace ON models.catalyst_virtual_keys (workspace);
"""


class ModelKeysRepository(BaseRepository):
    def ensure_schema(self) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(_DDL)

    def create(
        self, *, key_type: str, tpm_limit: int, rpm_limit: int,
        workspace: Optional[str], instance_id: Optional[str],
        owner_id: Optional[str], owner_name: Optional[str],
    ) -> dict[str, Any]:
        """Insert a new key row (status active, rotation 0) and return it.
        The caller mints the LiteLLM key against ``current_alias`` after."""
        key_id = uuid4()
        alias = f"{key_id}-r0"
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO models.catalyst_virtual_keys
                   (id, current_alias, rotation, key_type, workspace,
                    instance_id, owner_id, owner_name, tpm_limit, rpm_limit)
                   VALUES (%s,%s,0,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(key_id), alias, key_type, workspace, instance_id,
                 owner_id, owner_name, tpm_limit, rpm_limit),
            )
            return dict(cursor.fetchone())

    def get(self, key_id: UUID) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM models.catalyst_virtual_keys WHERE id = %s", (str(key_id),))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_by_alias(self, alias: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM models.catalyst_virtual_keys WHERE current_alias = %s", (alias,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def bump_rotation(self, key_id: UUID) -> str:
        """Advance the rotation counter and return the NEW alias."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE models.catalyst_virtual_keys
                   SET rotation = rotation + 1,
                       current_alias = id::text || '-r' || (rotation + 1)::text
                   WHERE id = %s AND status = 'active'
                   RETURNING current_alias""",
                (str(key_id),),
            )
            row = cursor.fetchone()
            if not row:
                raise KeyError(key_id)
            return row["current_alias"]

    def mark_revoked(self, key_id: UUID) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE models.catalyst_virtual_keys
                   SET status = 'revoked', revoked_at = now()
                   WHERE id = %s""",
                (str(key_id),),
            )
