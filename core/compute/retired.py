"""Containers retired from the Foundry catalog (CAT-403, CAT-388, decision D7).

Kaiju is the only place agents run, so Langflow, n8n, opencode and the
Claude Code workspace left the catalog on 2026-12-30: their images, seeds and
build scripts are gone. A database installed before that date may still hold
their ``compute_runtimes`` rows (the live one held ``n8n``), and Runtimes
created from them. Those rows are kept — ``compute_workspaces.runtime_id`` is
``ON DELETE RESTRICT``, and deleting a Runtime or its volume is the owner's
decision — but nothing may be started from them.

CAT-388 added ``foundry-agent``, the reference agent image that only the removed
conversational agents could use. ``catalyst-agent-pi`` is not here: headless
runs, which Reactions start, still boot it until CAT-401 removes both.

``docker/supabase/migrations/retire_agent_containers.sql`` and
``retire_foundry_agent_container.sql`` mark the rows ``disabled`` so the catalog
shows them as unavailable. The check here is the part that cannot be undone from
the admin console: creating or starting a Runtime on one of these slugs is
refused even if the row is set back to ``ready``. Stopping and deleting such a
Runtime still work.
"""

from __future__ import annotations

from typing import Optional

# slug -> display name used in the refusal.
RETIRED_CONTAINERS: dict[str, str] = {
    "langflow": "Langflow",
    "n8n": "n8n",
    "claude-code": "Claude Code",
    "opencode-tui": "opencode",
    "opencode-web": "opencode",
    "opencode-agent": "opencode",
    "foundry-agent": "Foundry agent",
}


def is_retired_container(slug: Optional[str]) -> bool:
    return (slug or "") in RETIRED_CONTAINERS


def retired_container_message(slug: str) -> str:
    name = RETIRED_CONTAINERS[slug]
    return (
        f"The {name} container ('{slug}') was removed from Foundry and can no "
        "longer be started. Agents now run in Kaiju; JupyterLab, code-server "
        "and Marimo remain available for development."
    )


def refuse_if_retired(slug: Optional[str]) -> None:
    """Raise ``ValueError`` (routes map it to a 400) for a retired Container."""
    if is_retired_container(slug):
        raise ValueError(retired_container_message(slug or ""))
