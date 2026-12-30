"""Canonical Foundry Runtime API surface — ``/runtimes``.

A provisioned compute instance is a **Foundry Runtime** (spec 1f94d8b3 D21).
This module is the single canonical surface the BFF + portal call for the
Runtime lifecycle and reads. It supersedes two legacy paths, both kept mounted
as deprecated aliases (emitting a ``Deprecation`` header) for one minor release:

  * ``/instances``  — the native read routes (list / metrics / commit / git),
    re-exposed here verbatim by the alias router below.
  * ``/workspaces`` — the lifecycle routes in ``api/routes/workspaces.py``;
    the canonical verbs here delegate to those same handler functions so there
    is exactly one implementation of create / start / stop / delete.

Nouns that are NOT the instance (Container definitions, Packages, Storage,
Capacity) stay in ``native.py`` unchanged.
"""

import asyncio
import json
import logging
import shlex
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import get_repository, require_workspaces_enabled
from core.compute.deploy_origin import origin_of
from models.auth import CurrentUser
from models.compute import WorkspaceAccessLevel, WorkspaceCreate, WorkspaceStatus
from services.compute import deployment_access as da
from services.compute.deployment_access import Action
from services.compute.runtime_rows import (refresh_transitional_rows, serialize_runtime_row,
                                            visible_to_member)
from services.compute.workspace_membership import get_forgejo, member_workspace_refs

logger = logging.getLogger(__name__)

# Canonical surface.
router = APIRouter(prefix="/runtimes", tags=["runtimes"])

# Pause ships behind this flag, default off, until validated against every
# catalog dev image (spec e9523fa8 D12).
PAUSE_FLAG = "workloads.pause_enabled"


def _deprecation(response: Response) -> None:
    """Stamp the one-release deprecation notice on legacy-alias responses."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</runtimes>; rel="successor-version"'


# Deprecated alias for the old native reads: identical bodies + Deprecation hdr.
alias_router = APIRouter(prefix="/instances", tags=["runtimes-deprecated"],
                         dependencies=[Depends(_deprecation)])


# ── Reads (canonical; also re-exposed on the /instances alias) ──────────────

async def _list_runtimes(all: bool, user: CurrentUser):
    """Runtimes visible to the caller.

    ``all=false``: the caller's own Runtimes plus whatever the repository
    already grants (group / explicit access); super-admins see every row.

    ``all=true`` exists so the portal BFF can show every member of a Project
    every Runtime in it, so it must work for ordinary members -- but it never
    widens beyond what the caller may see. A super-admin gets every row; anyone
    else gets only rows they own plus rows attributed to a Forgejo org they are
    a member of (``workspace_ref``, else the org of ``project_ref``,
    case-insensitive). Unattributed rows are owner-only, and so are private
    applications and the containers of model deployments (CAT-399). Service accounts have
    no Forgejo identity (own rows only); a Forgejo error fails closed to own
    rows. Lifecycle routes still enforce per-Runtime ownership.
    """
    is_admin = bool(getattr(user, "is_super_admin", False))
    # Offload the blocking psycopg query to the threadpool so it does not
    # serialize the single-worker asyncio event loop (Cycle 1 T1). The
    # repository borrows from a thread-safe ThreadedConnectionPool.
    workspaces = await run_in_threadpool(
        get_repository().list_workspaces_for_user,
        user.id,
        is_super_admin=all or is_admin,
        include_terminated=False,
    )
    if all and not is_admin:
        member_refs = await member_workspace_refs(user, get_forgejo)
        workspaces = visible_to_member(workspaces, user.id, member_refs)

    workspaces = await refresh_transitional_rows(workspaces, ws_routes.get_provisioner)
    return [serialize_runtime_row(w, user) for w in workspaces]


async def owned_runtime(runtime_id: UUID, user: CurrentUser, action: Action):
    """The Runtime, for a caller who may do ``action`` as its owner or a
    super-admin. A deployed one answers a stranger 404 and a Workspace member
    403 (``deployment_access.authorize``); any other keeps 403 for everyone."""
    repo = get_repository()
    ws = await run_in_threadpool(repo.get_workspace, runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    if da.is_deployed(ws):
        access = await da.authorize(ws, user, action, repo)
        if access.full:
            return ws
        # A group grant reads logs and files through the /workspaces rules; it
        # never covered the routes that ask for the owner.
        raise HTTPException(status_code=403, detail="not your runtime")
    if not _owns_or_super(user, ws):
        raise HTTPException(status_code=403, detail="not your runtime")
    return ws


async def _runtime_metrics(runtime_id: str, user: CurrentUser):
    """Instantaneous CPU (millicores) + memory (MiB) for one Runtime, from
    metrics-server. The portal accumulates a rolling sparkline client-side.

    A deployment the caller may not see reads exactly like one that does not
    exist."""
    from core.compute.k8s_client import get_k8s_client

    ws = await run_in_threadpool(get_repository().get_workspace, UUID(runtime_id))
    if ws is not None and da.is_deployed(ws):
        try:
            await da.authorize(ws, user, Action.VIEW, get_repository())
        except HTTPException:
            ws = None
    if ws is None:
        return {"cpu_millicores": 0.0, "memory_mib": 0.0}
    metrics = await get_k8s_client().workspace_pod_metrics(ws.namespace)
    usage = metrics.get(ws.slug) or {}
    return {
        "cpu_millicores": usage.get("cpu_millicores", 0.0),
        "memory_mib": usage.get("memory_mib", 0.0),
        "cpus": float(ws.cpus),
        "memory_mb": int(ws.memory_mb),
    }


# Runtime artifacts that must never ride along in a portal Commit: the
# python-app venv and package target, the node cache, and the pod's gitconfig.
# Written to .git/info/exclude (local, affects untracked files only).
COMMIT_EXCLUDES = (".foundry-venv/", ".packages/", ".gitconfig", "node_modules/", ".npm/")


def _commit_script(email: str, message: str, token: "str | None") -> str:
    """The in-pod shell for Commit: exclude artifacts, stage, commit, push.
    With ``token`` the push goes to the origin URL stripped of its stored
    credential and re-keyed with ``oauth2:<token>@`` on the command line only
    (.git/config is never touched); without it, to ``origin`` as before. Markers:
    NOGIT, DETACHED, NOTHING_TO_COMMIT, COMMIT_FAIL, LOCAL:<sha>, PUSH_FAIL:<msg>,
    COMMITTED:<sha>."""
    excludes = " ".join(shlex.quote(e) for e in COMMIT_EXCLUDES)
    if token:
        push_target = (
            'PUSH_URL=$(git remote get-url origin 2>/dev/null | sed -E "s#^(https?://)([^/@]*@)?#\\1#"); '
            'case "$PUSH_URL" in '
            'https://*) PUSH_URL="https://oauth2:$PUSH_TOKEN@${PUSH_URL#https://}";; '
            'http://*) PUSH_URL="http://oauth2:$PUSH_TOKEN@${PUSH_URL#http://}";; '
            '*) echo "PUSH_FAIL:origin is not an http(s) remote"; exit 8;; esac; '
            'PUSH_OUT=$(git push -q "$PUSH_URL" "HEAD:refs/heads/$BRANCH" 2>&1)'
        )
        prefix = "PUSH_TOKEN=" + shlex.quote(token) + "; "
    else:
        push_target = 'PUSH_OUT=$(git push -q origin "HEAD:refs/heads/$BRANCH" 2>&1)'
        prefix = ""
    return (
        prefix +
        "cd /home/workspace 2>/dev/null || exit 3; "
        "git config --global --add safe.directory /home/workspace >/dev/null 2>&1; "
        "if [ ! -d .git ]; then echo NOGIT; exit 4; fi; "
        "BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null); "
        'if [ -z "$BRANCH" ] || [ "$BRANCH" = HEAD ]; then echo DETACHED; exit 6; fi; '
        "mkdir -p .git/info; touch .git/info/exclude; "
        f"for e in {excludes}; do "
        'grep -qxF -- "$e" .git/info/exclude || echo "$e" >> .git/info/exclude; done; '
        "git config user.email " + shlex.quote(email) + " && "
        "git config user.name " + shlex.quote(email.split("@")[0]) + " && "
        "git add -A && "
        "if git diff --cached --quiet; then echo NOTHING_TO_COMMIT; exit 0; fi; "
        "git commit -q -m " + shlex.quote(message) + " || { echo COMMIT_FAIL; exit 7; }; "
        'echo "LOCAL:$(git rev-parse --short HEAD)"; '
        + push_target +
        ' || { echo "PUSH_FAIL:$(printf %s "$PUSH_OUT" | sed -E "s#//[^/@]*@#//***@#g" | tail -c 300)"; exit 8; }; '
        # A push by URL does not move the remote-tracking ref; set it so the
        # portal's ahead/behind badge does not report the commit as unpushed.
        'git update-ref "refs/remotes/origin/$BRANCH" HEAD; '
        'echo "COMMITTED:$(git rev-parse --short HEAD)"'
    )


def _commit_outcome(out: str) -> dict:
    """Translate the commit script's markers into the route's answer or error."""
    out = (out or "").strip()
    if "NOGIT" in out:
        raise HTTPException(status_code=409, detail="no git repo in this Runtime")
    if "DETACHED" in out:
        raise HTTPException(status_code=409, detail=(
            "the working copy is at a pinned commit (deployed by sha), not on a branch; "
            "deploy a branch such as main before committing"))
    if "NOTHING_TO_COMMIT" in out:
        return {"committed": False, "detail": "nothing to commit"}
    if "COMMITTED:" in out:
        return {"committed": True, "commit_sha": _marker(out, "COMMITTED")}
    local = _marker(out, "LOCAL")
    if "PUSH_FAIL:" in out:
        reason = out.rsplit("PUSH_FAIL:", 1)[1].strip()
        if "403" in reason or "Forbidden" in reason:
            raise HTTPException(status_code=403, detail=(
                f"commit {local} is saved in the Runtime but the Git host refused the push (403): "
                "your account cannot write to this Project"))
        raise HTTPException(status_code=502, detail=f"commit {local} is saved in the Runtime but the push failed: {reason[-300:]}")
    raise HTTPException(status_code=502, detail=f"git failed: {_without_markers(out)[-300:]}")


async def _commit_runtime(runtime_id: str, body: dict, user: CurrentUser):
    """Commit & push the project files inside a RUNNING Runtime back to its
    repo (rescues uncommitted work). Owner only. Pushes with a per-commit
    write token for the caller's shadow user (see services/compute/push_token)."""
    from core.compute.k8s_client import get_k8s_client
    from services.compute import push_token

    ws = await owned_runtime(UUID(runtime_id), user, Action.CHANGE)
    message = str(body.get("message") or "checkpoint from Catalyst Foundry")[:200]
    email = getattr(user, "email", "") or "workspaces@catalyst.local"
    cred = await push_token.mint_push_token(user)
    try:
        try:
            out = await get_k8s_client().exec_in_workspace(
                ws.namespace, ws.slug, ["sh", "-c", _commit_script(email, message, cred.token if cred else None)])
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))
        return _commit_outcome(out)
    finally:
        if cred:
            await push_token.revoke_push_token(cred)


async def _runtime_git_status(runtime_id: str, files: bool, user: CurrentUser):
    """Git status of the Runtime working tree (branch, dirty count, ahead,
    last commit) — plus the changed-file list when ``files=true``."""
    from core.compute.k8s_client import get_k8s_client

    ws = await owned_runtime(UUID(runtime_id), user, Action.INSPECT)
    script = (
        "cd /home/workspace 2>/dev/null && "
        "git config --global --add safe.directory /home/workspace >/dev/null 2>&1; "
        "if [ ! -d .git ]; then echo NOGIT; exit 0; fi; "
        "echo BRANCH:$(git rev-parse --abbrev-ref HEAD 2>/dev/null); "
        "echo DIRTY:$(git status --porcelain 2>/dev/null | wc -l); "
        "echo AHEAD:$(git rev-list --count @{u}..HEAD 2>/dev/null || echo 0); "
        "echo LAST:$(git log -1 --format='%h|%s|%cr' 2>/dev/null)"
    )
    if files:
        script += "; echo FILES; git status --porcelain 2>/dev/null | head -200"
    try:
        out = await get_k8s_client().exec_in_workspace(
            ws.namespace, ws.slug, ["sh", "-c", script])
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    result: dict = {"branch": "", "dirty": 0, "ahead": 0,
                    "last_sha": "", "last_message": "", "last_when": "",
                    "repo": ws.name}
    if "NOGIT" in (out or ""):
        raise HTTPException(status_code=404, detail="no git repo in this runtime")
    lines = (out or "").splitlines()
    in_files = False
    file_rows: list[dict] = []
    for line in lines:
        if line.strip() == "FILES":
            in_files = True
            continue
        if in_files:
            if len(line) > 3:
                file_rows.append({"status": line[:2].strip() or "??",
                                  "path": line[3:].strip()})
            continue
        line = line.strip()
        if line.startswith("BRANCH:"):
            result["branch"] = line[7:].strip()
        elif line.startswith("DIRTY:"):
            result["dirty"] = int(line[6:].strip() or 0)
        elif line.startswith("AHEAD:"):
            result["ahead"] = int(line[6:].strip() or 0)
        elif line.startswith("LAST:"):
            parts = line[5:].split("|", 2)
            if len(parts) == 3:
                result["last_sha"], result["last_message"], result["last_when"] = parts
    if files:
        result["files"] = file_rows
    return result


# ── Canonical route table ───────────────────────────────────────────────────

@router.get("")
async def list_runtimes(all: bool = False,
                        user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    return await _list_runtimes(all, user)


@router.post("", status_code=201)
async def create_runtime(payload: WorkspaceCreate, request: Request = None,
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Provision a new Runtime. ``type`` is REQUIRED on the canonical route
    (the legacy /workspaces path defaults it to development)."""
    if payload.type is None:
        raise HTTPException(
            status_code=422,
            detail="'type' is required (development in v1; application/agent reserved).",
        )
    created = await ws_routes.create_workspace(payload, user, None)
    if str(getattr(created.type, "value", created.type)) == "application":
        # Creating an application is its first deploy (CAT-400).
        try:
            await run_in_threadpool(get_repository().note_creation, created.id, user.id,
                                    origin_of(request))
        except Exception as e:  # the application exists; only the note is lost
            logger.warning("origin of %s not recorded: %s", created.slug, type(e).__name__)
    return created


@router.get("/quota")
async def runtime_quota(user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    """Per-type running caps + the caller's current usage.

    Feeds the New Workload dialog's preflight (spec e9523fa8 D5): the Create
    button is disabled with an explicit reason when a limit is already hit, so
    a 429 from POST /runtimes is never the error channel. ``limit = 0`` means
    unlimited; super-admins are uncapped.

    NOTE: declared before ``/{runtime_id}`` — a single-segment literal route
    must win over the UUID path parameter.
    """
    from core.compute.config import get_compute_settings

    settings = get_compute_settings()
    repo = get_repository()
    unlimited = bool(getattr(user, "is_super_admin", False))
    limits = {
        "development": settings.max_running_per_user,
        "application": settings.max_application_runtimes,
        "agent": settings.max_agent_runtimes,
        "model": settings.max_model_runtimes,
    }
    running = {
        rtype: await run_in_threadpool(
            repo.count_running_workspaces_for_owner, user.id, rtype)
        for rtype in limits
    }
    from config.settings import is_feature_enabled

    return {
        "unlimited": unlimited,
        "limits": {k: (0 if unlimited else v) for k, v in limits.items()},
        "running": running,
        # Pause policy travels with the quota because it is the same question:
        # what may this caller do, and what does it cost (spec e9523fa8 D12).
        "pause": {
            "enabled": is_feature_enabled(PAUSE_FLAG),
            "max_minutes": settings.pause_max_minutes,
        },
    }


@router.get("/{runtime_id}")
async def get_runtime(runtime_id: UUID,
                      user: CurrentUser = Depends(get_current_user),
                      _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.get_workspace(runtime_id, user, None)


@router.post("/{runtime_id}/start")
async def start_runtime(runtime_id: UUID,
                        user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.start_workspace(runtime_id, user, None)


@router.post("/{runtime_id}/stop")
async def stop_runtime(runtime_id: UUID,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.stop_workspace(runtime_id, user, None)


@router.post("/{runtime_id}/hibernate")
async def hibernate_runtime(runtime_id: UUID,
                            user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    """Hibernate (= stop, PV retained) a Runtime. Valid for development and
    (future) agent Runtimes; Applications cannot hibernate → 409 (D21)."""
    ws = get_repository().get_workspace(runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    if getattr(ws.type, "value", ws.type) == "application":
        await da.authorize(ws, user, Action.VIEW, get_repository())
        raise HTTPException(
            status_code=409,
            detail="Application Runtimes cannot be hibernated.",
        )
    return await ws_routes.stop_workspace(runtime_id, user, None)


# ── Pause / unpause (spec e9523fa8 D12) ─────────────────────────────────────


# Freeze every process in the container EXCEPT pid 1, this shell, and this
# shell's ancestors — stopping our own exec session would strand the request.
#
# Kubernetes has no pod-freeze primitive, so this rides the exec path that
# already exists; no privileged DaemonSet, no new infrastructure. The
# documented fallback if SIGSTOP loses the process-spawn race is cgroup v2
# `cgroup.freeze` via a node agent. CRIU is rejected for this phase: restore
# into a new pod is not supported in-tree, and notebook kernels holding open
# sockets are exactly the fragile case.
_SIGNAL_TREE = r"""
self=$$
skip=" 1 "
p=$self
while [ -n "$p" ] && [ "$p" != "0" ] && [ "$p" != "1" ]; do
  skip="$skip $p "
  p=$(sed -e 's/^.*) //' /proc/$p/stat 2>/dev/null | cut -d' ' -f2)
done
n=0
for d in /proc/[0-9]*; do
  pid=${d#/proc/}
  case "$skip" in *" $pid "*) continue;; esac
  kill -%(sig)s "$pid" 2>/dev/null && n=$((n+1))
done
echo SIGNALLED:$n
echo PID1:$(sed -e 's/^.*) //' /proc/1/stat 2>/dev/null | cut -d' ' -f1)
"""


def _signalled(out: str) -> int:
    for line in (out or "").splitlines():
        if line.startswith("SIGNALLED:"):
            try:
                return int(line.split(":", 1)[1].strip())
            except ValueError:
                return 0
    return 0


def _pid1_frozen(out: str) -> bool:
    """Whether pid 1 ended up stopped ('T').

    A PID namespace's init ignores SIGSTOP sent from inside the namespace, so
    an image whose server IS pid 1 keeps serving through a pause. That is a
    PARTIAL pause and the product must say so rather than imply a full freeze.
    """
    for line in (out or "").splitlines():
        if line.startswith("PID1:"):
            return line.split(":", 1)[1].strip() == "T"
    return False


async def _pause_guard(runtime_id: UUID, user: CurrentUser):
    """Shared preconditions for /pause and /unpause."""
    from config.settings import is_feature_enabled

    if not is_feature_enabled(PAUSE_FLAG):
        raise HTTPException(
            status_code=409,
            detail="Pause is not enabled on this platform (workloads.pause_enabled).")
    ws = await owned_runtime(runtime_id, user, Action.CHANGE)
    rtype = getattr(ws.type, "value", ws.type)
    if rtype != "development":
        # Application: a liveness probe against a frozen process fails and the
        # kubelet restarts the pod, defeating the pause. Agent: hibernate with
        # wake already covers it.
        raise HTTPException(
            status_code=409,
            detail=f"Pause applies to Development Workloads only ({rtype} given).")
    return ws


@router.post("/{runtime_id}/pause")
async def pause_runtime(runtime_id: UUID,
                        user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    """Freeze a Development Workload's process tree.

    Pause holds the pod's MEMORY — it trades RAM for an instant resume, and
    counts against the running cap and the namespace ResourceQuota exactly as
    a running Workload does. ``/resume`` is already un-hibernate, which is why
    this pair exists rather than an overload.
    """
    from core.compute.k8s_client import get_k8s_client

    ws = await _pause_guard(runtime_id, user)
    if ws.status != "ready":
        raise HTTPException(
            status_code=409, detail=f"Only a running Workload can be paused (status: {ws.status}).")

    repo = get_repository()
    container = repo.get_runtime(ws.runtime_id)
    if container is not None and not getattr(container, "supports_pause", True):
        raise HTTPException(
            status_code=409,
            detail=f"The {container.name} Container does not support pause.")

    try:
        out = await get_k8s_client().exec_in_workspace(
            ws.namespace, ws.slug, ["sh", "-c", _SIGNAL_TREE % {"sig": "STOP"}])
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))

    frozen = _signalled(out)
    if frozen == 0:
        # Nothing outside pid 1 to stop. A namespace's init ignores SIGSTOP
        # sent from inside the namespace, so an image that runs its server
        # directly as pid 1 cannot be paused this way — that is what the
        # cgroup-freeze fallback is for.
        raise HTTPException(
            status_code=409,
            detail="This Container runs its server as PID 1, which cannot be "
                   "frozen from inside the container. Hibernate it instead.")

    full = _pid1_frozen(out)
    note = (f"Paused by user ({frozen} processes frozen); memory held"
            if full else
            f"Partially paused ({frozen} processes frozen); this Container's "
            "server runs as PID 1 and keeps running")
    repo.update_workspace_status(runtime_id, WorkspaceStatus.PAUSED, status_message=note)
    repo.mark_workspace_paused(runtime_id)
    _publish_pause_event("paused", ws, user, {"processes": frozen, "full": full})
    logger.info("paused runtime %s (%d processes, pid1_frozen=%s)", ws.slug, frozen, full)
    return {
        "paused": True, "processes": frozen, "memory_held_mb": int(ws.memory_mb),
        # False = the server itself is still running; only its children froze.
        "full": full,
    }


@router.post("/{runtime_id}/unpause")
async def unpause_runtime(runtime_id: UUID,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Thaw a paused Workload. The process tree resumes with its kernel state
    intact — open files, sockets and notebook kernels survive, because nothing
    was ever killed."""
    from core.compute.k8s_client import get_k8s_client

    ws = await _pause_guard(runtime_id, user)
    if ws.status != "paused":
        raise HTTPException(
            status_code=409, detail=f"Workload is not paused (status: {ws.status}).")

    try:
        out = await get_k8s_client().exec_in_workspace(
            ws.namespace, ws.slug, ["sh", "-c", _SIGNAL_TREE % {"sig": "CONT"}])
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))

    repo = get_repository()
    repo.update_workspace_status(
        runtime_id, WorkspaceStatus.READY, status_message="Resumed from pause")
    repo.mark_workspace_paused(runtime_id, paused=False)
    _publish_pause_event("unpaused", ws, user, {"processes": _signalled(out)})
    logger.info("unpaused runtime %s", ws.slug)
    # The readiness probe needs a cycle (~5s) to re-add the pod to its Service,
    # so Connect can 503 briefly even though the process is already running.
    return {"paused": False, "processes": _signalled(out)}


def _publish_pause_event(verb: str, ws, user: CurrentUser, data: dict) -> None:
    """Emit ``compute.runtime.paused|unpaused``. Fail-safe."""
    try:
        from core.event_publishers import publish_runtime_event
        publish_runtime_event(
            verb, ws.slug, str(ws.id), runtime=ws,
            runtime_type=getattr(ws.type, "value", ws.type) or "development",
            user_id=str(user.id), user_email=getattr(user, "email", "") or "",
            data=data,
        )
    except Exception as e:
        logger.warning("publish compute.runtime.%s failed: %s", verb, e)


@router.delete("/{runtime_id}", status_code=204)
async def delete_runtime(runtime_id: UUID,
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.delete_workspace(runtime_id, user, None)


@router.get("/{runtime_id}/logs")
async def runtime_logs(runtime_id: UUID, tail: int = 200,
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.get_workspace_logs(runtime_id, tail, user, None)


# ── Live log streaming (spec 18a40ef3) ───────────────────────────────────────

LOG_STREAM_KEEPALIVE_SECONDS = 15.0
# Bounded so a slow browser applies backpressure to the k8s follow instead of
# buffering unboundedly in the pod.
LOG_STREAM_QUEUE_MAX = 1000
LOG_STREAM_BATCH_MAX = 50


@router.get("/{runtime_id}/logs/stream")
async def runtime_logs_stream(runtime_id: UUID, request: Request,
                              tail: int = 200, timestamps: bool = False,
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    """Follow the workspace container's stdout/stderr as SSE.

    ``data:`` events carry ``{"lines": [...]}`` batches; ``: keepalive``
    comments flow through silent periods; a terminal ``event: end`` with a
    reason (``stream_closed`` / ``no_pod`` / ``error``) fires when the k8s
    follow closes — e.g. on container restart — so the client can reconnect
    and render a boundary. Same read-level authorization as GET /logs.
    """
    from core.compute.k8s_client import get_k8s_client

    ws_routes._require_module_read(user)
    ws = await run_in_threadpool(get_repository().get_workspace, runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    await ws_routes._require_action(
        user, ws, WorkspaceAccessLevel.READER, "inspect", get_repository())
    tail = max(0, min(tail, 5000))

    queue: asyncio.Queue = asyncio.Queue(maxsize=LOG_STREAM_QUEUE_MAX)

    async def pump():
        try:
            async for line in get_k8s_client().stream_workspace_logs(
                    ws.namespace, ws.slug, tail_lines=tail,
                    timestamps=timestamps):
                await queue.put(("line", line))
            await queue.put(("end", "stream_closed"))
        except asyncio.CancelledError:
            raise
        except LookupError:
            await queue.put(("end", "no_pod"))
        except Exception as e:
            logger.warning("log stream for %s failed: %s", runtime_id, e)
            await queue.put(("end", "error"))

    def _sse_data(lines: list[str]) -> str:
        return f"data: {json.dumps({'lines': lines})}\n\n"

    def _sse_end(reason: str) -> str:
        return f"event: end\ndata: {json.dumps({'reason': reason})}\n\n"

    async def gen():
        pump_task = asyncio.create_task(pump())
        # The pending queue.get is kept across keepalive timeouts instead of
        # being cancelled (asyncio.wait, not wait_for) — cancelling a get
        # that just won the race would drop a log line.
        get_task: asyncio.Task | None = None
        try:
            while True:
                if get_task is None:
                    get_task = asyncio.create_task(queue.get())
                done, _pending = await asyncio.wait(
                    {get_task}, timeout=LOG_STREAM_KEEPALIVE_SECONDS)
                if not done:
                    if await request.is_disconnected():
                        break
                    yield ": keepalive\n\n"
                    continue
                kind, payload = get_task.result()
                get_task = None
                if kind == "end":
                    yield _sse_end(payload)
                    break
                lines = [payload]
                end_reason = None
                while len(lines) < LOG_STREAM_BATCH_MAX:
                    try:
                        kind, payload = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    if kind == "end":
                        end_reason = payload
                        break
                    lines.append(payload)
                yield _sse_data(lines)
                if end_reason is not None:
                    yield _sse_end(end_reason)
                    break
        finally:
            pump_task.cancel()
            if get_task is not None:
                get_task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


@router.get("/{runtime_id}/open-url")
async def runtime_open_url(runtime_id: UUID,
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.workspace_open_url(runtime_id, user, None)


@router.get("/{runtime_id}/injected-env")
async def runtime_injected_env(runtime_id: UUID,
                               user: CurrentUser = Depends(get_current_user),
                               _: None = Depends(require_workspaces_enabled)):
    return await ws_routes.get_workspace_injected_env(runtime_id, user, None)


@router.get("/{runtime_id}/ssh")
async def runtime_ssh_info(runtime_id: UUID,
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """SSH connection details for a running development Runtime.

    Same EDITOR gate as the in-browser terminal. Only the owner's registered
    keys are authorized on the pod in v1 — ``keys_injected_for_owner`` lets
    the portal explain that to a shared editor.
    """
    from core.compute.config import get_compute_settings

    ws = await run_in_threadpool(get_repository().get_workspace, runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    await ws_routes._require_action(
        user, ws, WorkspaceAccessLevel.EDITOR, "start", get_repository())
    if str(getattr(ws.type, "value", ws.type)) != "development":
        raise HTTPException(
            status_code=409,
            detail="SSH is available for development Runtimes only")
    if ws.status != WorkspaceStatus.READY or not ws.ssh_nodeport:
        raise HTTPException(
            status_code=409,
            detail="Runtime is not running (SSH requires a ready Runtime)")

    settings = get_compute_settings()
    # Every catalog image that runs as a development Runtime creates its
    # login user as ``workspace`` at uid 1000.
    ssh_user = "workspace"
    host, port = settings.ssh_host, ws.ssh_nodeport
    has_keys = bool(await run_in_threadpool(
        get_repository().list_ssh_keys, user.id))
    return {
        "host": host,
        "port": port,
        "user": ssh_user,
        "ssh_command": f"ssh -p {port} {ssh_user}@{host}",
        "ssh_config": (
            f"Host foundry-{ws.slug}\n"
            f"  HostName {host}\n"
            f"  Port {port}\n"
            f"  User {ssh_user}\n"
            f"  StrictHostKeyChecking accept-new\n"
        ),
        "has_keys": has_keys,
        "keys_injected_for_owner": ws.owner_id == user.id,
    }


@router.get("/{runtime_id}/metrics")
async def runtime_metrics(runtime_id: str,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    return await _runtime_metrics(runtime_id, user)


# ── Headless Agent Runtime: captured output + usage (spec 0caa3c5e P1) ───────

def _owns_or_super(user: CurrentUser, ws) -> bool:
    return getattr(user, "is_super_admin", False) or ws.owner_id == user.id


@router.get("/{runtime_id}/output")
async def runtime_agent_output(runtime_id: UUID,
                               user: CurrentUser = Depends(get_current_user),
                               _: None = Depends(require_workspaces_enabled)):
    """The captured final output + terminal state of a headless agent run
    (retrievable after the Runtime terminates — feeds the Phase-2 result loop)."""
    ws = await owned_runtime(runtime_id, user, Action.INSPECT)
    if ws.agent_state is None:
        raise HTTPException(status_code=409, detail="not a headless agent run")
    return {
        "runtime_id": str(ws.id), "slug": ws.slug,
        "state": ws.agent_state, "exit_code": ws.agent_exit_code,
        "output": ws.agent_output,
        "reaction_id": ws.agent_reaction_id,
        "correlation_id": ws.agent_correlation_id,
        "started_at": ws.agent_started_at.isoformat() if ws.agent_started_at else None,
        "finished_at": ws.agent_finished_at.isoformat() if ws.agent_finished_at else None,
    }


@router.get("/{runtime_id}/usage")
async def runtime_agent_usage(runtime_id: UUID,
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    """Per-Runtime usage rollup: runtime-minutes (from the lifecycle) + tokens
    (joined from the Model Gateway by this Runtime's agent-tier key)."""
    from services.compute.agent_usage import runtime_usage

    ws = await owned_runtime(runtime_id, user, Action.INSPECT)
    return await run_in_threadpool(runtime_usage, ws)


@router.get("/usage/by-reaction/{reaction_id}")
async def usage_by_reaction(reaction_id: str,
                            user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    """Aggregate usage across every Agent Runtime a Reaction spawned — the
    per-Reaction rollup the Phase-2 budget/dead-man and Phase-3 fleet consume."""
    from services.compute.agent_usage import reaction_usage

    runtimes = await run_in_threadpool(get_repository().usage_by_reaction, reaction_id)
    if not getattr(user, "is_super_admin", False):
        runtimes = [w for w in runtimes if w.owner_id == user.id]
    return await run_in_threadpool(reaction_usage, reaction_id, runtimes)


@router.post("/{runtime_id}/commit")
async def commit_runtime(runtime_id: str, body: dict = Body(default={}),
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    return await _commit_runtime(runtime_id, body, user)


@router.get("/{runtime_id}/git")
async def runtime_git(runtime_id: str, files: bool = False,
                      user: CurrentUser = Depends(get_current_user),
                      _: None = Depends(require_workspaces_enabled)):
    return await _runtime_git_status(runtime_id, files, user)


def _marker(out: str, name: str) -> str:
    """The value of an `echo NAME:value` line in a script's output ("" when absent)."""
    for line in out.splitlines():
        if line.startswith(f"{name}:"):
            return line[len(name) + 1:].strip()
    return ""


def _without_markers(out: str) -> str:
    """The script output minus the bookkeeping lines, for a message a caller reads."""
    return "\n".join(line for line in out.splitlines()
                     if not line.startswith(("PREV:", "PREVREF:", "SHA:"))).strip()


# ── Application deploys: answer at once, work in the background (CAT-390) ───

# How long a caller that asked to wait (`"wait": true`) is held before it gets
# the deploy id instead. Under the BFF's 120 s proxy timeout.
_DEPLOY_WAIT_SECONDS = 100


async def _deploy_target(runtime_id: UUID, user: CurrentUser, action: Action):
    """The application a deploy call names, and the caller's access to it."""
    repo = get_repository()
    ws = repo.get_workspace(runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    if not da.is_deployed(ws):
        if not _owns_or_super(user, ws):
            raise HTTPException(status_code=403, detail="not your runtime")
        return ws, da.Access("owner" if ws.owner_id == user.id else "super_admin")
    return ws, await da.authorize(ws, user, action, repo)


def _deploy_view(row: dict, access: da.Access) -> dict:
    """A deploy attempt as this caller may see it. The log tail is the
    application's own output, so it stays with who may read its logs."""
    from services.compute import app_deploys

    view = app_deploys.deploy_view(row)
    if access.role in ("member", "workspace_admin") and view.get("log_tail"):
        view["log_tail"] = None
        view["log_withheld"] = True
    return view


async def _runtime_health(namespace: str, slug: str) -> dict:
    from api.routes.workspaces import get_provisioner
    return await get_provisioner().runtime_health(namespace, slug)


async def _do_deploy(runtime_id: UUID, ref: str, user: CurrentUser, note: str = "",
                     wait: bool = False, origin: "dict | None" = None):
    """Start a deploy of a git ref and answer with its id (202).

    The fetch, dependency install, checkout, restart and start check run in
    ``app_deploys.run_app_deploy`` after the response; follow them at
    ``GET /runtimes/{id}/deploys/{deploy_id}``. With ``wait`` the call is held
    until the new commit is checked out and the restart requested, and answers
    the way it did before deploys were asynchronous (for the `deploy_runtime`
    and `rollback_runtime` MCP tools, whose result carries the commit).
    """
    from core.compute.k8s_client import get_k8s_client
    from services.compute import app_deploys

    repo = get_repository()
    rollback = note == "rollback"
    action = Action.ROLLBACK if rollback else Action.DEPLOY
    ws, access = await _deploy_target(runtime_id, user, action)
    if getattr(ws.type, "value", ws.type) != "application":
        raise HTTPException(status_code=409, detail="deploys apply to Application Runtimes only")
    if not app_deploys.valid_ref(ref):
        raise HTTPException(status_code=400, detail="'ref' is not a valid branch, tag or sha")
    repo.fail_stale_app_deploys(ws.id, app_deploys.STALE_SECONDS, app_deploys.STALE_REASON)
    async with da.audited(repo, ws, user, access, action, ref=ref) as found:
        row = repo.create_app_deploy(ws.id, action.value, ref, user.id, origin=origin)
        if row is None:
            active = repo.latest_app_deploy(ws.id, active_only=True) or {}
            raise HTTPException(
                status_code=409,
                detail=f"a deploy of this application is already in progress (deploy "
                       f"{active.get('id')}, step {active.get('step')}); wait for it to finish")
        found.update(outcome="accepted", deploy_id=str(row["id"]))
    rolled = asyncio.get_running_loop().create_future() if wait else None
    if rolled is not None:
        # Retrieved here so a caller that stopped waiting leaves no warning.
        rolled.add_done_callback(lambda f: f.cancelled() or f.exception())

    async def run_and_record() -> None:
        try:
            await app_deploys.run_app_deploy(
                repo, get_k8s_client(), _runtime_health, ws, row["id"], ref, note, rolled,
                actor_id=str(user.id),
                refresh=lambda id_: ws_routes.get_provisioner().refresh_workspace_runtime_status(id_))
        finally:
            ended = repo.get_app_deploy(row["id"]) or {}
            da.record(repo, ws, user, access, action,
                      "succeeded" if ended.get("status") == "succeeded" else "failed",
                      ended.get("reason") or "", ref=ref, deploy_id=str(row["id"]),
                      commit=ended.get("commit_sha"))

    app_deploys.spawn(run_and_record())
    if rolled is not None:
        try:
            done = await asyncio.wait_for(asyncio.shield(rolled), _DEPLOY_WAIT_SECONDS)
            return JSONResponse(status_code=200, content=done)
        except asyncio.TimeoutError:
            row = repo.get_app_deploy(row["id"]) or row
        except app_deploys.DeployFailed as f:
            detail = f.reason if f.http_status == 409 else f"deploy failed: {f.reason}"
            if f.log_tail and access.role != "workspace_admin":
                detail = f"{detail}\n{f.log_tail[-300:]}"
            raise HTTPException(status_code=f.http_status, detail=detail)
    view = _deploy_view(row, access)
    view["status_url"] = f"/runtimes/{runtime_id}/deploys/{view['deploy_id']}"
    return JSONResponse(status_code=202, content=view)


@router.post("/{runtime_id}/deploy", status_code=202)
async def deploy_runtime(runtime_id: UUID, body: dict = Body(default={}),
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled),
                         request: Request = None):
    """Deploy a branch, tag or sha. Answers 202 with a `deploy_id` at once."""
    ref = str(body.get("ref") or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="'ref' (branch/tag/sha) is required")
    return await _do_deploy(runtime_id, ref, user, wait=body.get("wait") is True,
                            origin=origin_of(request))


@router.get("/{runtime_id}/deploys")
async def runtime_deploys(runtime_id: UUID,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """The last 5 deploys that landed, the newest attempt (which may be running
    or have failed), and the last 20 attempts with who and what started each.
    ``created`` is the same for the application's creation, when recorded."""
    from services.compute import app_deploys

    repo = get_repository()
    ws, access = await _deploy_target(runtime_id, user, Action.VIEW)
    repo.fail_stale_app_deploys(ws.id, app_deploys.STALE_SECONDS, app_deploys.STALE_REASON)
    latest = repo.latest_app_deploy(ws.id)
    return {"deploys": repo.get_deploys(runtime_id),
            "latest": _deploy_view(latest, access) if latest else None,
            "attempts": [_deploy_view(r, access) for r in repo.list_app_deploys(ws.id)],
            "created": repo.creation_of(ws.id)}


@router.get("/{runtime_id}/deploys/{deploy_id}")
async def runtime_deploy_status(runtime_id: UUID, deploy_id: UUID,
                                user: CurrentUser = Depends(get_current_user),
                                _: None = Depends(require_workspaces_enabled)):
    """One deploy attempt: status, the step it is on and, when it failed, the
    reason and the last log lines."""
    from services.compute import app_deploys

    repo = get_repository()
    ws, access = await _deploy_target(runtime_id, user, Action.VIEW)
    repo.fail_stale_app_deploys(ws.id, app_deploys.STALE_SECONDS, app_deploys.STALE_REASON)
    row = repo.get_app_deploy(deploy_id)
    if row is None or str(row.get("workspace_id")) != str(ws.id):
        raise HTTPException(status_code=404, detail="deploy not found")
    return _deploy_view(row, access)


@router.post("/{runtime_id}/rollback", status_code=202)
async def rollback_runtime(runtime_id: UUID, body: dict = Body(default={}),
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled),
                           request: Request = None):
    """Roll back to a prior deployed SHA (any of the last 5). Defaults to the
    previous deploy when no sha is given (D6). Answers like a deploy."""
    await _deploy_target(runtime_id, user, Action.ROLLBACK)
    history = get_repository().get_deploys(runtime_id)
    if len(history) < 2:
        raise HTTPException(status_code=409, detail="no previous deploy to roll back to")
    target = str(body.get("sha") or history[1]["sha"])
    if target not in [h["sha"] for h in history]:
        raise HTTPException(status_code=400, detail="sha not in the last 5 deploys")
    return await _do_deploy(runtime_id, target, user, note="rollback",
                            wait=body.get("wait") is True, origin=origin_of(request))


@router.post("/{runtime_id}/upgrade")
async def upgrade_runtime(runtime_id: UUID, body: dict = Body(default={}),
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Upgrade a Runtime to a Container build version (D11). Rolls the image
    while RETAINING the PV (app state survives). Defaults to the Container's
    active version when no version_id is given."""
    from uuid import UUID as _UUID

    from core.compute.k8s_client import get_k8s_client

    repo = get_repository()
    ws = await owned_runtime(runtime_id, user, Action.CHANGE)
    runtime = repo.get_runtime(ws.runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="container not found")
    vid = body.get("version_id") or (str(runtime.active_version_id) if runtime.active_version_id else None)
    if not vid:
        raise HTTPException(status_code=409, detail="no Container version to upgrade to")
    build = repo.get_build(_UUID(str(vid)))
    if build is None or build.runtime_id != runtime.id:
        raise HTTPException(status_code=404, detail="version not found for this Container")
    if build.status.value != "complete" or not build.image_tag:
        raise HTTPException(status_code=409, detail="version is not a complete build")
    image = f"{runtime.image.rsplit(':', 1)[0]}:{build.image_tag}"
    repo.update_workspace_runtime_version(runtime_id, build.id)
    try:
        await get_k8s_client().set_workspace_image(ws.namespace, ws.slug, image)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"upgrade roll failed: {e}")
    return {"upgraded": True, "version_id": str(build.id),
            "version_number": build.version_number, "image": image, "pv_retained": True}


async def _longhorn(action: str, volume: str, body: dict | None = None) -> dict:
    """Call a Longhorn volume action. Defensive: {} on any failure."""
    import httpx

    base = "http://longhorn-backend.longhorn-system:9500/v1"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(f"{base}/volumes/{volume}?action={action}",
                                  json=(body or {}))
        return r.json() if r.status_code == 200 else {}
    except Exception as e:
        logger.debug("longhorn %s(%s): %s", action, volume, e)
        return {}


@router.post("/{runtime_id}/snapshot")
async def snapshot_runtime(runtime_id: UUID, body: dict = Body(default={}),
                           user: CurrentUser = Depends(get_current_user),
                           _: None = Depends(require_workspaces_enabled)):
    """Take a Longhorn snapshot of the Runtime's PV (D11 backup)."""
    from core.compute.k8s_client import get_k8s_client

    ws = await owned_runtime(runtime_id, user, Action.CHANGE)
    pv = await get_k8s_client().get_workspace_pv_name(ws.namespace, ws.slug)
    if not pv:
        raise HTTPException(status_code=409, detail="no persistent volume for this runtime")
    name = str(body.get("name") or "").strip() or None
    res = await _longhorn("snapshotCreate", pv, {"name": name} if name else {})
    snap = res.get("id") or res.get("name")
    if not snap:
        raise HTTPException(status_code=502, detail="snapshot failed (Longhorn unavailable)")
    return {"snapshot": snap, "volume": pv, "created": res.get("created")}


@router.get("/{runtime_id}/snapshots")
async def snapshots_runtime(runtime_id: UUID,
                            user: CurrentUser = Depends(get_current_user),
                            _: None = Depends(require_workspaces_enabled)):
    """List Longhorn snapshots of the Runtime's PV (D11)."""
    from core.compute.k8s_client import get_k8s_client

    ws = await owned_runtime(runtime_id, user, Action.INSPECT)
    pv = await get_k8s_client().get_workspace_pv_name(ws.namespace, ws.slug)
    if not pv:
        return {"volume": None, "snapshots": []}
    res = await _longhorn("snapshotList", pv)
    snaps = [
        {"name": s.get("name"), "created": s.get("created"),
         "size": s.get("size"), "usercreated": s.get("usercreated")}
        for s in (res.get("data") or [])
        if s.get("name") and s.get("name") != "volume-head"
    ]
    return {"volume": pv, "snapshots": snaps}


@router.post("/{runtime_id}/snapshot/{snapshot}/revert")
async def revert_snapshot(runtime_id: UUID, snapshot: str,
                          user: CurrentUser = Depends(get_current_user),
                          _: None = Depends(require_workspaces_enabled)):
    """Revert the Runtime's PV to a snapshot (D11 restore). Requires the volume
    detached — the app is stopped first; resume to bring it back on the
    restored state."""
    from core.compute.k8s_client import get_k8s_client

    ws = await owned_runtime(runtime_id, user, Action.CHANGE)
    pv = await get_k8s_client().get_workspace_pv_name(ws.namespace, ws.slug)
    if not pv:
        raise HTTPException(status_code=409, detail="no persistent volume")
    # Stop the app so the volume can be reverted (Longhorn requires detach).
    try:
        await ws_routes.stop_workspace(runtime_id, user, None)
    except Exception:
        pass
    res = await _longhorn("snapshotRevert", pv, {"name": snapshot})
    if not res:
        raise HTTPException(
            status_code=409,
            detail="revert requires the volume detached; the app was stopped — "
                   "retry, then resume to restore.")
    return {"reverted": snapshot, "volume": pv, "note": "resume the app to restore state"}


@router.get("/{runtime_id}/health")
async def runtime_health(runtime_id: UUID,
                         user: CurrentUser = Depends(get_current_user),
                         _: None = Depends(require_workspaces_enabled)):
    """Runtime health (v1.3 D10): readiness, restart count, plain-language crash
    reason and the single-replica note. The pre-crash logs are for who may
    read the logs, so not for a Workspace member or admin."""
    from api.routes.workspaces import get_provisioner
    from core.compute.k8s_client import get_k8s_client

    ws, access = await _deploy_target(runtime_id, user, Action.VIEW)
    if str(getattr(ws.status, "value", ws.status)) == "terminated":
        raise HTTPException(status_code=404, detail="runtime not found")
    health = await get_provisioner().runtime_health(ws.namespace, ws.slug)
    pre_crash_logs = ""
    if health.get("crash_reason") and access.role not in ("member", "workspace_admin"):
        try:
            pre_crash_logs = await get_k8s_client().read_workspace_logs(
                ws.namespace, ws.slug, tail_lines=100, previous=True)
        except Exception:
            pre_crash_logs = ""
    return {
        **health,
        "single_replica": True,
        "pre_crash_logs": pre_crash_logs or None,
    }


# ── Deprecated /instances alias (native reads only; Deprecation header) ─────

@alias_router.get("")
async def alias_list(all: bool = False,
                     user: CurrentUser = Depends(get_current_user),
                     _: None = Depends(require_workspaces_enabled)):
    return await _list_runtimes(all, user)


@alias_router.get("/{runtime_id}/metrics")
async def alias_metrics(runtime_id: str,
                        user: CurrentUser = Depends(get_current_user),
                        _: None = Depends(require_workspaces_enabled)):
    return await _runtime_metrics(runtime_id, user)


@alias_router.post("/{runtime_id}/commit")
async def alias_commit(runtime_id: str, body: dict = Body(default={}),
                       user: CurrentUser = Depends(get_current_user),
                       _: None = Depends(require_workspaces_enabled)):
    return await _commit_runtime(runtime_id, body, user)


@alias_router.get("/{runtime_id}/git")
async def alias_git(runtime_id: str, files: bool = False,
                    user: CurrentUser = Depends(get_current_user),
                    _: None = Depends(require_workspaces_enabled)):
    return await _runtime_git_status(runtime_id, files, user)
