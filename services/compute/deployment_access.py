"""Who may see and change an application (CAT-399, spec MGT-3).

THE authorization decision for a deployed Runtime: every route that reads or
changes one asks :func:`authorize`. "Deployed" means an application, or the
container behind a model deployment. Development and agent Runtimes keep the
rules they had.

==================  ==========================  =====================
Caller              shared application          private application
==================  ==========================  =====================
owner, super-admin  everything                  everything
Workspace admin     see, stop, roll back,       does not exist (404)
                    transfer, delete
Workspace member    see                         does not exist (404)
anyone else         does not exist (404)        does not exist (404)
==================  ==========================  =====================

*Shared* is an access tier of ``workspace``, ``authenticated`` or ``public``;
every other value counts as private. "See" is the application's record, health,
usage and deploys. Its logs, environment, files and terminal are not part of
it: they hold what the application did with its owner's data permissions. For
the same reason nobody but the owner starts it or deploys code to it.

The owner may in addition have given a group a reader, editor or admin grant
(``PUT /workspaces/{id}/access``). Those keep working on a shared application;
on a private one they give nothing.

A model's container is its owner's and super-admins' only. Whether a model
deployment is shared is the serving service's to know and decide
(``services/serving/deployment_access.py``), and it manages the container
itself.

Workspace roles come from the Forgejo organization and fail closed. Owners are
compared by Catalyst user id (``users.id``), never by the sign-in subject.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from fastapi import HTTPException

from core.compute.deployment_audit import audit_details
from core.compute.forgejo_authz import forgejo_username_for
from models.compute import WorkspaceAccessLevel
from services.compute.runtime_rows import attributed_ref, hidden_from_members
from services.compute.workspace_membership import (get_forgejo, is_service_account,
                                                   is_workspace_member)

logger = logging.getLogger(__name__)

DEPLOYED_TYPES = frozenset({"application", "model"})
NOT_FOUND = "runtime not found"
AUDIT_UNAVAILABLE = "the action could not be recorded in the audit log, so it was not done"


class Action(str, Enum):
    VIEW = "view"                # record, health, usage, deploys
    INSPECT = "inspect"          # logs, environment, files, open URL
    START = "start"
    STOP = "stop"
    ROLLBACK = "rollback"
    TRANSFER = "transfer"
    DELETE = "delete"
    DEPLOY = "deploy"
    CHANGE = "change"            # settings, upgrade, snapshots, commit
    SHARE = "access"             # access tier
    DESCRIBE = "describe"        # name, description, lock
    GRANTS = "grants"            # the group grants, reading them included


_READS = frozenset({Action.VIEW, Action.INSPECT})
# MGT-3, and nothing else: an admin does not deploy, start or share.
_ADMIN = frozenset({Action.VIEW, Action.STOP, Action.ROLLBACK, Action.TRANSFER, Action.DELETE})
_MEMBER = frozenset({Action.VIEW})
# What the owner's group grants already allowed before there were roles.
_GRANTS = {
    Action.VIEW: 1, Action.INSPECT: 1, Action.START: 2, Action.STOP: 2, Action.DELETE: 3,
    Action.DESCRIBE: 3, Action.GRANTS: 3,
}
_LEVELS = {WorkspaceAccessLevel.READER: 1, WorkspaceAccessLevel.EDITOR: 2,
           WorkspaceAccessLevel.ADMIN: 3}


@dataclass(frozen=True)
class Access:
    role: str            # owner | super_admin | grant | workspace_admin | member

    @property
    def full(self) -> bool:
        return self.role in ("owner", "super_admin")


def _text(v: Any) -> str:
    return str(getattr(v, "value", v) or "")


def is_deployed(ws: Any) -> bool:
    return _text(getattr(ws, "type", None)) in DEPLOYED_TYPES


async def workspace_role(ref: str, user: Any, cache: Optional[dict] = None) -> str:
    """``workspace_admin``, ``member`` or ``""``. Fails closed."""
    if not ref or is_service_account(user):
        return ""
    if cache is not None and ref in cache:
        return cache[ref]
    email = getattr(user, "email", "") or ""
    username = forgejo_username_for(email)
    role = ""
    try:
        forgejo = get_forgejo()
        if username and forgejo.enabled:
            if (await forgejo.is_org_owner(ref, username)
                    and await forgejo.is_same_person(username, email)):
                role = "workspace_admin"
            elif await is_workspace_member(ref, user, get_forgejo):
                role = "member"
    except Exception as e:  # fail closed
        logger.warning("workspace role lookup failed for %s: %s", ref, type(e).__name__)
    if cache is not None:
        cache[ref] = role
    return role


def _granted_by(grant: int, role: str, action: Action) -> str:
    """Which of the two gives ``action`` on a shared application: ``grant``,
    the Workspace ``role``, or ``""``. The table above, for everyone but the
    owner and super-admins."""
    if grant and grant >= _GRANTS.get(action, 99):
        return "grant"
    return role if action in {"workspace_admin": _ADMIN, "member": _MEMBER}.get(role, ()) else ""


def _open_to_others(ws: Any) -> bool:
    return not hidden_from_members(ws) and _text(getattr(ws, "status", None)) != "terminated"


async def permitted(ws: Any, user: Any, repo: Any, *,
                    cache: Optional[dict] = None) -> tuple[str, frozenset[Action]]:
    """The caller's role and every action :func:`authorize` would let them do;
    no ``VIEW`` in it means they may not know that ``ws`` exists. For lists,
    and for offering only what will not be refused. Audits nothing."""
    if getattr(user, "is_super_admin", False):
        return "super_admin", frozenset(Action)
    if str(ws.owner_id) == str(user.id):
        return "owner", frozenset(Action)
    if not _open_to_others(ws):
        return "", frozenset()
    grant = _LEVELS.get(repo.resolve_effective_access(ws.id, user.id), 0)
    role = await workspace_role(attributed_ref(ws), user, cache)
    return (role or ("grant" if grant else ""),
            frozenset(a for a in Action if _granted_by(grant, role, a)))


async def authorize(ws: Any, user: Any, action: Action, repo: Any, *,
                    cache: Optional[dict] = None) -> Access:
    """The caller's access to deployed Runtime ``ws``, or the refusal.

    404 when the caller may not know it exists, 403 when they may see it but
    not do this. A refused change is audited. ``cache`` keeps one request that
    checks many Runtimes from asking Forgejo about a Workspace twice."""
    if getattr(user, "is_super_admin", False):
        return Access("super_admin")
    if str(ws.owner_id) == str(user.id):
        return Access("owner")

    role = ""
    if _open_to_others(ws):
        grant = _LEVELS.get(repo.resolve_effective_access(ws.id, user.id), 0)
        if _granted_by(grant, "", action):
            return Access("grant")
        role = await workspace_role(attributed_ref(ws), user, cache)
        if _granted_by(0, role, action):
            return Access(role)
        role = role or ("grant" if grant else "")

    if action not in _READS:
        record(repo, ws, user, Access(role or "none"), action, "refused")
    if not role:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    raise HTTPException(
        status_code=403,
        detail=("only the owner of this application can do this" if role == "workspace_admin"
                else "you can see this application but not change it; ask its owner or an "
                     "admin of its Workspace"))


def member_view(ws: Any) -> Any:
    """The record without what a Workspace member has no use for: how the app is
    run and which credentials it holds."""
    return ws.model_copy(update={
        "effective_access": WorkspaceAccessLevel.READER, "namespace": "",
        "app_command": None, "ssh_nodeport": None, "lake_key_id": None,
        "model_key_id": None, "serving_token_id": None})


# ── Audit ──────────────────────────────────────────────────────────────────

def _write(repo: Any, ws: Any, user: Any, access: Access, action: Action, outcome: str,
           reason: str, extra: dict) -> None:
    repo.log_deployment_audit(
        action=action.value, actor_id=user.id, workspace_id=ws.id,
        details=audit_details(
            kind=_text(getattr(ws, "type", None)), name=getattr(ws, "name", "") or "",
            slug=getattr(ws, "slug", "") or "", workspace=attributed_ref(ws),
            project=getattr(ws, "project_ref", None) or "",
            # A model container's tier says nothing; serving records its access.
            access=("" if _text(getattr(ws, "type", None)) == "model"
                    else _text(getattr(ws, "access_tier", None)) or "private"),
            owner_id=ws.owner_id, user=user, role=access.role, outcome=outcome,
            reason=reason, extra=extra))


def record(repo: Any, ws: Any, user: Any, access: Access, action: Action, outcome: str,
           reason: str = "", **extra: Any) -> None:
    """Write a record of something already decided or done. A failure is logged:
    it cannot undo what happened."""
    try:
        _write(repo, ws, user, access, action, outcome, reason, extra)
    except Exception as e:
        logger.error("AUDIT LOST: deployment.%s %s of %s by %s: %s", action.value, outcome,
                     getattr(ws, "slug", ""), getattr(user, "id", ""), type(e).__name__)


@asynccontextmanager
async def audited(repo: Any, ws: Any, user: Any, access: Access, action: Action, **extra: Any):
    """Record that ``action`` starts, run the body, record how it ended.

    Not started when it cannot be recorded (503). The body may add to the
    yielded dict; those keys go in the closing record. ``outcome`` in it
    replaces ``succeeded``."""
    try:
        _write(repo, ws, user, access, action, "started", "", extra)
    except Exception as e:
        logger.error("audit unavailable, deployment.%s of %s not done: %s", action.value,
                     getattr(ws, "slug", ""), type(e).__name__)
        raise HTTPException(status_code=503, detail=AUDIT_UNAVAILABLE) from e
    found: dict[str, Any] = {}
    try:
        yield found
    except BaseException as e:
        reason = str(e.detail) if isinstance(e, HTTPException) else type(e).__name__
        record(repo, ws, user, access, action, "failed", reason, **{**extra, **found})
        raise
    outcome = found.pop("outcome", "succeeded")
    record(repo, ws, user, access, action, outcome, **{**extra, **found})
