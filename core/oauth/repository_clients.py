"""Clients and resources."""

from __future__ import annotations

import json
import secrets
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence

from core.oauth.models import KIND_DYNAMIC, KIND_METADATA_DOCUMENT, KIND_PRE_REGISTERED, Client, Resource
from core.oauth.repository_base import _Base
from models.auth import AuditEventType

_CLIENT_COLUMNS = (
    "id, client_id, kind, client_name, client_uri, redirect_uris, metadata, metadata_fetched_at, "
    "metadata_expires_at, blocked, created_at, last_used_at"
)
_RESOURCE_COLUMNS = "id, slug, resource, display_name, scopes, service_account_id, enabled, kind"
GENERATED_CLIENT_ID_PREFIX = "cmcp_client_"


class ClientQueries(_Base):
    # -- clients -----------------------------------------------------------
    def get_client(self, client_id: str) -> Optional[Client]:
        """By the id the client presents."""
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_CLIENT_COLUMNS} FROM public.oauth_clients WHERE client_id = %s",
                           (client_id,))
            row = cursor.fetchone()
        return Client.from_row(row) if row else None

    def get_client_by_id(self, oauth_client_id: str) -> Optional[Client]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_CLIENT_COLUMNS} FROM public.oauth_clients WHERE id = %s",
                           (oauth_client_id,))
            row = cursor.fetchone()
        return Client.from_row(row) if row else None

    def list_clients(self) -> list[Client]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_CLIENT_COLUMNS} FROM public.oauth_clients "
                           "ORDER BY created_at DESC, client_id")
            return [Client.from_row(r) for r in cursor.fetchall()]

    def save_metadata_client(self, *, client_id: str, client_name: Optional[str], client_uri: Optional[str],
                             redirect_uris: Sequence[str], metadata: Mapping[str, Any],
                             expires_at: datetime, ip_address: Optional[str] = None,
                             user_agent: Optional[str] = None) -> tuple[Client, bool]:
        """Store a fetched metadata document. Returns (client, first time seen).

        Never changes ``blocked``: a refreshed document cannot unblock a client.
        The first sighting of a client is audited (D4).
        """
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO public.oauth_clients
                    (client_id, kind, client_name, client_uri, redirect_uris, metadata,
                     metadata_fetched_at, metadata_expires_at, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (client_id) DO UPDATE SET
                    client_name = EXCLUDED.client_name, client_uri = EXCLUDED.client_uri,
                    redirect_uris = EXCLUDED.redirect_uris, metadata = EXCLUDED.metadata,
                    metadata_fetched_at = EXCLUDED.metadata_fetched_at,
                    metadata_expires_at = EXCLUDED.metadata_expires_at
                WHERE public.oauth_clients.kind = %s
                RETURNING {_CLIENT_COLUMNS}, (xmax = 0) AS created
                """,
                (client_id, KIND_METADATA_DOCUMENT, client_name, client_uri, list(redirect_uris),
                 json.dumps(metadata), now, expires_at, now, KIND_METADATA_DOCUMENT))
            row = cursor.fetchone()
            if row is None:
                raise ValueError("client_id belongs to a registered client")
            created = bool(row["created"])
            if created:
                self._audit(cursor, AuditEventType.OAUTH_CLIENT_REGISTERED,
                            details={"oauth_client_id": str(row["id"]), "kind": KIND_METADATA_DOCUMENT},
                            ip_address=ip_address, user_agent=user_agent)
        return Client.from_row(row), created

    def create_registered_client(self, *, kind: str, client_name: str, redirect_uris: Sequence[str],
                                 client_uri: Optional[str] = None,
                                 metadata: Optional[Mapping[str, Any]] = None,
                                 created_by: Optional[str] = None, ip_address: Optional[str] = None,
                                 user_agent: Optional[str] = None) -> Client:
        """A client with an id Catalyst generates: pre-registered or dynamic."""
        if kind not in (KIND_PRE_REGISTERED, KIND_DYNAMIC):
            raise ValueError("kind")
        client_id = GENERATED_CLIENT_ID_PREFIX + secrets.token_urlsafe(16)
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO public.oauth_clients
                    (client_id, kind, client_name, client_uri, redirect_uris, metadata, created_by, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING {_CLIENT_COLUMNS}
                """,
                (client_id, kind, client_name, client_uri, list(redirect_uris),
                 json.dumps(metadata) if metadata is not None else None, created_by, self._now()))
            row = cursor.fetchone()
            self._audit(cursor, AuditEventType.OAUTH_CLIENT_REGISTERED, user_id=created_by,
                        details={"oauth_client_id": str(row["id"]), "kind": kind},
                        ip_address=ip_address, user_agent=user_agent)
        return Client.from_row(row)

    def set_client_blocked(self, oauth_client_id: str, blocked: bool, *,
                           actor_id: Optional[str] = None) -> Optional[Client]:
        """Block or unblock. Blocking ends every grant of the client in the same transaction."""
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE public.oauth_clients
                SET blocked = %s, blocked_at = %s, blocked_by = %s
                WHERE id = %s AND blocked IS DISTINCT FROM %s
                RETURNING {_CLIENT_COLUMNS}
                """,
                (blocked, now if blocked else None, actor_id if blocked else None, oauth_client_id, blocked))
            row = cursor.fetchone()
            if row is None:  # unknown, or already in that state
                cursor.execute(f"SELECT {_CLIENT_COLUMNS} FROM public.oauth_clients WHERE id = %s",
                               (oauth_client_id,))
                current = cursor.fetchone()
                return Client.from_row(current) if current else None
            revoked = 0
            if blocked:
                cursor.execute(
                    "UPDATE public.oauth_grants SET revoked_at = %s, revoked_reason = 'client_blocked', "
                    "revoked_by = %s WHERE oauth_client_id = %s AND revoked_at IS NULL",
                    (now, actor_id, oauth_client_id))
                revoked = max(cursor.rowcount, 0)
            self._audit(cursor, AuditEventType.OAUTH_CLIENT_CHANGED, user_id=actor_id,
                        details={"oauth_client_id": str(row["id"]),
                                 "action": "blocked" if blocked else "unblocked",
                                 "grants_revoked": revoked})
        return Client.from_row(row)

    def delete_client(self, oauth_client_id: str, *, actor_id: Optional[str] = None) -> bool:
        """Remove a client; its grants, codes and tokens go with it (cascade)."""
        with self._cursor() as cursor:
            cursor.execute("DELETE FROM public.oauth_clients WHERE id = %s RETURNING id, kind",
                           (oauth_client_id,))
            row = cursor.fetchone()
            if row is None:
                return False
            self._audit(cursor, AuditEventType.OAUTH_CLIENT_CHANGED, user_id=actor_id,
                        details={"oauth_client_id": str(row["id"]), "action": "deleted", "kind": row["kind"]})
        return True

    # -- resources ---------------------------------------------------------
    def get_resource(self, resource: str) -> Optional[Resource]:
        """By address, compared exactly (it is the token's audience)."""
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_RESOURCE_COLUMNS} FROM public.oauth_resources WHERE resource = %s",
                           (resource,))
            row = cursor.fetchone()
        return Resource.from_row(row) if row else None

    def list_resources(self) -> list[Resource]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_RESOURCE_COLUMNS} FROM public.oauth_resources ORDER BY slug")
            return [Resource.from_row(r) for r in cursor.fetchall()]

    def save_resource(self, *, slug: str, resource: str, display_name: str,
                      scopes: Sequence[str] = ("read", "write"), service_account_id: Optional[str] = None,
                      enabled: bool = True, kind: Optional[str] = None,
                      actor_id: Optional[str] = None) -> Resource:
        """Create or update the resource with this slug. Without a ``kind`` an
        existing one keeps its own, and a new one is an MCP server."""
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO public.oauth_resources
                    (slug, resource, display_name, scopes, service_account_id, enabled, kind, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, 'mcp'), %s)
                ON CONFLICT (slug) DO UPDATE SET
                    resource = EXCLUDED.resource, display_name = EXCLUDED.display_name,
                    scopes = EXCLUDED.scopes, service_account_id = EXCLUDED.service_account_id,
                    enabled = EXCLUDED.enabled, kind = COALESCE(%s, oauth_resources.kind)
                RETURNING {_RESOURCE_COLUMNS}, (xmax = 0) AS created
                """,
                (slug, resource, display_name, sorted(set(scopes)), service_account_id, enabled, kind, actor_id,
                 kind))
            row = cursor.fetchone()
            self._audit(cursor, AuditEventType.OAUTH_RESOURCE_CHANGED, user_id=actor_id,
                        details={"resource_id": str(row["id"]), "slug": slug, "kind": row["kind"],
                                 "action": "created" if row["created"] else "updated"})
        return Resource.from_row(row)
