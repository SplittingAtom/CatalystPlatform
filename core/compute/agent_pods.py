"""One Agent Runtime pod per (principal, workspace) (spec fc2ee8af, D2).

The pod is addressed by a deterministic name so the invocation path can
find-or-create it without a registry: ``agent--<workspace>--<principal>--<h>``
where ``<h>`` is a short hash of the raw inputs, so slug-collapsing (``a.b``
vs ``a-b``) or truncation can never merge two different principals or
workspaces. Lookups are scoped to the owner (tenancy) and ignore terminated
rows. Concurrent creates are serialized by the partial unique index on
``(owner_id, name)`` for agent pods: the loser re-reads instead of duplicating.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from models.compute import WorkspaceStatus

logger = logging.getLogger(__name__)

AGENT_POD_PREFIX = "agent"
MAX_NAME_LEN = 200
HASH_LEN = 8
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _tag(value: str) -> str:
    tag = _SLUG_RE.sub("-", (value or "").strip().lower()).strip("-")
    if not tag:
        raise ValueError("agent pod name components must not be blank")
    return tag


def agent_pod_name(workspace_ref: str, principal_tag: str) -> str:
    """Deterministic, collision-free instance name for the (principal, workspace) pod."""
    ws, who = _tag(workspace_ref), _tag(principal_tag)
    raw = f"{workspace_ref.strip().lower()}\x00{principal_tag.strip().lower()}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:HASH_LEN]
    budget = MAX_NAME_LEN - len(AGENT_POD_PREFIX) - HASH_LEN - 6  # three "--"
    half = budget // 2
    ws_part = ws[:half]
    who_part = who[:budget - len(ws_part)]
    return f"{AGENT_POD_PREFIX}--{ws_part}--{who_part}--{digest}"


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


@dataclass(frozen=True)
class EnsureResult:
    runtime: Any
    created: bool


async def ensure_agent_runtime(
    repo: Any,
    owner_id: Any,
    workspace_ref: str,
    principal_tag: str,
    create: Callable[[str], Awaitable[Any]],
) -> EnsureResult:
    """Find-or-create the pod. ``create(name)`` provisions a new one; if it
    fails because a concurrent call won the race, the existing pod is returned."""
    existing = find_agent_runtime(repo, owner_id, workspace_ref, principal_tag)
    if existing is not None:
        return EnsureResult(runtime=existing, created=False)
    name = agent_pod_name(workspace_ref, principal_tag)
    try:
        created = await create(name)
    except Exception as e:
        raced = find_agent_runtime(repo, owner_id, workspace_ref, principal_tag)
        if raced is None:
            raise
        logger.info("agent pod %s created concurrently; returning existing (%s)", name, e)
        return EnsureResult(runtime=raced, created=False)
    return EnsureResult(runtime=created, created=True)
