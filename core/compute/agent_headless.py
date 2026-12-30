"""Headless Agent Runtimes under the Workspace service account (spec fc2ee8af D12, ticket 8ab9f985).

Pure helpers shared by the compute route, the provisioner and the Reactions
dispatcher:

* naming — one shared headless pod per Workspace, addressed like any agent pod
  (:func:`core.compute.agent_pods.agent_pod_name`) with the service account as
  the principal tag, and the deterministic service-account name;
* lookup — the shared pod is owned by whichever user first created it (the
  ``compute_workspaces.owner_id`` FK needs a user), so it is found by name
  across owners, never by owner;
* policy — the tool rules the pod enforces, always unattended: nobody can
  answer an approval, so what is not allow-listed is denied;
* run status — a headless run that denied tool calls completes with a status
  that says so (``completed_denied``) instead of pretending nothing happened.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional
from uuid import UUID

from core.compute.agent_pods import agent_pod_name
from models.agents import RuleScope, ToolRule
from models.compute import WorkspaceStatus

APPROVAL_MODE = "auto"
SERVICE_ACCOUNT_PREFIX = "foundry-agent-"
PRINCIPAL_TAG_PREFIX = "sa:"
RUN_COMPLETED = "completed"
RUN_COMPLETED_DENIED = "completed_denied"  # ≤ 16 chars (agent_runs.status)
_SYSTEM_USER = UUID("00000000-0000-0000-0000-000000000000")  # super-admin listing sentinel (reconciler)
_WS_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


def service_account_name(workspace_ref: str) -> str:
    ws = (workspace_ref or "").strip().lower()
    if not _WS_RE.fullmatch(ws):
        raise ValueError(f"invalid workspace_ref {workspace_ref!r}")
    return f"{SERVICE_ACCOUNT_PREFIX}{ws}"[:100]


def principal_tag(service_account_name_: str) -> str:
    return f"{PRINCIPAL_TAG_PREFIX}{service_account_name_}"


def headless_pod_name(workspace_ref: str) -> str:
    return agent_pod_name(workspace_ref, principal_tag(service_account_name(workspace_ref)))


_HEADLESS_NAME_RE = re.compile(r"^agent--[a-z0-9._-]+--" + re.escape(PRINCIPAL_TAG_PREFIX.replace(":", "-") + SERVICE_ACCOUNT_PREFIX))


def is_headless_pod_name(name: Optional[str]) -> bool:
    """Whether a Runtime name is one the platform reserves for a Workspace's shared headless pod
    (the public create path refuses it)."""
    return bool(_HEADLESS_NAME_RE.match((name or "").strip().lower()))


def find_shared_agent_runtime(repo: Any, workspace_ref: str, service_account_id: UUID) -> Optional[Any]:
    """The Workspace's live headless pod, whoever owns the row — but only a row that compute itself
    bound to this Workspace AND its service account (a same-named row from the public API is a
    squatter and is ignored)."""
    name = headless_pod_name(workspace_ref)
    for ws in repo.list_workspaces_for_user(_SYSTEM_USER, is_super_admin=True, include_terminated=False):
        if getattr(ws, "name", None) != name:
            continue
        if getattr(ws, "workspace_ref", None) != workspace_ref:
            continue
        if getattr(ws, "headless_service_account_id", None) != service_account_id:
            continue
        if getattr(getattr(ws, "type", None), "value", getattr(ws, "type", None)) != "agent":
            continue
        if ws.status == WorkspaceStatus.TERMINATED:
            continue
        return ws
    return None


def build_policy(rules: Iterable[ToolRule], *, ttl_seconds: int) -> dict[str, Any]:
    """The policy document the pod's extension evaluates (D9 order: platform, Workspace, user)."""
    order = {RuleScope.PLATFORM: 0, RuleScope.WORKSPACE: 1, RuleScope.USER: 2}
    return {"v": 1, "mode": APPROVAL_MODE, "headless": True, "ask_floor": True, "ttl_ms": ttl_seconds * 1000,
            "rules": [{"scope": r.scope.value, "effect": r.effect.value, "tool_glob": r.tool_glob, "arg_pattern": r.arg_pattern}
                      for r in sorted(rules, key=lambda r: (order[r.scope], r.created_at))]}


def run_status(denials: Iterable[str]) -> str:
    return RUN_COMPLETED_DENIED if list(denials) else RUN_COMPLETED


def denial_summary(denials: Iterable[str]) -> Optional[str]:
    names = sorted({str(d) for d in denials if d})
    return f"denied (auto mode, not allow-listed): {', '.join(names)}" if names else None
