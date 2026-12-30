"""Persistence for deployment-scoped serving API keys (D11).

The raw key (``csk_<short-id>_<secret>``) is shown exactly once at mint;
only its SHA-256 hash is stored. ``prefix`` (``csk_<short-id>``) is the
list-view identifier. Revocation is a tombstone (``revoked_at``) so
last-used history survives.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from typing import Any, Optional
from uuid import uuid4

from core.base_repository import BaseRepository

logger = logging.getLogger(__name__)

KEY_PREFIX = "csk"
INSTANCE_TOKEN_PREFIX = "sst"  # instance-bound serving tokens (phase 3, D13)
DEFAULT_RPS_LIMIT = 50


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


def mint_raw_key(kind: str = KEY_PREFIX) -> tuple[str, str]:
    """Return (raw_key, prefix). The prefix doubles as the display id."""
    short_id = secrets.token_hex(4)
    secret = secrets.token_urlsafe(24)
    prefix = f"{kind}_{short_id}"
    return f"{prefix}_{secret}", prefix


class ServingKeysRepository(BaseRepository):

    def create_key(
        self, *, deployment_id: str, name: str, key_hash: str, prefix: str,
        rps_limit: int, created_by: str,
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.keys
                   (id, deployment_id, name, prefix, key_hash, rps_limit, created_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), deployment_id, name, prefix, key_hash,
                 rps_limit, created_by),
            )
            return dict(cursor.fetchone())

    def list_keys(self, deployment_id: str) -> list[dict[str, Any]]:
        """All keys for a deployment, hashes omitted (list view)."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT id, deployment_id, name, prefix, rps_limit,
                          created_by, created_at, last_used_at, revoked_at
                   FROM serving.keys
                   WHERE deployment_id = %s ORDER BY created_at""",
                (deployment_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def get(self, key_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute("SELECT * FROM serving.keys WHERE id = %s", (key_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def active_keys_for_deployments(
        self, deployment_ids: list[str]
    ) -> list[dict[str, Any]]:
        """Router config feed: hash + limits for every active key."""
        if not deployment_ids:
            return []
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT id, deployment_id, prefix, key_hash, rps_limit,
                          created_by
                   FROM serving.keys
                   WHERE deployment_id = ANY(%s::uuid[]) AND revoked_at IS NULL""",
                (deployment_ids,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def revoke(self, key_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.keys SET revoked_at = now()
                   WHERE id = %s AND revoked_at IS NULL RETURNING *""",
                (key_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    # -- instance-bound serving tokens (phase 3, D13) ----------------------

    def create_instance_token(
        self, *, token_hash: str, prefix: str, workspace: str,
        instance_slug: str, instance_id: Optional[str],
        owner_id: Optional[str], owner_name: Optional[str],
    ) -> dict[str, Any]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """INSERT INTO serving.instance_tokens
                   (id, token_hash, prefix, workspace, instance_slug,
                    instance_id, owner_id, owner_name)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING *""",
                (str(uuid4()), token_hash, prefix, workspace, instance_slug,
                 instance_id, owner_id, owner_name),
            )
            return dict(cursor.fetchone())

    def revoke_instance_token(self, token_id: str) -> Optional[dict[str, Any]]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """UPDATE serving.instance_tokens SET revoked_at = now()
                   WHERE id = %s AND revoked_at IS NULL RETURNING *""",
                (token_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def active_instance_tokens(self) -> list[dict[str, Any]]:
        """Router config feed: workspace-scoped instance credentials."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """SELECT id, token_hash, prefix, workspace, instance_slug,
                          owner_id, owner_name
                   FROM serving.instance_tokens WHERE revoked_at IS NULL""")
            return [dict(r) for r in cursor.fetchall()]

    def touch_last_used(self, key_ids: list[str]) -> None:
        """Batch last-used stamping (called by the router's flush loop)."""
        if not key_ids:
            return
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE serving.keys SET last_used_at = now() WHERE id = ANY(%s::uuid[])",
                (key_ids,),
            )
