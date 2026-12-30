"""Who may see and change a model deployment (CAT-399, spec MGT-3).

THE authorization decision for a model deployment: every route that reads or
changes one calls :func:`authorize`; a list or a record that merely mentions
one asks :func:`visible`. The same rule as for applications
(``services/compute/deployment_access.py``):

==================  =============================  ====================
Caller              shared (access ``workspace``)  private (all else)
==================  =============================  ====================
owner, super-admin  everything                     everything
Workspace admin     see, roll back, transfer,      no deployment (404)
                    delete
project reader      see                            no deployment (404)
anyone else         403 on the project, as for every model route
==================  =============================  ====================

Before this, write access to the project was enough to promote, roll back or
delete anybody's deployment, private ones included. Now write access is what
registering models and versions needs, and what the owner needs in addition to
being the owner.

A private deployment answers exactly what a model without one answers. The
model itself (its name and versions) belongs to the project and stays visible
to the project's readers.

``deployments.owner_id`` holds the Catalyst user id (``users.id``), as
``user.id`` does here; never compare it with a token's ``sub``.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from fastapi import HTTPException, Request

from core.compute.deployment_audit import audit_details
from core.compute.forgejo_authz import forgejo_username_for
from services.compute.workspace_membership import is_service_account
from services.serving.authz import check_project_access
from services.serving.repository import ACCESS_WORKSPACE

logger = logging.getLogger(__name__)

NO_DEPLOYMENT = "no deployment for this model"
AUDIT_UNAVAILABLE = "the action could not be recorded in the audit log, so it was not done"
# For a caller who would run into a deployment they may not know about. Says
# that the name cannot be used, not why.
NAME_NOT_AVAILABLE = ("this model cannot be deployed or deleted by you; "
                      "register yours under another name")


class Action(str, Enum):
    VIEW = "view"
    ROLLBACK = "rollback"
    TRANSFER = "transfer"
    DELETE = "delete"
    DEPLOY = "deploy"            # a first deploy or a promote
    CHANGE = "change"            # logging settings
    SHARE = "access"             # access and public mode
    KEYS = "keys"


# MGT-3, and nothing else. A model has no separate stop: deleting stops it.
_ADMIN = frozenset({Action.VIEW, Action.ROLLBACK, Action.TRANSFER, Action.DELETE})


@dataclass(frozen=True)
class Target:
    model: dict
    deployment: dict
    role: str                    # owner | super_admin | workspace_admin | member

    @property
    def full(self) -> bool:
        return self.role in ("owner", "super_admin")


def owner_of(deployment: dict) -> str:
    """Rows written before the owner column have only ``created_by``."""
    return str(deployment.get("owner_id") or deployment.get("created_by") or "")


def is_owner(deployment: dict, user: Any) -> bool:
    owner = owner_of(deployment)
    return bool(owner) and owner == str(user.id)


def manages_all(deployment: dict, user: Any) -> bool:
    return bool(getattr(user, "is_super_admin", False)) or is_owner(deployment, user)


def visible(deployment: Optional[dict], user: Any) -> bool:
    """May someone who can read the project know this deployment exists? Only
    the exact value ``workspace`` opens it, as in the router."""
    return deployment is not None and (
        deployment.get("access") == ACCESS_WORKSPACE or manages_all(deployment, user))


async def is_workspace_admin(authz, workspace: str, user: Any) -> bool:
    """The Forgejo organization's Owners. Fails closed; a service account's
    derived name could be somebody's, so it never is one."""
    if is_service_account(user):
        return False
    email = getattr(user, "email", "") or ""
    username = forgejo_username_for(email)
    try:
        return bool(username and await authz.is_org_owner(workspace, username)
                    and await authz.is_same_person(username, email))
    except Exception as e:
        logger.warning("workspace admin check failed for %s: %s", workspace, type(e).__name__)
        return False


async def permitted(authz, user: Any, workspace: str, project: str,
                    deployment: dict) -> tuple[str, frozenset[Action]]:
    """The caller's role and every action :func:`authorize` would let them do;
    no ``VIEW`` in it means they may not know the deployment exists. For lists,
    and for offering only what will not be refused. Audits nothing."""
    if not visible(deployment, user) or not await check_project_access(
            authz, user, workspace, project, write=False):
        return "", frozenset()
    if manages_all(deployment, user):
        role = "super_admin" if getattr(user, "is_super_admin", False) else "owner"
        write = await check_project_access(authz, user, workspace, project, write=True)
        return role, frozenset(Action) if write else frozenset({Action.VIEW})
    if await is_workspace_admin(authz, workspace, user):
        return "workspace_admin", _ADMIN
    return "member", frozenset({Action.VIEW})


async def authorize(request: Request, user: Any, workspace: str, project: str,
                    slug: str, action: Action) -> Target:
    """The model and its deployment, or the refusal: 403 without access to the
    project, 404 without a deployment the caller may know about, 403 when they
    may see it but not do this. A refused change is audited."""
    from services.serving.registry_api import _model_or_404, _require_access

    await _require_access(request, user, workspace, project, write=False)
    state = request.app.state
    model = _model_or_404(request, workspace, project, slug)
    deployment = state.deployments.get_by_model(str(model["id"]))
    if deployment is None:
        raise HTTPException(status_code=404, detail=NO_DEPLOYMENT)
    if manages_all(deployment, user):
        role = "super_admin" if getattr(user, "is_super_admin", False) else "owner"
        if action is not Action.VIEW:
            await _require_access(request, user, workspace, project, write=True)
        return Target(model, deployment, role)
    if not visible(deployment, user):
        _refused(state, Target(model, deployment, "none"), user, action)
        raise HTTPException(status_code=404, detail=NO_DEPLOYMENT)
    if action is Action.VIEW:
        return Target(model, deployment, "member")
    admin = await is_workspace_admin(state.authz, workspace, user)
    target = Target(model, deployment, "workspace_admin" if admin else "member")
    if admin and action in _ADMIN:
        return target
    _refused(state, target, user, action)
    raise HTTPException(
        status_code=403,
        detail=("only the owner of this deployment can do this" if admin
                else "you can see this deployment but not change it; ask its owner or "
                     "an admin of its Workspace"))


def require_may_deploy(state, model: dict, deployment: Optional[dict], user: Any) -> None:
    """For the routes that deploy by registering or creating: an existing
    deployment takes new versions from its owner only."""
    if deployment is None or manages_all(deployment, user):
        return
    seen = visible(deployment, user)
    _refused(state, Target(model, deployment, "member" if seen else "none"), user,
             Action.DEPLOY)
    if seen:
        raise HTTPException(
            status_code=403,
            detail="only the owner of this model's deployment can deploy to it")
    raise HTTPException(status_code=409, detail=NAME_NOT_AVAILABLE)


# ── Audit (compute's audit log; core/compute/deployment_audit.py) ──────────

def _write(state, target: Target, user: Any, action: Action, outcome: str,
           reason: str, extra: dict) -> None:
    model, deployment = target.model, target.deployment
    state.deployments.log_deployment_audit(
        action=action.value, actor_id=user.id, workspace_id=deployment.get("runtime_id"),
        details=audit_details(
            kind="model", name=model.get("name") or model["slug"], slug=model["slug"],
            workspace=model["workspace"], project=f"{model['workspace']}/{model['project']}",
            access=deployment.get("access") or "private", owner_id=owner_of(deployment),
            user=user, role=target.role, outcome=outcome, reason=reason,
            extra={"deployment_id": str(deployment["id"]), **extra}))


def record(state, target: Target, user: Any, action: Action, outcome: str,
           reason: str = "", **extra: Any) -> None:
    """Record something already decided or done; a failure is logged."""
    try:
        _write(state, target, user, action, outcome, reason, extra)
    except Exception as e:
        logger.error("AUDIT LOST: deployment.%s %s of %s by %s: %s", action.value, outcome,
                     target.deployment.get("id"), getattr(user, "id", ""), type(e).__name__)


def _refused(state, target: Target, user: Any, action: Action) -> None:
    if action is not Action.VIEW:
        record(state, target, user, action, "refused")


@asynccontextmanager
async def audited(state, target: Target, user: Any, action: Action, **extra: Any):
    """Record the start (503 and nothing done when that fails), run the body,
    record how it ended. The body may add keys to the yielded dict; ``outcome``
    replaces ``succeeded``."""
    try:
        _write(state, target, user, action, "started", "", extra)
    except Exception as e:
        logger.error("audit unavailable, deployment.%s of %s not done: %s", action.value,
                     target.deployment.get("id"), type(e).__name__)
        raise HTTPException(status_code=503, detail=AUDIT_UNAVAILABLE) from e
    found: dict[str, Any] = {}
    try:
        yield found
    except BaseException as e:
        reason = str(e.detail) if isinstance(e, HTTPException) else type(e).__name__
        record(state, target, user, action, "failed", reason, **{**extra, **found})
        raise
    outcome = found.pop("outcome", "succeeded")
    record(state, target, user, action, outcome, **{**extra, **found})
