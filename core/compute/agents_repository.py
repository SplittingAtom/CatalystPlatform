"""Persistence for the headless agent path (spec fc2ee8af D12).

Published definitions, tool rules and the Workspace service accounts, read by
``services/compute/agent_headless.py``. The conversational agents and their
queries were removed by CAT-388; their tables are untouched until CAT-401
backs them up and drops them.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from core.base_repository import BaseRepository
from models.agents import AgentDefinition, AgentServiceAccount, Scope, ToolRule

# Appended to every tenant-scoped predicate: the Workspace and the acting principal.
_TENANT = "workspace_ref = %s AND COALESCE(user_id, service_account_id) = %s"


def _tenant_params(scope: Scope) -> tuple[str, str]:
    return scope.workspace_ref, str(scope.principal.id)


class AgentsRepository(BaseRepository):
    """DB layer of the headless path."""

    def get_published_definition(self, definition_id: UUID) -> Optional[AgentDefinition]:
        """A gallery or workspace-published definition by id (never personal): what a headless run or a
        Reaction may target without a human principal in scope."""
        with self._get_cursor() as cur:
            cur.execute("SELECT * FROM agent_definitions WHERE id = %s AND scope IN ('gallery', 'workspace') AND deprecated_at IS NULL",
                        (str(definition_id),))
            row = cur.fetchone()
            return AgentDefinition(**row) if row else None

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

    def list_rules(self, scope: Scope) -> list[ToolRule]:
        """Platform rules ∪ this Workspace's rules ∪ the principal's own rules (D9 order by scope)."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT * FROM tool_rules WHERE scope = 'platform' OR (scope = 'workspace' AND workspace_ref = %s) "
                f"OR (scope = 'user' AND {_TENANT}) ORDER BY CASE scope WHEN 'platform' THEN 0 WHEN 'workspace' THEN 1 ELSE 2 END, created_at",
                (scope.workspace_ref, *_tenant_params(scope)),
            )
            return [ToolRule(**r) for r in cur.fetchall()]

    def stored_default_model(self, user_id: UUID, workspace_ref: str) -> Optional[str]:
        """The model alias saved while agent settings existed, finest level first:
        user in this Workspace, user, Workspace. None when no level set one."""
        with self._get_cursor() as cur:
            cur.execute(
                "SELECT default_model FROM ("
                "SELECT CASE WHEN COALESCE(workspace_ref, '') = '' THEN 1 ELSE 0 END AS level, default_model "
                "FROM agent_user_settings WHERE user_id = %s AND COALESCE(workspace_ref, '') IN (%s, '') "
                "UNION ALL SELECT 2, default_model FROM agent_workspace_defaults WHERE workspace_ref = %s"
                ") s WHERE default_model IS NOT NULL ORDER BY level LIMIT 1",
                (str(user_id), workspace_ref, workspace_ref),
            )
            row = cur.fetchone()
            return row["default_model"] if row else None
