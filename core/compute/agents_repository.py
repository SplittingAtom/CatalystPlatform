"""Persistence for the Catalyst Agents control plane (spec fc2ee8af §3).

Tenancy is structural: every read takes a :class:`Scope` and every SQL
statement carries the Workspace + principal predicate (``_TENANT``), and every
write stamps them. Visibility rules that widen a read (gallery/catalog rows,
workspace-shared rows, platform rules) are explicit per method. Credential
ciphertext never leaves this layer in an API-facing model.
"""

from __future__ import annotations

from dataclasses import dataclass

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

import psycopg2
import psycopg2.errors
from psycopg2.extras import Json

from core.base_repository import BaseRepository
from models.agents import (
    AgentDefinition, AgentMessage, AgentSession, AgentSettings, ApprovalRequest, ApprovalStatus,
    AgentServiceAccount, DefinitionScope, McpConnection, McpConnectionSecrets, McpOAuthClient, McpOAuthState, McpRegistration, MemoryFile, MessageKind, RuleEffect, RuleScope,
    Scope, Skill, SkillScope, ToolRule,
)

# Appended to every tenant-scoped predicate: the Workspace and the acting principal.
_TENANT = "workspace_ref = %s AND COALESCE(user_id, service_account_id) = %s"


def _tenant_params(scope: Scope) -> tuple[str, str]:
    return scope.workspace_ref, str(scope.principal.id)


def _principal_cols(scope: Scope) -> tuple[Optional[str], Optional[str]]:
    p = scope.principal
    return (str(p.user_id) if p.user_id else None, str(p.service_account_id) if p.service_account_id else None)


def _connection_view(row: dict[str, Any]) -> McpConnection:
    return McpConnection(
        **{k: v for k, v in row.items() if not k.endswith("_enc")},
        has_access_token=row.get("access_token_enc") is not None,
        has_refresh_token=row.get("refresh_token_enc") is not None,
        has_api_key=row.get("api_key_enc") is not None,
    )


@dataclass(frozen=True)
class ExpiredApproval:
    """One row the TTL sweep expired (metadata only; never the args)."""
    session_id: UUID
    request_id: str
    tool: str
    runtime_id: Optional[UUID]


class VersionConflict(RuntimeError):
    """A concurrent write took this (scope, owner, slug, version)."""


def personal_owner_ref(scope: Scope) -> str:
    """Personal families are per (Workspace, principal) — the same slug in two
    Workspaces is two families."""
    return f"{scope.workspace_ref}/{scope.principal.id}"


class AgentsRepository(BaseRepository):
    """DB layer for agents, sessions, messages, skills, MCP, settings, rules, approvals, memory."""

    # ------------------------------------------------------------------ definitions
    def create_definition(self, scope: Scope, *, definition_scope: DefinitionScope, slug: str, frontmatter: dict,
                          system_prompt: str, version: int = 1, source: str = "db",
                          created_by: Optional[UUID] = None, owner_ref: Optional[str] = None) -> AgentDefinition:
        gallery = definition_scope == DefinitionScope.GALLERY
        if owner_ref is None:
            owner_ref = None if gallery else (personal_owner_ref(scope) if definition_scope == DefinitionScope.PERSONAL else scope.workspace_ref)
        uid, said = (None, None) if gallery else _principal_cols(scope)
        try:
            with self._get_cursor() as cur:
                cur.execute(
                    "INSERT INTO agent_definitions (scope, owner_ref, workspace_ref, user_id, service_account_id, slug, version, "
                    "frontmatter, system_prompt, source, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                    (definition_scope.value, owner_ref, None if gallery else scope.workspace_ref, uid, said, slug, version,
                     Json(frontmatter), system_prompt, source, str(created_by) if created_by else None),
                )
                return AgentDefinition(**cur.fetchone())
        except psycopg2.errors.UniqueViolation as e:
            raise VersionConflict(f"{definition_scope.value} agent '{slug}' v{version} already exists") from e

    def list_definitions(self, scope: Scope, *, include_deprecated: bool = False) -> list[AgentDefinition]:
        """Gallery ∪ this Workspace's shared agents ∪ the principal's personal agents."""
        sql = ("SELECT * FROM agent_definitions WHERE (scope = 'gallery' "
               "OR (scope = 'workspace' AND workspace_ref = %s) "
               f"OR (scope = 'personal' AND {_TENANT}))")
        if not include_deprecated:
            sql += " AND deprecated_at IS NULL"
        with self._get_cursor() as cur:
            cur.execute(sql + " ORDER BY scope, slug, version DESC", (scope.workspace_ref, *_tenant_params(scope)))
            return [AgentDefinition(**r) for r in cur.fetchall()]

    def latest_definition(self, definition_scope: DefinitionScope, owner_ref: Optional[str], slug: str) -> Optional[AgentDefinition]:
        """Newest version of (scope, owner_ref, slug), deprecated or not (no tenant: owner_ref IS the key)."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM agent_definitions WHERE scope = %s AND COALESCE(owner_ref, '') = %s AND slug = %s "
                "ORDER BY version DESC LIMIT 1",
                (definition_scope.value, owner_ref or "", slug),
            )
            row = cur.fetchone()
            return AgentDefinition(**row) if row else None

    def get_definition_version(self, scope: Scope, definition_id: UUID, version: int) -> Optional[AgentDefinition]:
        """The pinned (slug, version) row of the definition family ``definition_id`` belongs to."""
        base = self.get_definition(scope, definition_id)
        if base is None:
            return None
        if base.version == version:
            return base
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM agent_definitions WHERE scope = %s AND COALESCE(owner_ref, '') = %s AND slug = %s AND version = %s",
                (base.scope.value, base.owner_ref or "", base.slug, version),
            )
            row = cur.fetchone()
            return AgentDefinition(**row) if row else None

    def deprecate_definition(self, scope: Scope, definition_id: UUID) -> Optional[AgentDefinition]:
        """Mark one version deprecated; only the owner (personal) or a workspace member (workspace) may — enforced by the visibility predicate."""
        with self._get_cursor() as cur:
            cur.execute(
                "UPDATE agent_definitions SET deprecated_at = COALESCE(deprecated_at, NOW()) WHERE id = %s AND scope <> 'gallery' AND source = 'db' AND ("
                f"(scope = 'workspace' AND workspace_ref = %s) OR (scope = 'personal' AND {_TENANT})) RETURNING *",
                (str(definition_id), scope.workspace_ref, *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return AgentDefinition(**row) if row else None

    def get_definition(self, scope: Scope, definition_id: UUID) -> Optional[AgentDefinition]:
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM agent_definitions WHERE id = %s AND (scope = 'gallery' "
                "OR (scope = 'workspace' AND workspace_ref = %s) "
                f"OR (scope = 'personal' AND {_TENANT}))",
                (str(definition_id), scope.workspace_ref, *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return AgentDefinition(**row) if row else None

    # ------------------------------------------------------------------ sessions
    def create_session(self, scope: Scope, *, session_id: UUID, runtime_id: Optional[UUID],
                       agent_definition_id: Optional[UUID] = None, agent_version: Optional[int] = None,
                       project_ref: Optional[str] = None, title: Optional[str] = None,
                       forked_from_message_id: Optional[UUID] = None) -> AgentSession:
        uid, said = _principal_cols(scope)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO agent_sessions (id, runtime_id, workspace_ref, user_id, service_account_id, agent_definition_id, "
                "agent_version, project_ref, title, forked_from_message_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (str(session_id), str(runtime_id) if runtime_id else None, scope.workspace_ref, uid, said,
                 str(agent_definition_id) if agent_definition_id else None, agent_version, project_ref, title,
                 str(forked_from_message_id) if forked_from_message_id else None),
            )
            return AgentSession(**cur.fetchone())

    def get_session(self, scope: Scope, session_id: UUID) -> Optional[AgentSession]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM agent_sessions WHERE id = %s AND {_TENANT}", (str(session_id), *_tenant_params(scope)))
            row = cur.fetchone()
            return AgentSession(**row) if row else None

    def list_sessions(self, scope: Scope, *, limit: int = 50, status: str = "active") -> list[AgentSession]:
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM agent_sessions WHERE {_TENANT} AND status = %s "
                "ORDER BY COALESCE(last_turn_at, created_at) DESC LIMIT %s",
                (*_tenant_params(scope), status, limit),
            )
            return [AgentSession(**r) for r in cur.fetchall()]

    def claim_turn(self, scope: Scope, session_id: UUID, turn_id: UUID, *, stale_after_seconds: int) -> bool:
        """Atomically mark the session as running ``turn_id``. False when another
        turn holds it (unless that claim is older than ``stale_after_seconds``)."""
        with self._get_cursor() as cur:
            cur.execute(
                "UPDATE agent_sessions SET active_turn_id = %s, active_turn_started_at = NOW() "
                f"WHERE id = %s AND {_TENANT} AND (active_turn_id IS NULL "
                "OR active_turn_started_at < NOW() - make_interval(secs => %s)) RETURNING id",
                (str(turn_id), str(session_id), *_tenant_params(scope), stale_after_seconds),
            )
            return cur.fetchone() is not None

    def release_turn(self, scope: Scope, session_id: UUID, turn_id: UUID) -> None:
        with self._get_cursor() as cur:
            cur.execute(
                f"UPDATE agent_sessions SET active_turn_id = NULL, active_turn_started_at = NULL WHERE id = %s AND active_turn_id = %s AND {_TENANT}",
                (str(session_id), str(turn_id), *_tenant_params(scope)),
            )

    def touch_session(self, scope: Scope, session_id: UUID, *, title: Optional[str] = None) -> None:
        with self._get_cursor() as cur:
            cur.execute(
                f"UPDATE agent_sessions SET last_turn_at = NOW(), title = COALESCE(%s, title) WHERE id = %s AND {_TENANT}",
                (title, str(session_id), *_tenant_params(scope)),
            )

    # ------------------------------------------------------------------ messages
    def append_message(self, scope: Scope, *, session_id: UUID, seq: int, role: str, kind: MessageKind,
                       content: dict, turn_id: Optional[UUID] = None, parent_message_id: Optional[UUID] = None,
                       blob_ref: Optional[str] = None, usage: Optional[dict] = None,
                       message_id: Optional[UUID] = None) -> AgentMessage:
        uid, said = _principal_cols(scope)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO agent_messages (id, session_id, workspace_ref, user_id, service_account_id, parent_message_id, turn_id, "
                "seq, role, kind, content, blob_ref, usage) "
                f"SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s WHERE EXISTS (SELECT 1 FROM agent_sessions WHERE id = %s AND {_TENANT}) "
                "RETURNING *",
                (str(message_id or uuid.uuid4()), str(session_id), scope.workspace_ref, uid, said,
                 str(parent_message_id) if parent_message_id else None,
                 str(turn_id) if turn_id else None, seq, role, kind.value, Json(content), blob_ref,
                 Json(usage) if usage is not None else None, str(session_id), *_tenant_params(scope)),
            )
            row = cur.fetchone()
            if row is None:
                raise LookupError(f"session {session_id} not visible in this scope")
            return AgentMessage(**row)

    def last_message(self, scope: Scope, session_id: UUID) -> Optional[AgentMessage]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM agent_messages WHERE session_id = %s AND {_TENANT} ORDER BY seq DESC LIMIT 1",
                        (str(session_id), *_tenant_params(scope)))
            row = cur.fetchone()
            return AgentMessage(**row) if row else None

    def list_artifacts(self, scope: Scope, session_id: UUID, *, limit: int = 500) -> list[AgentMessage]:
        """A session's artifact rows (D10), oldest first; filtered in SQL, not in Python."""
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM agent_messages WHERE session_id = %s AND kind = 'artifact' AND {_TENANT} ORDER BY seq LIMIT %s",
                (str(session_id), *_tenant_params(scope), limit),
            )
            return [AgentMessage(**r) for r in cur.fetchall()]

    def list_messages(self, scope: Scope, session_id: UUID, *, since_seq: int = 0, limit: int = 1000) -> list[AgentMessage]:
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM agent_messages WHERE session_id = %s AND seq > %s AND {_TENANT} ORDER BY seq LIMIT %s",
                (str(session_id), since_seq, *_tenant_params(scope), limit),
            )
            return [AgentMessage(**r) for r in cur.fetchall()]

    def search_messages(self, scope: Scope, query: str, *, limit: int = 50) -> list[AgentMessage]:
        """Full-text search over the principal's own messages (tsvector, D11 layer 2)."""
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM agent_messages WHERE {_TENANT} AND tsv @@ plainto_tsquery('english', %s) "
                "ORDER BY ts_rank(tsv, plainto_tsquery('english', %s)) DESC, created_at DESC LIMIT %s",
                (*_tenant_params(scope), query, query, limit),
            )
            return [AgentMessage(**r) for r in cur.fetchall()]

    # ------------------------------------------------------------------ skills
    def create_skill(self, scope: Scope, *, skill_scope: SkillScope, slug: str, frontmatter: dict,
                     bundle_ref: Optional[str], version: int = 1, source: str = "db",
                     created_by: Optional[UUID] = None) -> Skill:
        catalog = skill_scope == SkillScope.CATALOG
        owner_ref = None if catalog else (str(scope.principal.id) if skill_scope == SkillScope.PERSONAL else scope.workspace_ref)
        uid, said = (None, None) if catalog else _principal_cols(scope)
        try:
            with self._get_cursor() as cur:
                cur.execute(
                    "INSERT INTO skills (scope, owner_ref, workspace_ref, user_id, service_account_id, slug, version, frontmatter, "
                    "bundle_ref, source, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                    (skill_scope.value, owner_ref, None if catalog else scope.workspace_ref, uid, said, slug, version,
                     Json(frontmatter), bundle_ref, source, str(created_by) if created_by else None),
                )
                return Skill(**cur.fetchone())
        except psycopg2.errors.UniqueViolation as e:
            raise VersionConflict(f"{skill_scope.value} skill '{slug}' v{version} already exists") from e

    def get_skill(self, scope: Scope, skill_id: UUID) -> Optional[Skill]:
        """One skill visible to the principal (catalog, this Workspace's, or their personal one)."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM skills WHERE id = %s AND (scope = 'catalog' "
                f"OR (scope = 'workspace' AND workspace_ref = %s) OR (scope = 'personal' AND {_TENANT}))",
                (str(skill_id), scope.workspace_ref, *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return Skill(**row) if row else None

    def latest_skill(self, skill_scope: SkillScope, owner_ref: Optional[str], slug: str) -> Optional[Skill]:
        """Newest version of a skill family (caller already resolved the family through get_skill)."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM skills WHERE scope = %s AND COALESCE(owner_ref, '') = %s AND slug = %s ORDER BY version DESC LIMIT 1",
                (skill_scope.value, owner_ref or "", slug),
            )
            row = cur.fetchone()
            return Skill(**row) if row else None

    def deprecate_skill(self, scope: Scope, skill_id: UUID) -> Optional[Skill]:
        """Soft-delete every version of a personal/workspace skill family the principal can see."""
        base = self.get_skill(scope, skill_id)
        if base is None or base.scope == SkillScope.CATALOG:
            return None
        with self._get_cursor() as cur:
            cur.execute(
                "UPDATE skills SET deprecated_at = NOW() WHERE scope = %s AND COALESCE(owner_ref, '') = %s AND slug = %s "
                "AND deprecated_at IS NULL RETURNING *",
                (base.scope.value, base.owner_ref or "", base.slug),
            )
            rows = cur.fetchall()
            return Skill(**rows[-1]) if rows else base

    def delete_skill_row(self, skill_id: UUID) -> None:
        """Remove a row whose bundle upload failed (never a row with a bundle)."""
        with self._get_cursor() as cur:
            cur.execute("DELETE FROM skills WHERE id = %s AND bundle_ref IS NULL", (str(skill_id),))

    def set_skill_bundle(self, skill_id: UUID, bundle_ref: str) -> Skill:
        """Attach the stored bundle to a freshly inserted row (key embeds the row id)."""
        with self._get_cursor() as cur:
            cur.execute("UPDATE skills SET bundle_ref = %s WHERE id = %s RETURNING *", (bundle_ref, str(skill_id)))
            return Skill(**cur.fetchone())

    def list_skills(self, scope: Scope) -> list[Skill]:
        """Catalog ∪ Workspace skills ∪ the principal's personal skills."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM skills WHERE deprecated_at IS NULL AND (scope = 'catalog' "
                f"OR (scope = 'workspace' AND workspace_ref = %s) OR (scope = 'personal' AND {_TENANT})) "
                "ORDER BY scope, slug, version DESC",
                (scope.workspace_ref, *_tenant_params(scope)),
            )
            return [Skill(**r) for r in cur.fetchall()]

    # ------------------------------------------------------------------ MCP
    def create_registration(self, scope: Scope, *, registration_scope: str, name: str, url: str,
                            auth_kind: str = "oauth") -> McpRegistration:
        owner_ref = scope.workspace_ref if registration_scope == "workspace" else str(scope.principal.id)
        uid, said = _principal_cols(scope)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_registrations (scope, owner_ref, workspace_ref, user_id, service_account_id, name, url, auth_kind) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (registration_scope, owner_ref, scope.workspace_ref, uid, said, name, url, auth_kind),
            )
            return McpRegistration(**cur.fetchone())

    def list_registrations(self, scope: Scope) -> list[McpRegistration]:
        """Workspace-registered servers ∪ the principal's personal registrations."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM mcp_registrations WHERE (scope = 'workspace' AND workspace_ref = %s) "
                f"OR (scope = 'personal' AND {_TENANT}) ORDER BY scope, name",
                (scope.workspace_ref, *_tenant_params(scope)),
            )
            return [McpRegistration(**r) for r in cur.fetchall()]

    def upsert_connection(self, scope: Scope, *, registration_id: UUID, issuer: Optional[str] = None,
                          access_token_enc: Optional[str] = None, refresh_token_enc: Optional[str] = None,
                          api_key_enc: Optional[str] = None, scopes: Optional[list[str]] = None,
                          expires_at: Optional[datetime] = None, status: str = "connected",
                          consented_tools_hash: Optional[str] = None) -> McpConnection:
        """Write-only credentials: ciphertext in, presence flags out (D7)."""
        uid, said = _principal_cols(scope)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_connections (registration_id, workspace_ref, user_id, service_account_id, issuer, access_token_enc, "
                "refresh_token_enc, api_key_enc, scopes, expires_at, status, consented_tools_hash) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (registration_id, COALESCE(user_id, service_account_id)) DO UPDATE SET issuer = EXCLUDED.issuer, "
                "access_token_enc = EXCLUDED.access_token_enc, refresh_token_enc = EXCLUDED.refresh_token_enc, "
                "api_key_enc = EXCLUDED.api_key_enc, scopes = EXCLUDED.scopes, expires_at = EXCLUDED.expires_at, "
                "status = EXCLUDED.status, consented_tools_hash = EXCLUDED.consented_tools_hash RETURNING *",
                (str(registration_id), scope.workspace_ref, uid, said, issuer, access_token_enc, refresh_token_enc,
                 api_key_enc, list(scopes or []), expires_at, status, consented_tools_hash),
            )
            return _connection_view(cur.fetchone())

    def list_connections(self, scope: Scope) -> list[McpConnection]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM mcp_connections WHERE {_TENANT} ORDER BY created_at", _tenant_params(scope))
            return [_connection_view(r) for r in cur.fetchall()]

    _REGISTRATION_VISIBLE = f"((scope = 'workspace' AND workspace_ref = %s) OR (scope = 'personal' AND {_TENANT}))"
    _CONNECTION_COLS = frozenset({"issuer", "access_token_enc", "refresh_token_enc", "api_key_enc", "scopes", "expires_at",
                                  "status", "consented_tools_hash", "exposed_tools", "consented_snapshot"})
    _CONNECTION_ARRAY_COLS = frozenset({"scopes", "exposed_tools"})
    _CONNECTION_JSON_COLS = frozenset({"consented_snapshot"})

    def get_registration(self, scope: Scope, registration_id: UUID) -> Optional[McpRegistration]:
        """A workspace registration of this Workspace, or the principal's own personal one."""
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM mcp_registrations WHERE id = %s AND {self._REGISTRATION_VISIBLE}",
                (str(registration_id), scope.workspace_ref, *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return McpRegistration(**row) if row else None

    def delete_registration(self, scope: Scope, registration_id: UUID) -> bool:
        """Delete a visible registration (the route decides who may: author, workspace admin, super-admin)."""
        with self._get_cursor() as cur:
            cur.execute(
                f"DELETE FROM mcp_registrations WHERE id = %s AND {self._REGISTRATION_VISIBLE}",
                (str(registration_id), scope.workspace_ref, *_tenant_params(scope)),
            )
            return cur.rowcount > 0

    def set_registration_tools(self, scope: Scope, registration_id: UUID, *, tools_hash: str, snapshot: Any) -> bool:
        """Pin the server's tools/list (SHA-256 + snapshot) on a visible registration."""
        with self._get_cursor() as cur:
            cur.execute(
                f"UPDATE mcp_registrations SET tools_hash = %s, tools_snapshot = %s, updated_at = NOW() "
                f"WHERE id = %s AND {self._REGISTRATION_VISIBLE}",
                (tools_hash, Json(snapshot), str(registration_id), scope.workspace_ref, *_tenant_params(scope)),
            )
            return cur.rowcount > 0

    def get_connection(self, scope: Scope, connection_id: UUID) -> Optional[McpConnection]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM mcp_connections WHERE id = %s AND {_TENANT}", (str(connection_id), *_tenant_params(scope)))
            row = cur.fetchone()
            return _connection_view(row) if row else None

    def connection_for_registration(self, scope: Scope, registration_id: UUID) -> Optional[McpConnection]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM mcp_connections WHERE registration_id = %s AND {_TENANT}",
                        (str(registration_id), *_tenant_params(scope)))
            row = cur.fetchone()
            return _connection_view(row) if row else None

    def update_connection(self, scope: Scope, connection_id: UUID, **fields: Any) -> Optional[McpConnection]:
        """Partial update over an allow-list of columns; arrays/JSON are cast explicitly."""
        unknown = set(fields) - self._CONNECTION_COLS
        if unknown or not fields:
            raise ValueError(f"update_connection: unsupported or empty column set {sorted(unknown)}")
        sets, params = [], []
        for col in sorted(fields):
            value = fields[col]
            if col in self._CONNECTION_ARRAY_COLS:
                sets.append(f"{col} = %s::text[]"); params.append([str(v) for v in (value or [])])
            elif col in self._CONNECTION_JSON_COLS:
                sets.append(f"{col} = %s"); params.append(Json(value) if value is not None else None)
            else:
                sets.append(f"{col} = %s"); params.append(value)
        with self._get_cursor() as cur:
            cur.execute(
                f"UPDATE mcp_connections SET {', '.join(sets)}, updated_at = NOW() WHERE id = %s AND {_TENANT} RETURNING *",
                (*params, str(connection_id), *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return _connection_view(row) if row else None

    def delete_connection(self, scope: Scope, connection_id: UUID) -> bool:
        with self._get_cursor() as cur:
            cur.execute(f"DELETE FROM mcp_connections WHERE id = %s AND {_TENANT}", (str(connection_id), *_tenant_params(scope)))
            return cur.rowcount > 0

    def list_connection_secrets(self, scope: Scope, connection_ids: list[UUID]) -> list[McpConnectionSecrets]:
        """Wake-time only: ciphertext rows for the principal's listed connections (never API-facing)."""
        if not connection_ids:
            return []
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT id, registration_id, status, issuer, access_token_enc, refresh_token_enc, api_key_enc, scopes, "
                f"expires_at, exposed_tools, consented_tools_hash, consented_snapshot FROM mcp_connections WHERE id = ANY(%s::uuid[]) AND {_TENANT}",
                ([str(i) for i in connection_ids], *_tenant_params(scope)),
            )
            return [McpConnectionSecrets(**r) for r in cur.fetchall()]

    # ------------------------------------------------------------------ MCP OAuth (control-plane client)
    def get_oauth_client(self, registration_id: UUID, issuer: str) -> Optional[McpOAuthClient]:
        """Keyed by a registration the caller already resolved through get_registration."""
        with self._get_cursor() as cur:
            cur.execute("SELECT * FROM mcp_oauth_clients WHERE registration_id = %s AND issuer = %s", (str(registration_id), issuer))
            row = cur.fetchone()
            return McpOAuthClient(**row) if row else None

    def upsert_oauth_client(self, registration_id: UUID, *, issuer: str, client_id: str, client_secret_enc: Optional[str],
                            auth_method: str, metadata: Optional[dict[str, Any]]) -> McpOAuthClient:
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_oauth_clients (registration_id, issuer, client_id, client_secret_enc, auth_method, metadata) "
                "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (registration_id, issuer) DO UPDATE SET client_id = EXCLUDED.client_id, "
                "client_secret_enc = EXCLUDED.client_secret_enc, auth_method = EXCLUDED.auth_method, metadata = EXCLUDED.metadata, "
                "updated_at = NOW() RETURNING *",
                (str(registration_id), issuer, client_id, client_secret_enc, auth_method, Json(metadata) if metadata is not None else None),
            )
            return McpOAuthClient(**cur.fetchone())

    def create_oauth_state(self, scope: Scope, *, state: str, registration_id: UUID, code_verifier_enc: str, resource: Optional[str],
                           scope_requested: Optional[str], issuer: Optional[str], token_endpoint: Optional[str], redirect_uri: str,
                           expires_at: datetime) -> None:
        if scope.principal.user_id is None:
            raise ValueError("OAuth connections are made by users, not service accounts")
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_oauth_states (state, registration_id, workspace_ref, user_id, code_verifier_enc, resource, "
                "scope_requested, issuer, token_endpoint, redirect_uri, expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (state, str(registration_id), scope.workspace_ref, str(scope.principal.user_id), code_verifier_enc, resource,
                 scope_requested, issuer, token_endpoint, redirect_uri, expires_at),
            )

    def pop_oauth_state(self, state: str, user_id: UUID) -> Optional[McpOAuthState]:
        """Consume an unexpired state row that belongs to this user (single use)."""
        with self._get_cursor() as cur:
            cur.execute(
                "DELETE FROM mcp_oauth_states WHERE state = %s AND user_id = %s AND expires_at > NOW() RETURNING *",
                (state, str(user_id)),
            )
            row = cur.fetchone()
            return McpOAuthState(**row) if row else None

    def purge_oauth_states(self) -> int:
        with self._get_cursor() as cur:
            cur.execute("DELETE FROM mcp_oauth_states WHERE expires_at <= NOW()")
            return cur.rowcount

    # ------------------------------------------------------------------ headless (D12)
    def get_agent_service_account(self, workspace_ref: str) -> Optional[AgentServiceAccount]:
        with self._get_cursor() as cur:
            cur.execute("SELECT * FROM agent_service_accounts WHERE workspace_ref = %s", (workspace_ref,))
            row = cur.fetchone()
            return AgentServiceAccount(**row) if row else None

    def get_agent_service_account_by_id(self, service_account_id: UUID) -> Optional[AgentServiceAccount]:
        with self._get_cursor() as cur:
            cur.execute("SELECT * FROM agent_service_accounts WHERE service_account_id = %s", (str(service_account_id),))
            row = cur.fetchone()
            return AgentServiceAccount(**row) if row else None

    def create_agent_service_account(self, *, workspace_ref: str, service_account_id: UUID, api_key_enc: str,
                                     created_by: Optional[UUID]) -> Optional[AgentServiceAccount]:
        """Seal the Workspace's SA key once: None when another seal already landed (the caller lost the race)."""
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO agent_service_accounts (workspace_ref, service_account_id, api_key_enc, created_by) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (workspace_ref) DO NOTHING RETURNING *",
                (workspace_ref, str(service_account_id), api_key_enc, str(created_by) if created_by else None),
            )
            row = cur.fetchone()
            return AgentServiceAccount(**row) if row else None

    def get_published_definition(self, definition_id: UUID) -> Optional[AgentDefinition]:
        """A gallery or workspace-published definition by id (never personal): what a headless run or a
        Reaction may target without a human principal in scope."""
        with self._get_cursor() as cur:
            cur.execute("SELECT * FROM agent_definitions WHERE id = %s AND scope IN ('gallery', 'workspace') AND deprecated_at IS NULL",
                        (str(definition_id),))
            row = cur.fetchone()
            return AgentDefinition(**row) if row else None

    def connection_ciphertext(self, scope: Scope, connection_id: UUID) -> Optional[dict[str, Optional[str]]]:
        """The envelope ciphertext for wake-time injection only (never API-facing)."""
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT access_token_enc, refresh_token_enc, api_key_enc FROM mcp_connections WHERE id = %s AND {_TENANT}",
                (str(connection_id), *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    # ------------------------------------------------------------------ settings
    # uuid[] columns are read as text[] so psycopg2 (no uuid array typecaster) yields a list, not "{…}"
    _SETTINGS_COLS = ("default_agent_id, default_model, approval_mode, enabled_skills::text[] AS enabled_skills, "
                      "disabled_skills::text[] AS disabled_skills, enabled_connections::text[] AS enabled_connections, ui_prefs")

    def get_user_settings(self, user_id: UUID, workspace_ref: Optional[str]) -> Optional[AgentSettings]:
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT {self._SETTINGS_COLS} FROM agent_user_settings WHERE user_id = %s AND COALESCE(workspace_ref, '') = %s",
                (str(user_id), workspace_ref or ""),
            )
            row = cur.fetchone()
            return AgentSettings(**row) if row else None

    def upsert_user_settings(self, user_id: UUID, workspace_ref: Optional[str], settings: AgentSettings) -> AgentSettings:
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO agent_user_settings (user_id, workspace_ref, default_agent_id, default_model, approval_mode, "
                "enabled_skills, disabled_skills, enabled_connections, ui_prefs) VALUES (%s,%s,%s,%s,%s,%s::uuid[],%s::uuid[],%s::uuid[],%s) "
                "ON CONFLICT (user_id, COALESCE(workspace_ref, '')) DO UPDATE SET default_agent_id = EXCLUDED.default_agent_id, "
                "default_model = EXCLUDED.default_model, approval_mode = EXCLUDED.approval_mode, enabled_skills = EXCLUDED.enabled_skills, "
                "disabled_skills = EXCLUDED.disabled_skills, "
                f"enabled_connections = EXCLUDED.enabled_connections, ui_prefs = EXCLUDED.ui_prefs RETURNING {self._SETTINGS_COLS}",
                (str(user_id), workspace_ref, *_settings_params(settings)),
            )
            return AgentSettings(**cur.fetchone())

    def get_workspace_defaults(self, workspace_ref: str) -> Optional[AgentSettings]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT {self._SETTINGS_COLS} FROM agent_workspace_defaults WHERE workspace_ref = %s", (workspace_ref,))
            row = cur.fetchone()
            return AgentSettings(**row) if row else None

    def upsert_workspace_defaults(self, workspace_ref: str, settings: AgentSettings, *, set_by: Optional[UUID]) -> AgentSettings:
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO agent_workspace_defaults (workspace_ref, default_agent_id, default_model, approval_mode, enabled_skills, "
                "disabled_skills, enabled_connections, ui_prefs, set_by) VALUES (%s,%s,%s,%s,%s::uuid[],%s::uuid[],%s::uuid[],%s,%s) "
                "ON CONFLICT (workspace_ref) DO UPDATE SET default_agent_id = EXCLUDED.default_agent_id, default_model = EXCLUDED.default_model, "
                "approval_mode = EXCLUDED.approval_mode, enabled_skills = EXCLUDED.enabled_skills, disabled_skills = EXCLUDED.disabled_skills, "
                "enabled_connections = EXCLUDED.enabled_connections, "
                f"ui_prefs = EXCLUDED.ui_prefs, set_by = EXCLUDED.set_by RETURNING {self._SETTINGS_COLS}",
                (workspace_ref, *_settings_params(settings), str(set_by) if set_by else None),
            )
            return AgentSettings(**cur.fetchone())

    # ------------------------------------------------------------------ tool rules
    def create_rule(self, scope: Optional[Scope], *, rule_scope: RuleScope, effect: RuleEffect, tool_glob: str,
                    arg_pattern: Optional[str] = None, created_by: Optional[UUID] = None) -> ToolRule:
        if rule_scope == RuleScope.PLATFORM:
            params: tuple = (rule_scope.value, None, None, None, None)
        else:
            if scope is None:
                raise ValueError("workspace/user rules need a scope")
            uid, said = _principal_cols(scope) if rule_scope == RuleScope.USER else (None, None)
            scope_ref = scope.workspace_ref if rule_scope == RuleScope.WORKSPACE else str(scope.principal.id)
            params = (rule_scope.value, scope_ref, scope.workspace_ref, uid, said)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO tool_rules (scope, scope_ref, workspace_ref, user_id, service_account_id, effect, tool_glob, arg_pattern, created_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (*params, effect.value, tool_glob, arg_pattern, str(created_by) if created_by else None),
            )
            return ToolRule(**cur.fetchone())

    def list_rules(self, scope: Scope) -> list[ToolRule]:
        """Platform rules ∪ this Workspace's rules ∪ the principal's own rules (D9 order by scope)."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM tool_rules WHERE scope = 'platform' OR (scope = 'workspace' AND workspace_ref = %s) "
                f"OR (scope = 'user' AND {_TENANT}) ORDER BY CASE scope WHEN 'platform' THEN 0 WHEN 'workspace' THEN 1 ELSE 2 END, created_at",
                (scope.workspace_ref, *_tenant_params(scope)),
            )
            return [ToolRule(**r) for r in cur.fetchall()]

    # ------------------------------------------------------------------ approvals
    def create_approval(self, scope: Scope, *, session_id: UUID, request_id: str, tool: str, args_hash_hmac: str,
                        args: dict, risk: dict, expires_at: datetime, turn_id: Optional[UUID] = None,
                        call_id: Optional[str] = None) -> ApprovalRequest:
        uid, said = _principal_cols(scope)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO approval_requests (session_id, workspace_ref, user_id, service_account_id, turn_id, call_id, request_id, tool, "
                "args_hash_hmac, args, risk, expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (str(session_id), scope.workspace_ref, uid, said, str(turn_id) if turn_id else None, call_id, request_id,
                 tool, args_hash_hmac, Json(args), Json(risk), expires_at),
            )
            return ApprovalRequest(**cur.fetchone())

    def get_approval(self, scope: Scope, session_id: UUID, request_id: str) -> Optional[ApprovalRequest]:
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM approval_requests WHERE session_id = %s AND request_id = %s AND {_TENANT}",
                (str(session_id), request_id, *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return ApprovalRequest(**row) if row else None

    def list_approvals(self, scope: Scope, *, status: Optional[ApprovalStatus] = None, limit: int = 100) -> list[ApprovalRequest]:
        with self._get_cursor() as cur:
            cur.execute(
                f"SELECT * FROM approval_requests WHERE {_TENANT} AND (%s::text IS NULL OR status = %s) ORDER BY created_at DESC LIMIT %s",
                (*_tenant_params(scope), status.value if status else None, status.value if status else None, limit),
            )
            return [ApprovalRequest(**r) for r in cur.fetchall()]

    def decide_approval(self, scope: Scope, session_id: UUID, request_id: str, *, status: ApprovalStatus,
                        decided_by: Optional[UUID]) -> Optional[ApprovalRequest]:
        with self._get_cursor() as cur:
            cur.execute(
                "UPDATE approval_requests SET status = %s, decided_by = %s, decided_at = NOW() "
                f"WHERE session_id = %s AND request_id = %s AND status = 'pending' AND {_TENANT} RETURNING *",
                (status.value, str(decided_by) if decided_by else None, str(session_id), request_id, *_tenant_params(scope)),
            )
            row = cur.fetchone()
            return ApprovalRequest(**row) if row else None

    def expire_pending_approvals(self, *, now: Optional[datetime] = None) -> list["ExpiredApproval"]:
        """Platform-wide sweep (no tenant): pending past TTL → expired (= denied, D9).
        Returns what it expired so the caller can emit ``agent.tool.expired`` for each."""
        with self._get_cursor() as cur:
            cur.execute(
                "UPDATE approval_requests a SET status = 'expired', decided_at = NOW() "
                "FROM agent_sessions s WHERE s.id = a.session_id AND a.status = 'pending' AND a.expires_at <= %s "
                "RETURNING a.session_id, a.request_id, a.tool, s.runtime_id",
                (now or datetime.now(timezone.utc),),
            )
            return [ExpiredApproval(session_id=row["session_id"], request_id=row["request_id"], tool=row["tool"],
                                    runtime_id=row["runtime_id"]) for row in (cur.fetchall() or [])]

    # ------------------------------------------------------------------ memory files
    def upsert_memory_file(self, scope: Scope, *, path: str, body_ref: str, size_bytes: Optional[int] = None,
                           updated_by: str = "user", expected_version: Optional[int] = None) -> MemoryFile:
        """Insert or bump. With ``expected_version`` the update only applies when the row is still at that
        version (0/None-for-new = must not exist yet); a mismatch raises VersionConflict (lost-update guard)."""
        uid, said = _principal_cols(scope)
        guard = "" if expected_version is None else " WHERE memory_files.version = %s"
        params: tuple = (scope.workspace_ref, uid, said, path, body_ref, size_bytes, updated_by)
        if expected_version is not None:
            params = (*params, expected_version)
        with self._get_cursor() as cur:
            cur.execute(
                "INSERT INTO memory_files (workspace_ref, user_id, service_account_id, path, body_ref, size_bytes, updated_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (workspace_ref, COALESCE(user_id, service_account_id), path) DO UPDATE SET "
                "body_ref = EXCLUDED.body_ref, size_bytes = EXCLUDED.size_bytes, updated_by = EXCLUDED.updated_by, "
                f"version = memory_files.version + 1{guard} RETURNING *",
                params,
            )
            row = cur.fetchone()
            if row is None:
                raise VersionConflict(f"memory file {path} changed since it was read (expected v{expected_version})")
            return MemoryFile(**row)

    def list_memory_files(self, scope: Scope) -> list[MemoryFile]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM memory_files WHERE {_TENANT} ORDER BY path", _tenant_params(scope))
            return [MemoryFile(**r) for r in cur.fetchall()]

    def get_memory_file(self, scope: Scope, path: str) -> Optional[MemoryFile]:
        with self._get_cursor() as cur:
            cur.execute(f"SELECT * FROM memory_files WHERE path = %s AND {_TENANT}", (path, *_tenant_params(scope)))
            row = cur.fetchone()
            return MemoryFile(**row) if row else None


def _settings_params(s: AgentSettings) -> tuple:
    return (
        str(s.default_agent_id) if s.default_agent_id else None,
        s.default_model,
        s.approval_mode.value if s.approval_mode else None,
        [str(x) for x in s.enabled_skills] if s.enabled_skills is not None else None,
        [str(x) for x in s.disabled_skills] if s.disabled_skills is not None else None,
        [str(x) for x in s.enabled_connections] if s.enabled_connections is not None else None,
        Json(s.ui_prefs) if s.ui_prefs is not None else None,
    )
