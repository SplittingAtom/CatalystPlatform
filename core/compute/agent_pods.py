"""One Agent Runtime pod per (principal, workspace) (spec fc2ee8af, D2).

The pod is addressed by a deterministic name so the invocation path can
find-or-create it without a registry: ``agent--<workspace>--<principal>``.
Lookups are scoped to the owner (tenancy) and ignore terminated rows.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from models.compute import WorkspaceStatus

AGENT_POD_PREFIX = "agent"
MAX_NAME_LEN = 200
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _tag(value: str) -> str:
    tag = _SLUG_RE.sub("-", (value or "").strip().lower()).strip("-")
    if not tag:
        raise ValueError("agent pod name components must not be blank")
    return tag


def agent_pod_name(workspace_ref: str, principal_tag: str) -> str:
    """Deterministic instance name for the (principal, workspace) pod."""
    ws, who = _tag(workspace_ref), _tag(principal_tag)
    budget = MAX_NAME_LEN - len(AGENT_POD_PREFIX) - 4
    half = budget // 2
    return f"{AGENT_POD_PREFIX}--{ws[:half]}--{who[:budget - min(len(ws), half)]}"


def find_agent_runtime(repo: Any, owner_id: Any, workspace_ref: str, principal_tag: str) -> Optional[Any]:
    """The owner's live (non-terminated) agent pod for ``workspace_ref``, or None."""
    name = agent_pod_name(workspace_ref, principal_tag)
    for ws in repo.list_workspaces_for_user(owner_id, include_terminated=False):
        if ws.owner_id != owner_id or getattr(ws, "name", None) != name:
            continue
        if getattr(getattr(ws, "type", None), "value", getattr(ws, "type", None)) != "agent":
            continue
        if ws.status == WorkspaceStatus.TERMINATED:
            continue
        return ws
    return None
