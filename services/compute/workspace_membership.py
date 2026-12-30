"""Foundry Workspace membership — the one compute-side answer to "is this
caller in Workspace X?" (Forgejo org membership; owners included).

Shared by the headless agent route (``agent_headless``)
and the membership-enforced Foundry read routes (``foundry_read.py``), so the
rule cannot fork. Fail closed: any Forgejo error is "not a member". Super-admins
short-circuit before Forgejo is touched, so admin access survives an outage.
"""

from __future__ import annotations

import logging
import re
from types import SimpleNamespace
from typing import Any, Callable, Optional

from core.compute.config import get_compute_settings
from core.compute.forgejo_authz import ForgejoAuthz, forgejo_username_for, own_username

logger = logging.getLogger(__name__)

# A Foundry Workspace ref is a lower-cased Forgejo org login.
WORKSPACE_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")

# ``sk_live_`` service-account keys resolve to ``<name>@service-account.local``.
SERVICE_ACCOUNT_EMAIL_SUFFIX = "@service-account.local"

_forgejo: Optional[ForgejoAuthz] = None


def get_forgejo() -> ForgejoAuthz:
    """Process-wide admin-token Forgejo client (lazy)."""
    global _forgejo
    if _forgejo is None:
        s = get_compute_settings()
        _forgejo = ForgejoAuthz(s.forgejo_url, s.forgejo_admin_token,
                                admin_user=s.forgejo_admin_user,
                                admin_password=s.forgejo_admin_password)
    return _forgejo


def normalise_workspace_ref(raw: Optional[str]) -> Optional[str]:
    """Strip + lower-case ``raw``; ``None`` unless it is a valid Workspace ref."""
    ref = (raw or "").strip().lower()
    return ref if WORKSPACE_REF_RE.fullmatch(ref) else None


def is_service_account(user) -> bool:
    """Service-account keys have no Forgejo identity: their derived username
    could coincide with a human's shadow user, so they must never be mapped."""
    email = (getattr(user, "email", "") or "").lower()
    return bool(getattr(user, "is_service_account", False)) or email.endswith(
        SERVICE_ACCOUNT_EMAIL_SUFFIX)


async def is_workspace_member(workspace_ref: str, user,
                              forgejo_factory: Callable[[], ForgejoAuthz] = get_forgejo) -> bool:
    """Workspace member+ (Forgejo org membership; owners included). Super-admins always."""
    if getattr(user, "is_super_admin", False):
        return True
    forgejo = forgejo_factory()
    if not forgejo.enabled:
        return False
    username = await own_username(forgejo, getattr(user, "email", ""))
    if not username:
        return False
    try:
        if await forgejo.is_org_owner(workspace_ref, username):
            return True
        status, _ = await forgejo._get_json(f"/orgs/{workspace_ref}/members/{username}")
    except Exception as e:  # fail closed
        logger.warning("org membership check failed for %s/%s: %s", workspace_ref, username, e)
        return False
    return status == 204


async def is_workspace_admin(workspace_ref: str, user,
                             forgejo_factory: Callable[[], ForgejoAuthz] = get_forgejo) -> bool:
    """Workspace admin (an owner of the Forgejo organization). Super-admins always."""
    if getattr(user, "is_super_admin", False):
        return True
    if is_service_account(user):
        return False
    forgejo = forgejo_factory()
    if not forgejo.enabled:
        return False
    try:
        email = getattr(user, "email", "") or ""
        username = forgejo_username_for(email)
        # Two addresses can derive the same username; only the account's own counts.
        return bool(username and await forgejo.is_org_owner(workspace_ref, username)
                    and await forgejo.is_same_person(username, email))
    except Exception as e:  # fail closed
        logger.warning("workspace admin check failed for %s: %s", workspace_ref, e)
        return False


async def member_workspace_refs(user, forgejo_factory: Callable[[], ForgejoAuthz] = get_forgejo) -> frozenset[str]:
    """Normalised refs of every Workspace (Forgejo org) ``user`` belongs to, in
    ONE paginated Forgejo call. Fail closed: service accounts, a disabled
    Forgejo, no shadow identity, or any Forgejo error yield the empty set."""
    if is_service_account(user):
        return frozenset()
    username = ""
    try:
        forgejo = forgejo_factory()
        if not forgejo.enabled:
            return frozenset()
        username = await own_username(forgejo, getattr(user, "email", ""))
        if not username:
            return frozenset()
        orgs = await forgejo.list_user_orgs(username)
    except Exception as e:  # fail closed, never widen on error
        logger.warning("workspace membership lookup failed for %s: %s", username, e)
        return frozenset()
    refs = (normalise_workspace_ref(str(o.get("username") or o.get("name") or "")) for o in orgs)
    return frozenset(r for r in refs if r)


# One answer for an unknown, a deactivated and a non-member person: which of
# them it is would say who has an account here.
NOT_ELIGIBLE = "the new owner must be an active member of this Workspace"


async def eligible_owner(person: Optional[dict[str, Any]], workspace_ref: str,
                         forgejo: ForgejoAuthz) -> Optional[dict[str, Any]]:
    """``person`` when they are a member of the Workspace in their own right: a
    super-admin's pass does not count, and neither does another person's
    membership under the same derived Forgejo name. Fails closed."""
    if person is None or not workspace_ref:
        return None
    email = person["email"] or ""
    if not await forgejo.is_same_person(forgejo_username_for(email), email):
        return None
    if not await is_workspace_member(
            workspace_ref, SimpleNamespace(email=email), lambda: forgejo):
        return None
    return person
