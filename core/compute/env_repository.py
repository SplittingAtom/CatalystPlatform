"""Persistence for the hierarchical env-var store (WS spec 2e20b90c).

Backs ``compute.compute_env_vars`` + ``compute.compute_env_var_secrets``.
Crypto-free by design: the service layer envelope-encrypts and passes
``ciphertext`` in; this layer never sees the wrapping key. Secret plaintext
is never selected into an API-facing model — ``value`` is masked to ``None``
for secrets, with ``is_set`` reporting presence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from uuid import UUID

import psycopg2

from core.base_repository import BaseRepository
from models.env_vars import EnvScopeLevel, EnvVar, EnvVarType
from core.compute.env_errors import DuplicateKeyError, EnvNotFoundError

# Columns selected for an API-facing row (never the secret ciphertext).
_ROW_COLS = (
    "id, scope_level, scope_ref, key, type, value, secret_ref, enabled, "
    "description, created_by, updated_by, created_at, updated_at"
)


@dataclass(frozen=True)
class RawChainRow:
    """A resolution-chain row: carries the secret ciphertext so the service
    can decrypt for injection or mask for the effective view."""

    scope_level: str
    scope_ref: Optional[str]
    key: str
    type: str
    value: Optional[str]
    enabled: bool
    ciphertext: Optional[str]


def _row_to_env_var(row: dict) -> EnvVar:
    """Map a DB row to the API model, masking secret plaintext."""
    is_secret = row["type"] == EnvVarType.SECRET.value
    return EnvVar(
        id=row["id"],
        scope_level=EnvScopeLevel(row["scope_level"]),
        scope_ref=row["scope_ref"],
        key=row["key"],
        type=EnvVarType(row["type"]),
        value=None if is_secret else row["value"],
        is_set=(row["secret_ref"] is not None) if is_secret else (row["value"] is not None),
        enabled=row["enabled"],
        description=row["description"],
        created_by=row["created_by"],
        updated_by=row["updated_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class EnvVarRepository(BaseRepository):
    """DB layer for hierarchical env vars + secrets."""

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def list_owned(
        self, scope_level: EnvScopeLevel, scope_ref: Optional[str]
    ) -> list[EnvVar]:
        """Rows owned by exactly one level (the This-level view)."""
        with self._get_cursor() as cursor:
            if scope_ref is None:
                cursor.execute(
                    f"SELECT {_ROW_COLS} FROM compute_env_vars "
                    "WHERE scope_level = %s AND scope_ref IS NULL ORDER BY key",
                    (scope_level.value,),
                )
            else:
                cursor.execute(
                    f"SELECT {_ROW_COLS} FROM compute_env_vars "
                    "WHERE scope_level = %s AND scope_ref = %s ORDER BY key",
                    (scope_level.value, scope_ref),
                )
            return [_row_to_env_var(r) for r in cursor.fetchall()]

    def get(self, env_id: UUID) -> Optional[EnvVar]:
        with self._get_cursor() as cursor:
            cursor.execute(
                f"SELECT {_ROW_COLS} FROM compute_env_vars WHERE id = %s",
                (str(env_id),),
            )
            row = cursor.fetchone()
            return _row_to_env_var(row) if row else None

    def count_in_scope(self, scope_level: EnvScopeLevel, scope_ref: Optional[str]) -> int:
        with self._get_cursor() as cursor:
            if scope_ref is None:
                cursor.execute(
                    "SELECT COUNT(*) AS n FROM compute_env_vars "
                    "WHERE scope_level = %s AND scope_ref IS NULL",
                    (scope_level.value,),
                )
            else:
                cursor.execute(
                    "SELECT COUNT(*) AS n FROM compute_env_vars "
                    "WHERE scope_level = %s AND scope_ref = %s",
                    (scope_level.value, scope_ref),
                )
            return int(cursor.fetchone()["n"])

    def fetch_chain(self, workspace: Optional[str], project_ref: Optional[str]) -> list[RawChainRow]:
        """All rows visible to a project: platform + this workspace + this
        project. ``workspace``/``project_ref`` may be None to fetch fewer
        tiers (e.g. workspace-only effective view)."""
        clauses = ["(ev.scope_level = 'platform')"]
        params: list = []
        if workspace:
            clauses.append("(ev.scope_level = 'workspace' AND ev.scope_ref = %s)")
            params.append(workspace)
        if project_ref:
            clauses.append("(ev.scope_level = 'project' AND ev.scope_ref = %s)")
            params.append(project_ref)
        sql = (
            "SELECT ev.scope_level, ev.scope_ref, ev.key, ev.type, ev.value, "
            "ev.enabled, s.ciphertext "
            "FROM compute_env_vars ev "
            "LEFT JOIN compute_env_var_secrets s ON s.id = ev.secret_ref "
            "WHERE " + " OR ".join(clauses)
        )
        with self._get_cursor() as cursor:
            cursor.execute(sql, tuple(params))
            return [
                RawChainRow(
                    scope_level=r["scope_level"],
                    scope_ref=r["scope_ref"],
                    key=r["key"],
                    type=r["type"],
                    value=r["value"],
                    enabled=r["enabled"],
                    ciphertext=r["ciphertext"],
                )
                for r in cursor.fetchall()
            ]

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    def create(
        self,
        *,
        scope_level: EnvScopeLevel,
        scope_ref: Optional[str],
        key: str,
        var_type: EnvVarType,
        value: Optional[str],
        ciphertext: Optional[str],
        description: Optional[str],
        actor_id: Optional[UUID],
    ) -> EnvVar:
        """Insert a new var. Secrets store ciphertext in the side table and
        NULL ``value``. Raises :class:`DuplicateKeyError` on unique
        violation."""
        actor = str(actor_id) if actor_id else None
        try:
            with self._get_cursor() as cursor:
                secret_ref = None
                stored_value = value
                if var_type == EnvVarType.SECRET:
                    cursor.execute(
                        "INSERT INTO compute_env_var_secrets (ciphertext) "
                        "VALUES (%s) RETURNING id",
                        (ciphertext,),
                    )
                    secret_ref = cursor.fetchone()["id"]
                    stored_value = None
                cursor.execute(
                    "INSERT INTO compute_env_vars "
                    "(scope_level, scope_ref, key, type, value, secret_ref, "
                    " description, created_by, updated_by) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (
                        scope_level.value,
                        scope_ref,
                        key,
                        var_type.value,
                        stored_value,
                        secret_ref,
                        description,
                        actor,
                        actor,
                    ),
                )
                new_id = cursor.fetchone()["id"]
        except psycopg2.errors.UniqueViolation as e:
            raise DuplicateKeyError(
                f"an env var named '{key}' already exists at this level"
            ) from e
        created = self.get(new_id)
        assert created is not None
        return created

    def update(
        self,
        env_id: UUID,
        *,
        value: Optional[str] = None,
        ciphertext: Optional[str] = None,
        enabled: Optional[bool] = None,
        description: Optional[str] = None,
        set_value: bool = False,
        actor_id: Optional[UUID] = None,
    ) -> EnvVar:
        """Update value/enabled/description. ``set_value`` gates whether a
        value overwrite was requested (so ``value=None`` is distinguishable
        from "leave unchanged"). Secret overwrites replace the ciphertext in
        place."""
        existing = self.get(env_id)
        if existing is None:
            raise EnvNotFoundError(f"env var {env_id} not found")

        with self._get_cursor() as cursor:
            if set_value:
                if existing.type == EnvVarType.SECRET:
                    # Overwrite the ciphertext in the side table (in place).
                    cursor.execute(
                        "UPDATE compute_env_var_secrets s "
                        "SET ciphertext = %s "
                        "FROM compute_env_vars ev "
                        "WHERE ev.id = %s AND ev.secret_ref = s.id",
                        (ciphertext, str(env_id)),
                    )
                else:
                    cursor.execute(
                        "UPDATE compute_env_vars SET value = %s WHERE id = %s",
                        (value, str(env_id)),
                    )
            sets = []
            params: list = []
            if enabled is not None:
                sets.append("enabled = %s")
                params.append(enabled)
            if description is not None:
                sets.append("description = %s")
                params.append(description)
            sets.append("updated_by = %s")
            params.append(str(actor_id) if actor_id else None)
            params.append(str(env_id))
            cursor.execute(
                f"UPDATE compute_env_vars SET {', '.join(sets)} WHERE id = %s",
                tuple(params),
            )
        updated = self.get(env_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------
    # Audit (metadata only — never store values)
    # ------------------------------------------------------------------

    def log_audit(
        self,
        *,
        actor_id: Optional[UUID],
        action: str,
        scope_level: EnvScopeLevel,
        scope_ref: Optional[str],
        key: str,
        var_type: EnvVarType,
    ) -> None:
        """Append a metadata-only audit row (no values, ever)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "INSERT INTO compute_env_var_audit "
                "(actor_id, action, scope_level, scope_ref, key, type) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    str(actor_id) if actor_id else None,
                    action,
                    scope_level.value,
                    scope_ref,
                    key,
                    var_type.value,
                ),
            )

    def purge_audit(self, older_than_hours: int) -> int:
        """Delete audit rows older than the retention window. Returns count."""
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_env_var_audit "
                "WHERE created_at < NOW() - (%s || ' hours')::interval",
                (str(older_than_hours),),
            )
            return cursor.rowcount

    def delete(self, env_id: UUID) -> bool:
        """Delete a row (and its orphaned secret ciphertext, if any).
        Returns False if the row did not exist."""
        existing = self.get(env_id)
        if existing is None:
            return False
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT secret_ref FROM compute_env_vars WHERE id = %s",
                (str(env_id),),
            )
            row = cursor.fetchone()
            secret_ref = row["secret_ref"] if row else None
            cursor.execute("DELETE FROM compute_env_vars WHERE id = %s", (str(env_id),))
            if secret_ref is not None:
                cursor.execute(
                    "DELETE FROM compute_env_var_secrets WHERE id = %s",
                    (str(secret_ref),),
                )
        return True
