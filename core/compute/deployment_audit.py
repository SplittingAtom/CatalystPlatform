"""Audit records for what is done to a deployment (CAT-399).

One record shape for both kinds, an application (compute) and a model
deployment (serving), in the table compute already audits to:
``compute.compute_audit_log``. ``action`` is ``deployment.<verb>``, ``actor_id``
the person, ``created_at`` the time; ``details`` carries the rest, copied
rather than referenced, so a record still reads after the deployment or its
owner is gone.

``outcome`` is one of:

  * ``refused``: the caller was not allowed; nothing was done;
  * ``started``: allowed, written BEFORE anything is done. When it cannot be
    written the action does not run, so an unaudited action is impossible;
  * ``accepted``: a deploy, rollback or transfer was started and answers later;
  * ``succeeded`` / ``failed``: how it ended.
"""

from __future__ import annotations

import json
from typing import Any, Optional
from uuid import UUID

ACTION_PREFIX = "deployment."
OUTCOMES = frozenset({"refused", "started", "accepted", "succeeded", "failed"})
MAX_REASON_CHARS = 500


def audit_details(
    *, kind: str, name: str, slug: str, workspace: str, project: str,
    access: str, owner_id: Any, user: Any, role: str, outcome: str,
    reason: str = "", extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown audit outcome: {outcome}")
    return {
        "kind": kind, "name": name, "slug": slug, "workspace": workspace,
        "project": project, "access": access, "owner_id": str(owner_id or ""),
        "actor_id": str(getattr(user, "id", "") or ""),
        "actor_email": getattr(user, "email", "") or "", "actor_role": role,
        "outcome": outcome, "reason": (reason or "")[:MAX_REASON_CHARS],
        **(extra or {}),
    }


def insert_audit(cursor, *, action: str, actor_id: Optional[UUID],
                 details: dict[str, Any], workspace_id: Any = None) -> None:
    """Append one record. Schema-qualified: serving's connections do not have
    ``compute`` on their search path. An actor or Runtime with no row (a
    service account, a purged container) is recorded in ``details`` only."""
    cursor.execute(
        """INSERT INTO compute.compute_audit_log
               (workspace_id, action, actor_id, details)
           VALUES ((SELECT id FROM compute.compute_workspaces WHERE id::text = %s),
                   %s, (SELECT id FROM public.users WHERE id::text = %s), %s)""",
        (str(workspace_id or ""), ACTION_PREFIX + action, str(actor_id or ""),
         json.dumps(details, default=str)))


def find_active_person(cursor, *, user_id: Any = None,
                       email: Optional[str] = None) -> Optional[dict[str, Any]]:
    """The active Catalyst user with this id (``users.id``) or email, or None.
    A deactivated person, a service account and an unknown one all read the
    same."""
    if user_id is not None:
        where, value = "id::text = %s", str(user_id)
    elif email:
        where, value = "lower(email) = lower(%s)", email.strip()
    else:
        return None
    cursor.execute(
        f"""SELECT id, email, display_name FROM public.users
            WHERE {where} AND is_active IS TRUE""", (value,))
    row = cursor.fetchone()
    return dict(row) if row else None
