"""Deterministic names for agent pods (spec fc2ee8af, D2).

``agent--<workspace>--<principal>--<h>`` where ``<h>`` is a short hash of the
raw inputs, so slug-collapsing (``a.b`` vs ``a-b``) or truncation can never
merge two different principals or workspaces. The Workspace's shared headless
pod is addressed this way (:mod:`core.compute.agent_headless`).
"""

from __future__ import annotations

import hashlib
import re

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
