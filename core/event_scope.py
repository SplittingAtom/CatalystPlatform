"""Workspace scoping for Event Hub reads (CAT-396).

Stream access in ``core.event_stream_access`` is per module: it answers "may
this person read ``events:serving`` at all". The Foundry streams carry events
of every Workspace, so a second rule decides each entry: it is delivered only
to a member of the Workspace it belongs to, and a private deployment's events
only to its owner. Super-admins see everything.

Three parts:

* **Stamp (publish side).** A publisher states the scope in the envelope
  metadata: ``workspace``, ``visibility`` ("workspace" or "private") and
  ``owner_id``. :func:`runtime_scope` and :func:`deployment_scope` build it.
* **Reader scope.** :func:`resolve_reader_scope` answers which Workspaces a
  person belongs to. The API holds no Forgejo credential, so it asks the
  compute service (``GET /foundry/workspaces``) with the caller's own
  credential. The answer is cached per person for
  :data:`SCOPE_CACHE_SECONDS`. A failed lookup is never an empty answer: it
  raises :class:`ScopeUnavailable`, and the caller delivers and consumes
  nothing.
* **Decision.** :func:`entry_visible` is the one rule every read path calls.
  It works on the raw stream fields, so an entry that does not parse is
  refused like one that has no scope.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from core.event_hub import FIREHOSE_STREAM

logger = logging.getLogger(__name__)

# Streams whose entries belong to one Foundry Workspace each.
WORKSPACE_SCOPED_STREAMS: frozenset[str] = frozenset({"events:serving", "events:compute"})

VISIBILITY_WORKSPACE = "workspace"
VISIBILITY_PRIVATE = "private"
_VISIBILITIES = frozenset({VISIBILITY_WORKSPACE, VISIBILITY_PRIVATE})

# Runtimes whose access tier says who may know about them. A model's container
# is not one: its tier is the column's default, and whether the deployment is
# shared is known to the serving service only.
_TIERED_RUNTIME_TYPES = frozenset({"application", "development", "agent"})
_SHARED_TIERS = frozenset({"workspace", "authenticated", "public"})

# How long one person's Workspace list is reused. This bounds how long someone
# removed from a Workspace keeps receiving its events.
SCOPE_CACHE_SECONDS = 30.0
_SCOPE_CACHE_MAX = 2048
_LOOKUP_TIMEOUT_SECONDS = 5.0

_WORKSPACE_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
_SERVICE_ACCOUNT_EMAIL_SUFFIX = "@service-account.local"
# services/compute/foundry_read.py::REASON_FEATURE_OFF. Compute answers this
# when it cannot evaluate membership at all, which is not "no Workspaces".
_REASON_FEATURE_OFF = "Workspaces feature is not enabled"


class ScopeUnavailable(Exception):
    """Workspace membership could not be established. Deliver nothing."""


@dataclass(frozen=True)
class ReaderScope:
    """What one person may see on the Workspace-scoped streams."""

    user_id: str
    workspaces: frozenset[str] = frozenset()
    all_workspaces: bool = False


def is_workspace_scoped(stream: str) -> bool:
    """Whether reading ``stream`` needs a :class:`ReaderScope`. The firehose
    mirrors the scoped streams, so it does too."""
    return stream in WORKSPACE_SCOPED_STREAMS or stream == FIREHOSE_STREAM


def any_workspace_scoped(streams: Any) -> bool:
    return any(is_workspace_scoped(s) for s in streams)


def _normalise_ref(raw: Any) -> str:
    ref = str(raw or "").strip().lower()
    return ref if _WORKSPACE_REF_RE.fullmatch(ref) else ""


# ---------------------------------------------------------------------------
# Publish side
# ---------------------------------------------------------------------------

def event_scope(workspace: Any, owner_id: Any, private: bool) -> dict[str, str]:
    """Envelope metadata fields for an event of ``workspace``.

    An event with no valid Workspace gets no scope at all, so it reaches
    super-admins only. A private event with no owner is private to nobody.
    """
    ref = _normalise_ref(workspace)
    if not ref:
        return {}
    return {
        "workspace": ref,
        "visibility": VISIBILITY_PRIVATE if private else VISIBILITY_WORKSPACE,
        "owner_id": str(owner_id or ""),
    }


def _text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def runtime_scope(runtime: Any) -> dict[str, str]:
    """Scope of a compute Runtime row (application, development, model, agent).

    The Workspace is the row's attribution (``workspace_ref``, else the org of
    ``project_ref``: the rule of ``services/compute/runtime_rows``).

    The events stay with the owner unless the row is known to be shared: a
    Runtime type whose access tier counts, with a tier that opens it. The
    container of a model deployment is therefore always private here. Members
    learn about a shared model from ``events:serving``, where the publisher
    knows the deployment's access.
    """
    if runtime is None:
        return {}
    ref = (getattr(runtime, "workspace_ref", None) or "").strip()
    if not ref:
        ref = (getattr(runtime, "project_ref", None) or "").split("/", 1)[0].strip()
    shared = (_text(getattr(runtime, "type", None)) in _TIERED_RUNTIME_TYPES
              and _text(getattr(runtime, "access_tier", None)) in _SHARED_TIERS)
    return event_scope(ref, getattr(runtime, "owner_id", None), private=not shared)


def deployment_scope(workspace: Any, deployment: Optional[Mapping[str, Any]]) -> dict[str, str]:
    """Scope of a model deployment row (``access`` and ``owner_id``).

    Anything but an explicit ``access == "workspace"`` is treated as private.
    """
    if deployment is None:
        return {}
    private = str(deployment.get("access") or "") != VISIBILITY_WORKSPACE
    owner = deployment.get("owner_id") or deployment.get("created_by")
    return event_scope(workspace, owner, private)


# ---------------------------------------------------------------------------
# The decision
# ---------------------------------------------------------------------------

def origin_stream(stream: str, fields: Mapping[str, Any]) -> str:
    """The stream an entry was published to. On the firehose that is the
    ``stream`` marker the mirror adds; "" when a firehose entry has none."""
    if stream == FIREHOSE_STREAM:
        return str(fields.get("stream") or "")
    return stream


def entry_visible(stream: str, fields: Mapping[str, Any], scope: Optional[ReaderScope]) -> bool:
    """May the holder of ``scope`` receive this entry of ``stream``?

    ``fields`` are the raw stream fields (or the pub/sub payload, which has
    the same keys). Entries of streams that are not Workspace-scoped are not
    this rule's business and pass. Everything undetermined is refused: no
    scope, a firehose entry of unknown origin, unreadable metadata, no
    Workspace, an unknown visibility, a private event without an owner.
    """
    origin = origin_stream(stream, fields)
    if origin and origin not in WORKSPACE_SCOPED_STREAMS:
        return True
    if scope is None:
        return False
    if scope.all_workspaces:
        return True
    if not origin:
        return False
    try:
        metadata = json.loads(fields.get("metadata") or "{}")
    except (TypeError, ValueError):
        return False
    if not isinstance(metadata, dict):
        return False
    workspace = _normalise_ref(metadata.get("workspace"))
    if not workspace or workspace not in scope.workspaces:
        return False
    visibility = metadata.get("visibility")
    if visibility == VISIBILITY_WORKSPACE:
        return True
    if visibility == VISIBILITY_PRIVATE:
        owner = str(metadata.get("owner_id") or "")
        return bool(owner) and owner == scope.user_id
    return False


# ---------------------------------------------------------------------------
# Reader scope
# ---------------------------------------------------------------------------

_cache: dict[str, tuple[float, ReaderScope]] = {}
_cache_lock = threading.Lock()


def reset_scope_cache() -> None:
    with _cache_lock:
        _cache.clear()


def credential_headers(request: Any) -> dict[str, str]:
    """The caller's own credential, as headers for the compute service.

    Same sources the auth middleware reads: ``Authorization``, ``X-API-Key``,
    the session cookie, and the ``token`` query parameter EventSource uses.
    """
    headers: dict[str, str] = {}
    authorization = request.headers.get("authorization")
    api_key = request.headers.get("x-api-key")
    if authorization:
        headers["Authorization"] = authorization
    if api_key:
        headers["X-API-Key"] = api_key
    if not headers:
        token = request.cookies.get("sb-access-token") or request.query_params.get("token")
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def _is_service_account(user: Any) -> bool:
    email = (getattr(user, "email", "") or "").lower()
    return bool(getattr(user, "is_service_account", False)) or email.endswith(
        _SERVICE_ACCOUNT_EMAIL_SUFFIX)


def _fetch_member_workspaces(headers: Mapping[str, str]) -> frozenset[str]:
    """Ask compute which Workspaces the bearer of ``headers`` belongs to.

    Raises :class:`ScopeUnavailable` unless compute gives a definite answer.
    """
    import httpx

    base = os.getenv("COMPUTE_SERVICE_URL", "http://compute:8000").rstrip("/")
    try:
        response = httpx.get(f"{base}/foundry/workspaces", headers=dict(headers),
                             timeout=_LOOKUP_TIMEOUT_SECONDS)
    except httpx.HTTPError as e:
        raise ScopeUnavailable(f"compute unreachable ({type(e).__name__})") from e
    if response.status_code != 200:
        raise ScopeUnavailable(f"compute answered HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as e:
        raise ScopeUnavailable("compute answered with a body that is not JSON") from e
    if not isinstance(body, dict) or not isinstance(body.get("workspaces"), list):
        raise ScopeUnavailable("compute answered with an unexpected body")
    if body.get("identity") == "none" and body.get("reason") == _REASON_FEATURE_OFF:
        raise ScopeUnavailable("compute cannot evaluate Workspace membership")
    refs = (_normalise_ref(w.get("ref")) for w in body["workspaces"] if isinstance(w, dict))
    return frozenset(r for r in refs if r)


def resolve_reader_scope(user: Any, headers: Optional[Mapping[str, str]]) -> ReaderScope:
    """The :class:`ReaderScope` of ``user``, who presented ``headers``.

    Super-admins see every Workspace. Service accounts and callers without a
    credential have no Workspace identity. For anybody else compute is asked,
    at most once per :data:`SCOPE_CACHE_SECONDS`; a failed lookup raises
    :class:`ScopeUnavailable` and is not cached.
    """
    user_id = str(getattr(user, "id", "") or "")
    if getattr(user, "is_super_admin", False):
        return ReaderScope(user_id=user_id, all_workspaces=True)
    if not user_id or _is_service_account(user) or not headers:
        return ReaderScope(user_id=user_id)

    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(user_id)
        if hit is not None and now - hit[0] < SCOPE_CACHE_SECONDS:
            return hit[1]

    scope = ReaderScope(user_id=user_id, workspaces=_fetch_member_workspaces(headers))
    with _cache_lock:
        if len(_cache) >= _SCOPE_CACHE_MAX:
            _cache.clear()
        _cache[user_id] = (now, scope)
    return scope
