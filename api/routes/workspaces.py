"""User-facing Workspaces routes.

Admin-only operations (runtime/package/template management, Kaniko builds)
live in ``api/routes/compute_admin.py``.

Permission model:
  * Any authenticated user with ``workspaces`` module read permission can
    list the workspaces they have access to (owned or group-granted).
  * ``workspaces`` edit permission lets a user create/start/stop/delete
    workspaces they own.
  * Per-workspace group grants (``compute_workspace_access``) extend access
    to other users at reader/editor/admin levels. Grants are managed by the
    workspace owner or by any ``workspaces`` admin.
  * super_admin can manage any workspace.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri
from core.compute.config import get_compute_settings
from core.compute.k8s_client import get_k8s_client
from core.event_publishers import publish_runtime_event
from core.compute.metrics import (
    observe_workspace_counts,
    record_action,
    record_quota_rejection,
)
from core.compute.provisioner import WorkspaceProvisioner, _project_scope
from core.compute.repository import ComputeRepository, SubdomainTaken
from core.permissions import has_access
from models.auth import AccessLevel, CurrentUser
from models.compute import (
    AccessTier,
    ClusterDashboard,
    DashboardPoint,
    NodesDashboard,
    PackageBundle,
    ResourceDashboard,
    Runtime,
    Workspace,
    WorkspaceAccessLevel,
    WorkspaceAccessUpdate,
    WorkspaceCreate,
    WorkspaceFileEntry,
    WorkspaceFileListResponse,
    WorkspaceFileReadResponse,
    WorkspaceGroupAccess,
    WorkspaceListResponse,
    WorkspaceStatus,
    WorkspaceUpdate,
    WorkspacesDashboard,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------

_repository: Optional[ComputeRepository] = None


def get_repository() -> ComputeRepository:
    """Return the process-wide :class:`ComputeRepository` (lazy-initialized)."""
    global _repository
    if _repository is None:
        uri = get_app_db_uri()
        if not uri:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _repository = ComputeRepository(uri)
    return _repository


def get_provisioner() -> WorkspaceProvisioner:
    return WorkspaceProvisioner(
        repository=get_repository(),
        k8s=get_k8s_client(),
        settings=get_compute_settings(),
    )


def require_workspaces_enabled() -> None:
    from core.config_repository import ConfigRepository

    uri = get_app_db_uri()
    if not uri:
        raise HTTPException(status_code=500, detail="Application database not configured")
    flag = ConfigRepository(uri).get_flag("workspaces_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(status_code=404, detail="Workspaces feature is not enabled")


def _require_module_read(user: CurrentUser) -> None:
    if not _can(user, "workspaces", AccessLevel.READER):
        raise HTTPException(status_code=403, detail="Workspaces read access required")


def _require_module_edit(user: CurrentUser) -> None:
    if not _can(user, "workspaces", AccessLevel.CONTRIBUTOR):
        raise HTTPException(status_code=403, detail="Workspaces edit access required")


def _can(user: CurrentUser, module: str, level: AccessLevel) -> bool:
    return has_access(user, module, level)


def _require_workspace_access(
    user: CurrentUser,
    workspace: Workspace,
    level: WorkspaceAccessLevel,
) -> WorkspaceAccessLevel:
    """Require the user to have at least ``level`` access to the workspace.

    Returns the user's effective access. Raises 404 if no access at all
    (so the workspace's existence isn't leaked to unauthorized users).
    """
    # super_admin always wins.
    if getattr(user, "is_super_admin", False):
        return WorkspaceAccessLevel.ADMIN
    # Owner: admin on their own workspaces.
    if str(workspace.owner_id) == str(user.id):
        effective = WorkspaceAccessLevel.ADMIN
    else:
        repo = get_repository()
        resolved = repo.resolve_effective_access(workspace.id, user.id)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        effective = resolved

    rank = {
        WorkspaceAccessLevel.READER: 1,
        WorkspaceAccessLevel.EDITOR: 2,
        WorkspaceAccessLevel.ADMIN: 3,
    }
    if rank[effective] < rank[level]:
        raise HTTPException(
            status_code=403,
            detail=f"Requires {level.value} access to workspace",
        )
    return effective


async def _require_action(user: CurrentUser, workspace: Workspace,
                          level: WorkspaceAccessLevel, action: str, repo=None):
    """Authorize one action on a Runtime. A deployed one (an application, a
    model's container) goes through the one decision function for deployments
    (services/compute/deployment_access.py, CAT-399); any other Runtime needs
    ``level`` through ownership or a group grant."""
    from services.compute import deployment_access as da

    if da.is_deployed(workspace):
        return await da.authorize(workspace, user, da.Action(action), repo or get_repository())
    _require_workspace_access(user, workspace, level)
    return None


@asynccontextmanager
async def _audited(user: CurrentUser, workspace: Workspace, access, action: str):
    """Audit a change to a deployed Runtime; others keep the provisioner's record."""
    from services.compute import deployment_access as da

    if access is None:
        yield {}
        return
    async with da.audited(get_repository(), workspace, user, access, da.Action(action)) as found:
        yield found


def _hydrate_workspace_effective(user: CurrentUser, ws: Workspace) -> Workspace:
    """Populate ``effective_access`` on a workspace response."""
    if getattr(user, "is_super_admin", False) or str(ws.owner_id) == str(user.id):
        return ws.model_copy(update={"effective_access": WorkspaceAccessLevel.ADMIN})
    repo = get_repository()
    resolved = repo.resolve_effective_access(ws.id, user.id)
    return ws.model_copy(update={"effective_access": resolved})


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@router.get("/health")
def workspaces_health():
    """Health probe: DB connectivity and feature-flag state."""
    from core.config_repository import ConfigRepository

    uri = get_app_db_uri()
    db_ok = False
    feature_enabled = False
    if uri:
        db_ok = get_repository().health_check()
        try:
            flag = ConfigRepository(uri).get_flag("workspaces_enabled")
            feature_enabled = bool(flag and flag.enabled)
        except Exception:  # keep health cheap; flag lookups shouldn't fail hard
            pass
    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


# ---------------------------------------------------------------------------
# Runtime catalog (read-only; CRUD lives in compute_admin)
# ---------------------------------------------------------------------------


@router.get("/runtimes", response_model=list[Runtime])
async def list_available_runtimes(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Return runtimes visible to any workspace reader.

    Users launching a workspace need to pick a runtime; the admin console
    (module=compute) handles creating/editing them. This endpoint is
    read-only and intentionally lives under /workspaces so a reader can
    call it without needing compute-admin permission.

    Disabled runtimes are hidden — they can't be provisioned; the admin
    console still lists them via /compute/runtimes.
    """
    _require_module_read(user)
    return [
        r for r in get_repository().list_runtimes()
        if r.status.value != "disabled"
    ]


@router.get("/packages", response_model=list[PackageBundle])
async def list_available_packages(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Return saved package bundles a launch dialog can attach to a workspace.

    Lives under /workspaces for the same reason as /workspaces/runtimes —
    a workspace reader shouldn't need full compute-admin access just to pick
    an existing bundle.
    """
    _require_module_read(user)
    from core.compute.admin_repository import ComputeAdminRepository

    uri = get_app_db_uri()
    if not uri:
        raise HTTPException(status_code=500, detail="Application database not configured")
    return ComputeAdminRepository(uri).list_packages()


# ---------------------------------------------------------------------------
# Cluster dashboard (user-facing, shown above the Workspaces grid)
# ---------------------------------------------------------------------------


@router.get("/dashboard", response_model=ClusterDashboard)
async def workspaces_dashboard(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Cluster + caller-scoped workspace counts used by the dashboard strip.

    Resource history (sparklines) comes from Prometheus range queries over
    the last hour. Sparkline data is best-effort — if Prometheus is slow
    or unreachable, the endpoint still returns the live counts with an
    empty ``history`` list so the tiles render.
    """
    _require_module_read(user)

    from core.compute.k8s_client import get_k8s_client
    from core.compute.prometheus import (
        CPU_PERCENT_QUERY,
        MEM_PERCENT_QUERY,
        fetch_range,
    )
    import asyncio

    k8s = get_k8s_client()
    raw, cpu_history_raw, mem_history_raw = await asyncio.gather(
        # Dashboard uses CPU/RAM/nodes only — skip the slow cluster-wide pod
        # scan (WS capacity-tiles fix).
        k8s.cluster_metrics(include_pod_counts=False),
        fetch_range(CPU_PERCENT_QUERY),
        fetch_range(MEM_PERCENT_QUERY),
        return_exceptions=True,
    )

    # cluster_metrics failure → use empty values; sparkline failures → []
    if isinstance(raw, Exception):
        logger.warning("cluster_metrics() failed: %s", raw)
        raw = {
            "nodes_ready": 0, "nodes_total": 0,
            "total_cpu_cores": 0.0, "used_cpu_cores": 0.0,
            "total_memory_gib": 0.0, "used_memory_gib": 0.0,
        }
    if isinstance(cpu_history_raw, Exception):
        cpu_history_raw = []
    if isinstance(mem_history_raw, Exception):
        mem_history_raw = []

    cpu_total = float(raw.get("total_cpu_cores", 0.0) or 0.0)
    cpu_used = float(raw.get("used_cpu_cores", 0.0) or 0.0)
    mem_total = float(raw.get("total_memory_gib", 0.0) or 0.0)
    mem_used = float(raw.get("used_memory_gib", 0.0) or 0.0)

    cpu_history = [DashboardPoint(t=t, v=v) for t, v in cpu_history_raw]
    mem_history = [DashboardPoint(t=t, v=v) for t, v in mem_history_raw]

    # Scope workspace counts to what this user can see (GBAC).
    repo = get_repository()
    workspaces = repo.list_workspaces_for_user(
        user.id,
        is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=False,
    )
    # PV / provisioned-storage rollup — each workspace has exactly one PVC
    # and the DB row stores its requested size in GiB, so we don't need a
    # k8s round-trip.
    pv_count = len(workspaces)
    pv_provisioned_gib = sum(float(w.storage_gb or 0) for w in workspaces)

    ws_counts = WorkspacesDashboard(
        active=sum(
            1 for w in workspaces
            if w.status in (
                WorkspaceStatus.READY,
                WorkspaceStatus.STARTING,
                WorkspaceStatus.PROVISIONING,
                WorkspaceStatus.PENDING,
            )
        ),
        ready=sum(1 for w in workspaces if w.status == WorkspaceStatus.READY),
        stopped=sum(1 for w in workspaces if w.status == WorkspaceStatus.STOPPED),
        errored=sum(1 for w in workspaces if w.status == WorkspaceStatus.ERROR),
        pv_count=pv_count,
        pv_provisioned_gib=round(pv_provisioned_gib, 1),
    )

    cpu_percent = (cpu_used / cpu_total * 100.0) if cpu_total > 0 else 0.0
    mem_percent = (mem_used / mem_total * 100.0) if mem_total > 0 else 0.0

    return ClusterDashboard(
        nodes=NodesDashboard(
            ready=int(raw.get("nodes_ready", 0)),
            total=int(raw.get("nodes_total", 0)),
        ),
        cpu=ResourceDashboard(
            used=round(cpu_used, 2),
            total=round(cpu_total, 2),
            percent=round(cpu_percent, 1),
            unit="cores",
            history=cpu_history,
        ),
        memory=ResourceDashboard(
            used=round(mem_used, 1),
            total=round(mem_total, 1),
            percent=round(mem_percent, 1),
            unit="GiB",
            history=mem_history,
        ),
        workspaces=ws_counts,
    )


# ---------------------------------------------------------------------------
# List & create
# ---------------------------------------------------------------------------


@router.get("/runtime-metrics")
async def workspace_runtime_metrics(
    include_disk: bool = False,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Live CPU / memory (+ optional disk) for the caller's running workspaces.

    Returned as a flat list keyed by workspace id so the UI can cheaply
    merge it into its existing workspace state. Non-running workspaces are
    omitted. Disk measurement requires an ``exec`` into each pod, so it's
    opt-in (``?include_disk=true``) — cheaper calls stay snappy.
    """
    import asyncio

    _require_module_read(user)
    repo = get_repository()
    is_super = getattr(user, "is_super_admin", False)
    workspaces = repo.list_workspaces_for_user(
        user.id, is_super_admin=is_super, include_terminated=False,
    )
    running = [w for w in workspaces if w.status == WorkspaceStatus.READY]
    if not running:
        return {"workspaces": []}

    k8s = get_k8s_client()

    # CPU + memory: one metrics-server call per namespace, in parallel.
    namespaces = sorted({w.namespace for w in running})
    ns_metrics_tasks = [k8s.workspace_pod_metrics(ns) for ns in namespaces]
    ns_results = await asyncio.gather(*ns_metrics_tasks, return_exceptions=True)
    slug_to_usage: dict[str, dict[str, float]] = {}
    for r in ns_results:
        if isinstance(r, Exception) or not isinstance(r, dict):
            continue
        slug_to_usage.update(r)

    # Disk (optional): exec `df` in each pod, bounded concurrency.
    slug_to_disk: dict[str, tuple[Optional[int], Optional[int]]] = {}
    if include_disk:
        from api.routes.compute_admin import _measure_workspace_usage

        sem = asyncio.Semaphore(6)

        async def one(w: Workspace) -> None:
            async with sem:
                try:
                    slug_to_disk[w.slug] = await asyncio.wait_for(
                        _measure_workspace_usage(w.namespace, w.slug),
                        timeout=3.0,
                    )
                except Exception:
                    slug_to_disk[w.slug] = (None, None)

        await asyncio.gather(*(one(w) for w in running))

    out: list[dict] = []
    for w in running:
        cpu_mem = slug_to_usage.get(w.slug, {})
        used_b, avail_b = slug_to_disk.get(w.slug, (None, None))
        disk_used_mib: Optional[float] = None
        disk_total_mib: Optional[float] = None
        if used_b is not None:
            disk_used_mib = round(used_b / (1024 * 1024), 1)
            if avail_b is not None:
                disk_total_mib = round((used_b + avail_b) / (1024 * 1024), 1)
        out.append({
            "workspace_id": str(w.id),
            "slug": w.slug,
            "cpu_millicores": cpu_mem.get("cpu_millicores"),
            "cpu_cores": cpu_mem.get("cpu_cores"),
            "memory_mib": cpu_mem.get("memory_mib"),
            "disk_used_mib": disk_used_mib,
            "disk_total_mib": disk_total_mib,
        })
    return {"workspaces": out}


@router.get("", response_model=WorkspaceListResponse)
async def list_workspaces(
    include_terminated: bool = False,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """List workspaces visible to the caller (owned + group-granted + super)."""
    _require_module_read(user)
    repo = get_repository()
    is_super = getattr(user, "is_super_admin", False)

    workspaces = repo.list_workspaces_for_user(
        user.id,
        is_super_admin=is_super,
        include_terminated=include_terminated,
    )
    hydrated = [_hydrate_workspace_effective(user, ws) for ws in workspaces]
    return WorkspaceListResponse(workspaces=hydrated, total=len(hydrated))


def _missing_scope_detail(
    effective_type: str,
    batch_agent: bool,
    project_clone_url: "str | None",
    workspace_ref: "str | None",
) -> "str | None":
    """Why a create request lacks its mandatory tenancy scope, or None.

    Applications and Models need a Project. A persistent Agent needs a Project
    OR an explicit ``workspace_ref`` (Catalyst Agents fc2ee8af D2: one pod per
    (user, workspace), no Project required). Headless batch agents and
    Development Runtimes never need one here.
    """
    if effective_type in ("application", "model") and not project_clone_url:
        return f"{effective_type.capitalize()} Runtimes require a Project (project_clone_url)."
    if (effective_type == "agent" and not batch_agent
            and not project_clone_url and not workspace_ref):
        return "Agent Runtimes require a Project (project_clone_url) or a workspace_ref."
    return None


_PLAIN_CLONE_PATH_RE = re.compile(r"^/[^/]+/[^/]+?(?:\.git)?/?$")


def _clone_url_problem(url: str) -> Optional[str]:
    """Why ``url`` is not a plain ``http(s)://host/<org>/<repo>[.git][/]`` URL, else None.

    The org used for the membership check is parsed from the END of the string, while git
    resolves the URL properly; any query, fragment or userinfo (or extra path segments) lets
    the two disagree, so such URLs are rejected outright.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "is not a valid URL"
    if parts.scheme not in ("http", "https"):
        return "must use http or https"
    if not host:
        return "must include a host"
    if "@" in parts.netloc:
        return "must not contain credentials"
    if parts.query or parts.fragment:
        return "must not contain a query string or fragment"
    if not _PLAIN_CLONE_PATH_RE.match(parts.path):
        return "must be of the form https://<host>/<owner>/<repo>.git"
    return None


async def _require_scope_membership(payload: WorkspaceCreate, user: CurrentUser) -> None:
    """The caller must belong to every Foundry Workspace the request scopes to (WS 7645a06e).

    The provisioner injects the scoped Workspace's and Project's secret env vars and mints a
    Workspace-scoped serving token into the pod, so scope is authority. Two scopes can be
    named and both are used downstream (Project secrets come from the clone-URL org, the
    serving token from ``workspace_ref`` when set), so BOTH must pass. Service accounts have
    no Forgejo identity and are never members. No scope at all (plain development Runtime)
    is not gated here. Fails closed on Forgejo errors (inside ``is_workspace_member``).
    """
    from services.compute import workspace_membership as wm

    clone_org = None
    if payload.project_clone_url:
        problem = _clone_url_problem(payload.project_clone_url)
        if problem:
            raise HTTPException(status_code=400, detail=f"project_clone_url {problem}.")
        clone_org = wm.normalise_workspace_ref(_project_scope(payload.project_clone_url)[0])
        if clone_org is None:
            raise HTTPException(
                status_code=400,
                detail="project_clone_url does not name a valid Foundry Workspace/Project.")
    refs = tuple(dict.fromkeys(
        r for r in (wm.normalise_workspace_ref(payload.workspace_ref), clone_org) if r))
    for ref in refs:
        if wm.is_service_account(user) or not await wm.is_workspace_member(ref, user, wm.get_forgejo):
            raise HTTPException(
                status_code=403, detail=f"You are not a member of workspace '{ref}'")


@router.post("", response_model=Workspace, status_code=201)
async def create_workspace(
    payload: WorkspaceCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Provision a new workspace for the caller."""
    return await _create_workspace(payload, user)


async def _create_workspace(payload: WorkspaceCreate, user: CurrentUser, *,
                            headless_service_account_id: Optional[UUID] = None) -> Workspace:
    """The create path. ``headless_service_account_id`` (Catalyst Agents D12) is in-process only:
    the public route never accepts it (a caller could otherwise boot a pod holding another
    Workspace's sealed service-account key) and the reserved headless pod name is refused from
    the public path so nobody can squat the Workspace's shared headless pod."""
    if getattr(payload.type, "value", payload.type) == "agent":
        # Imported here only: no other Runtime type depends on the agent code (CAT-388).
        from core.compute.agent_freeze import refuse_if_frozen
        from core.compute.agent_headless import is_headless_pod_name
        refuse_if_frozen()
        if headless_service_account_id is None and is_headless_pod_name(payload.name):
            raise HTTPException(status_code=400, detail="that Runtime name is reserved for Workspace headless agents")
    _require_module_edit(user)
    # Workspace/Project scope is authority (secrets + serving token are injected), so gate it
    # before any quota read or provisioning. The in-process headless path is exempt: the agent
    # routes / Reaction dispatcher already enforced Workspace membership, and it runs as the
    # Workspace's service account, which has no Forgejo identity to check.
    if headless_service_account_id is None:
        await _require_scope_membership(payload, user)
    repo = get_repository()
    settings = get_compute_settings()

    # Foundry Runtime type (D2). Legacy /workspaces callers omit it → development.
    effective_type = (payload.type.value if payload.type else "development")

    # Per-user cap on concurrently RUNNING instances (0 = disabled).
    # Decision-5 (3-running cap / 2h hibernate) is scoped to Development
    # Runtimes only (D3); Application/Agent get Workspace-level quotas instead.
    # Hibernated (stopped) instances don't count — resume one instead.
    if (effective_type == "development"
            and settings.max_running_per_user
            and not getattr(user, "is_super_admin", False)):
        running = repo.count_running_workspaces_for_owner(user.id, runtime_type="development")
        if running >= settings.max_running_per_user:
            record_quota_rejection()
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Running-instance limit reached ({running} of "
                    f"{settings.max_running_per_user}). Hibernate or delete a "
                    "running instance, or resume an existing one."
                ),
            )

    # Application per-user cap (D3): max_application_runtimes, counted over
    # running application Runtimes only. Development cap does not apply.
    if (effective_type == "application"
            and settings.max_application_runtimes
            and not getattr(user, "is_super_admin", False)):
        running_apps = repo.count_running_workspaces_for_owner(user.id, runtime_type="application")
        if running_apps >= settings.max_application_runtimes:
            record_quota_rejection()
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Application limit reached ({running_apps} of "
                    f"{settings.max_application_runtimes}). Delete an Application "
                    "Runtime first."
                ),
            )

    # Model backstop cap (spec fb278c86): the real quota —
    # max_model_deployments, counted over DEPLOYMENTS not pods — lives in the
    # serving control plane. This per-user cap only stops a runaway serving
    # bug from flooding the cluster with pods (surge headroom included).
    if (effective_type == "model"
            and settings.max_model_runtimes
            and not getattr(user, "is_super_admin", False)):
        running_models = repo.count_running_workspaces_for_owner(user.id, runtime_type="model")
        if running_models >= settings.max_model_runtimes:
            record_quota_rejection()
            raise HTTPException(
                status_code=429,
                detail=(f"Model pod limit reached ({running_models} of "
                        f"{settings.max_model_runtimes}). Delete a Model Deployment first."))

    # Agent per-user cap (D3): max_agent_runtimes over running agent Runtimes.
    if (effective_type == "agent"
            and settings.max_agent_runtimes
            and not getattr(user, "is_super_admin", False)):
        running_agents = repo.count_running_workspaces_for_owner(user.id, runtime_type="agent")
        if running_agents >= settings.max_agent_runtimes:
            record_quota_rejection()
            raise HTTPException(
                status_code=429,
                detail=(f"Agent limit reached ({running_agents} of "
                        f"{settings.max_agent_runtimes}). Delete an Agent Runtime first."))

    # Project association is mandatory for Applications and for v1.4 persistent
    # (protocol) Agents (D4). A HEADLESS batch agent (spec 0caa3c5e — spawned
    # with a prompt, run-to-completion) does NOT require a repo: it acts against
    # the lake via MCP/REST and writes only to its own namespace.
    _batch_agent = effective_type == "agent" and payload.agent_prompt is not None
    _scope_problem = _missing_scope_detail(
        effective_type, _batch_agent, payload.project_clone_url, payload.workspace_ref)
    if _scope_problem:
        raise HTTPException(status_code=400, detail=_scope_problem)

    # Public apps are DOUBLE-gated (D9): the Helm apps.allow_public flag AND a
    # Workspace admin. This is the Helm-side gate; super-admins bypass.
    if (effective_type == "application"
            and payload.access_tier == AccessTier.PUBLIC
            and not settings.apps_allow_public
            and not getattr(user, "is_super_admin", False)):
        raise HTTPException(
            status_code=403,
            detail="Public apps are not enabled on this platform (apps.allow_public).",
        )

    # Legacy total cap (0 = disabled).
    if settings.max_workspaces_per_user and not getattr(user, "is_super_admin", False):
        active = repo.count_active_workspaces_for_owner(user.id)
        if active >= settings.max_workspaces_per_user:
            record_quota_rejection()
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Workspace quota reached ({active} of "
                    f"{settings.max_workspaces_per_user}). "
                    "Delete or stop an existing workspace first."
                ),
            )

    # WS b4378503: a private Project can only be cloned with a credential. The scope gate
    # above has passed, so mint a short-lived read-only token for the caller's own shadow
    # user (best effort; never logged or returned). Done after the quota checks so a
    # refused request never mints.
    from services.compute.clone_token import with_clone_token
    payload = await with_clone_token(
        payload, user, headless_service_account_id=headless_service_account_id)

    provisioner = get_provisioner()
    try:
        cfg = provisioner.resolve_config(
            name=payload.name,
            description=payload.description,
            template_id=payload.template_id,
            runtime_id=payload.runtime_id,
            runtime_type=effective_type,
            runtime_version_id=payload.runtime_version_id,
            subdomain=payload.subdomain,
            app_command=payload.app_command,
            app_port=payload.app_port,
            app_health_path=payload.app_health_path,
            access_tier=(payload.access_tier.value if payload.access_tier else None),
            always_on=payload.always_on,
            idle_timeout_minutes=payload.idle_timeout_minutes,
            token_quota_monthly=payload.token_quota_monthly,
            package_id=payload.package_id,
            cpus=payload.cpus,
            memory_mb=payload.memory_mb,
            storage_gb=payload.storage_gb,
            requested_slug=payload.slug,
            project_clone_url=payload.project_clone_url,
            project_git_token=payload.project_git_token,
            agent_prompt=payload.agent_prompt,
            agent_timeout_seconds=payload.agent_timeout_seconds,
            reaction_id=payload.reaction_id,
            correlation_id=payload.correlation_id,
            hibernate_on_completion=payload.hibernate_on_completion,
            model_artifact_url=payload.model_artifact_url,
            model_pull_token=payload.model_pull_token,
            model_version_label=payload.model_version_label,
            workspace_ref=payload.workspace_ref,
            headless_service_account_id=headless_service_account_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        workspace = await provisioner.create_workspace(cfg=cfg, owner_id=user.id)
    except SubdomainTaken as e:
        record_action("create", success=False)
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:
        record_action("create", success=False)
        logger.exception("create_workspace failed")
        raise HTTPException(status_code=500, detail=f"Provisioning failed: {e}") from e

    record_action("create", success=True)
    if _batch_agent:
        # Headless Agent Runtime (spec 0caa3c5e P1): the lifecycle is
        # spawned → started → completed/failed/timeout (NOT created/…), and it
        # carries the Reaction passthrough ids. No legacy dual-emit.
        publish_runtime_event(
            "spawned", workspace.slug, workspace.id, runtime=workspace,
            runtime_type=workspace.type,
            user_id=str(user.id), user_email=getattr(user, "email", "") or "",
            data={
                "runtime_id": str(workspace.runtime_id),
                "reaction_id": workspace.agent_reaction_id,
                "correlation_id": workspace.agent_correlation_id,
                "timeout_seconds": workspace.agent_timeout_seconds,
            },
        )
    else:
        publish_runtime_event(
            "created", workspace.slug, workspace.id, runtime=workspace,
            runtime_type=workspace.type, legacy_event="workspace.created",
            user_id=str(user.id), user_email=getattr(user, "email", "") or "",
            data={"runtime_id": str(workspace.runtime_id)},
        )
    # Refresh the gauge so the new workspace shows up immediately.
    try:
        observe_workspace_counts(repo)
    except Exception:
        pass
    return _hydrate_workspace_effective(user, workspace)


# ---------------------------------------------------------------------------
# Single workspace
# ---------------------------------------------------------------------------


@router.get("/{workspace_id}", response_model=Workspace)
async def get_workspace(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    _require_module_read(user)
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    access = await _require_action(
        user, workspace, WorkspaceAccessLevel.READER, "view")

    # Opportunistically reconcile status with cluster state on GET so the UI
    # sees ready transitions without needing a separate poll endpoint.
    try:
        workspace = await get_provisioner().refresh_workspace_runtime_status(workspace_id)
    except Exception as e:
        logger.warning("refresh_workspace_runtime_status failed: %s", e)

    if access is not None and access.role in ("member", "workspace_admin"):
        from services.compute.deployment_access import member_view
        return member_view(workspace)
    return _hydrate_workspace_effective(user, workspace)


@router.get("/{workspace_id}/logs")
async def get_workspace_logs(
    workspace_id: UUID,
    tail: int = 200,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Return the last N lines of stdout/stderr from the workspace pod."""
    _require_module_read(user)
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.READER, "inspect")
    tail = max(1, min(tail, 5000))
    try:
        logs = await get_k8s_client().read_workspace_logs(
            workspace.namespace, workspace.slug, tail_lines=tail,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Log read failed: {e}") from e
    return {"logs": logs or ""}


@router.get("/{workspace_id}/injected-env")
async def get_workspace_injected_env(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """The env vars actually injected into this instance (WS 2e20b90c), read
    from the live per-instance objects: plain admin vars (with values) from the
    ConfigMap, secret admin var keys (masked) from the Secret, and system vars
    (masked) from the pod's explicit env. Never returns secret or system
    values."""
    from core.compute import names
    from core.compute.env_service import build_injected_view

    _require_module_read(user)
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.READER, "inspect")

    k8s = get_k8s_client()
    try:
        plain = await k8s.read_configmap_data(
            workspace.namespace, names.workspace_envvars_cm_name(workspace.slug)
        )
        secret_keys = await k8s.read_secret_keys(
            workspace.namespace, names.workspace_envvars_secret_name(workspace.slug)
        )
        deployment = await k8s.read_workspace_deployment(
            workspace.namespace, workspace.slug
        )
        system_names = (
            [e.name for e in (deployment.spec.template.spec.containers[0].env or [])]
            if deployment is not None
            else []
        )
    except Exception as e:
        raise HTTPException(
            status_code=502, detail=f"injected-env read failed: {e}"
        ) from e

    return build_injected_view(str(workspace_id), plain, secret_keys, system_names)


@router.patch("/{workspace_id}", response_model=Workspace)
async def update_workspace(
    workspace_id: UUID,
    payload: WorkspaceUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Update name/description/lock state. Requires admin on the workspace."""
    _require_module_read(user)
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.ADMIN, "describe")

    get_repository().update_workspace_metadata(
        workspace_id,
        name=payload.name,
        description=payload.description,
        locked=payload.locked,
    )
    refreshed = get_repository().get_workspace(workspace_id)
    assert refreshed is not None
    return _hydrate_workspace_effective(user, refreshed)


@router.get("/{workspace_id}/open-url")
async def workspace_open_url(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Return the URL the UI should open for this workspace.

    Includes the runtime's auth token in the URL when the runtime supports
    URL-based auth (so the user bypasses the login form). Requires the
    caller to have at least reader access to the workspace.
    """
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.READER, "inspect")
    if workspace.status != WorkspaceStatus.READY:
        raise HTTPException(
            status_code=409,
            detail=f"Workspace is not ready (status={workspace.status.value})",
        )
    url = get_provisioner().get_open_url(workspace)
    if not url:
        raise HTTPException(status_code=409, detail="Workspace has no ingress URL")
    return {"url": url}


@router.post("/{workspace_id}/start", response_model=Workspace)
async def start_workspace(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.EDITOR, "start")

    try:
        refreshed = await get_provisioner().start_workspace(
            workspace_id, user.id, expected_owner_id=workspace.owner_id)
    except ValueError as e:
        record_action("start", success=False)
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        record_action("start", success=False)
        logger.exception("start_workspace failed")
        raise HTTPException(status_code=500, detail=f"Start failed: {e}") from e
    record_action("start", success=True)
    publish_runtime_event(
        "woken", refreshed.slug, refreshed.id, runtime=refreshed,
        runtime_type=refreshed.type, legacy_event="workspace.started",
        user_id=str(user.id), user_email=getattr(user, "email", "") or "",
    )
    return _hydrate_workspace_effective(user, refreshed)


@router.post("/{workspace_id}/stop", response_model=Workspace)
async def stop_workspace(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    access = await _require_action(
        user, workspace, WorkspaceAccessLevel.EDITOR, "stop")

    async with _audited(user, workspace, access, "stop"):
        try:
            await get_provisioner().stop_workspace(workspace_id, user.id)
        except SubdomainTaken as e:  # it was deleted, and its address given away
            record_action("stop", success=False)
            raise HTTPException(status_code=409, detail=str(e)) from e
        except ValueError as e:
            record_action("stop", success=False)
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            record_action("stop", success=False)
            logger.exception("stop_workspace failed")
            raise HTTPException(status_code=500, detail=f"Stop failed: {e}") from e
    record_action("stop", success=True)
    publish_runtime_event(
        "hibernated", workspace.slug, workspace.id, runtime=workspace,
        runtime_type=workspace.type, legacy_event="workspace.stopped",
        user_id=str(user.id), user_email=getattr(user, "email", "") or "",
    )
    refreshed = get_repository().get_workspace(workspace_id)
    assert refreshed is not None
    if access is not None and access.role == "workspace_admin":
        from services.compute.deployment_access import member_view
        return member_view(refreshed)
    return _hydrate_workspace_effective(user, refreshed)


@router.delete("/{workspace_id}", status_code=204)
async def delete_workspace(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    access = await _require_action(
        user, workspace, WorkspaceAccessLevel.ADMIN, "delete")

    async with _audited(user, workspace, access, "delete"):
        try:
            await get_provisioner().delete_workspace(workspace_id, user.id)
        except ValueError as e:
            record_action("delete", success=False)
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            record_action("delete", success=False)
            logger.exception("delete_workspace failed")
            raise HTTPException(status_code=500, detail=f"Delete failed: {e}") from e
    record_action("delete", success=True)
    publish_runtime_event(
        "deleted", workspace.slug, workspace.id, runtime=workspace,
        runtime_type=workspace.type, legacy_event="workspace.deleted",
        user_id=str(user.id), user_email=getattr(user, "email", "") or "",
    )


# ---------------------------------------------------------------------------
# File browser (in-pod, read-only)
# ---------------------------------------------------------------------------

# Hard cap on returned file size. Mirrors CribPOC's 1MB limit. Anything
# larger is a hint the user should SSH in instead.
_MAX_FILE_READ_BYTES = 1_048_576

# Base path inside the workspace pod that the file browser is allowed to
# inspect. Anything outside this tree is rejected. We resolve relative paths
# inside the pod, so the guard happens both in the shell command and in the
# route validation below.
_ALLOWED_FILE_ROOT = "/home/workspace"


def _validate_pod_path(path: str) -> str:
    """Reject obviously unsafe paths before shelling out to the pod.

    Defensive: the shell command also guards, but rejecting here stops
    garbage from ever reaching the pod and gives better error messages.
    """
    if not path:
        raise HTTPException(status_code=400, detail="path is required")
    # No NUL, no shell metacharacters that could escape a single-quoted
    # argument. Single-quote itself is the only escape vector we care about
    # since the shell cmd wraps paths in ''.
    for bad in ("\x00", "'", "`", "$(", ";", "\n", "\r"):
        if bad in path:
            raise HTTPException(status_code=400, detail="invalid characters in path")
    if not path.startswith(_ALLOWED_FILE_ROOT):
        raise HTTPException(
            status_code=400,
            detail=f"path must be under {_ALLOWED_FILE_ROOT}",
        )
    if ".." in path.split("/"):
        raise HTTPException(status_code=400, detail="'..' not permitted in path")
    return path


def _require_workspace_running(workspace: Workspace) -> None:
    if workspace.status != WorkspaceStatus.READY:
        raise HTTPException(
            status_code=409,
            detail=f"Workspace is not running (status={workspace.status.value})",
        )


@router.get("/{workspace_id}/files", response_model=WorkspaceFileListResponse)
async def list_workspace_files(
    workspace_id: UUID,
    path: str = "/home/workspace",
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """List files/folders at a path inside the workspace pod."""
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.READER, "inspect")
    _require_workspace_running(workspace)
    resolved = _validate_pod_path(path)

    # POSIX-compatible listing (works on both busybox and GNU coreutils).
    # stat -c/%Y is GNU; stat -f '%z'/'%m'/'%Sp' is BSD. Fall through both.
    cmd = (
        "ls -1A '{p}' 2>/dev/null | while IFS= read -r name; do"
        '  entry="{p}/$name";'
        '  if [ -d "$entry" ]; then t=dir; else t=file; fi;'
        "  s=$(stat -c '%s' \"$entry\" 2>/dev/null || stat -f '%z' \"$entry\" 2>/dev/null || echo 0);"
        "  m=$(stat -c '%Y' \"$entry\" 2>/dev/null || stat -f '%m' \"$entry\" 2>/dev/null || echo 0);"
        "  p=$(stat -c '%A' \"$entry\" 2>/dev/null || stat -f '%Sp' \"$entry\" 2>/dev/null || echo '----------');"
        '  printf \'%s\\t%s\\t%s\\t%s\\t%s\\n\' "$t" "$p" "$s" "$m" "$name";'
        "done"
    ).format(p=resolved)

    k8s = get_k8s_client()
    try:
        raw = await k8s.exec_in_workspace(
            workspace.namespace, workspace.slug, ["sh", "-c", cmd],
        )
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:
        logger.exception("list_workspace_files failed")
        raise HTTPException(status_code=500, detail=f"Listing failed: {e}") from e

    entries: list[WorkspaceFileEntry] = []
    for line in raw.strip().splitlines():
        if not line:
            continue
        parts = line.split("\t", 4)
        if len(parts) < 5:
            continue
        ftype, perms, size, mtime, name = parts
        try:
            parsed_size = int(size)
        except ValueError:
            parsed_size = 0
        try:
            parsed_mtime = float(mtime)
        except ValueError:
            parsed_mtime = 0.0
        entries.append(
            WorkspaceFileEntry(
                name=name,
                type=ftype,
                size=parsed_size,
                mtime=parsed_mtime,
                perms=perms,
            )
        )
    entries.sort(key=lambda e: (0 if e.type == "dir" else 1, e.name.lower()))
    return WorkspaceFileListResponse(path=resolved, entries=entries)


@router.get("/{workspace_id}/files/read", response_model=WorkspaceFileReadResponse)
async def read_workspace_file(
    workspace_id: UUID,
    path: str,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Read a file's contents from inside the workspace pod (up to 1MB)."""
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.READER, "inspect")
    _require_workspace_running(workspace)
    resolved = _validate_pod_path(path)

    k8s = get_k8s_client()

    # Check size first so we don't stream a huge file over the exec channel
    # only to reject it at the end.
    try:
        size_out = await k8s.exec_in_workspace(
            workspace.namespace,
            workspace.slug,
            ["sh", "-c", f"stat -c%s '{resolved}' 2>/dev/null || echo 0"],
        )
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    try:
        size = int(size_out.strip() or 0)
    except ValueError:
        size = 0
    if size > _MAX_FILE_READ_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File too large: {size} bytes (max {_MAX_FILE_READ_BYTES})",
        )
    if size == 0:
        # Could legitimately be an empty file; confirm existence.
        exists = (await k8s.exec_in_workspace(
            workspace.namespace,
            workspace.slug,
            ["sh", "-c", f"test -f '{resolved}' && echo yes || echo no"],
        )).strip()
        if exists != "yes":
            raise HTTPException(status_code=404, detail="File not found")

    content = await k8s.exec_in_workspace(
        workspace.namespace,
        workspace.slug,
        ["sh", "-c", f"cat '{resolved}' 2>/dev/null"],
    )
    return WorkspaceFileReadResponse(path=resolved, size=size, content=content)


# ---------------------------------------------------------------------------
# Group access management
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Reconciliation (called by a CronJob; also usable ad-hoc by admins)
# ---------------------------------------------------------------------------


@router.post("/_reconcile")
async def reconcile_workspaces(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    """Reconcile DB workspace status with live cluster state.

    Invoked by the Kubernetes CronJob in ``k8s/system/compute-reconcile-cronjob.yaml``
    every few minutes. Also exposed to admins for on-demand recovery. Safe
    to call repeatedly — all transitions are idempotent and driven by
    :meth:`WorkspaceProvisioner.refresh_workspace_runtime_status`.

    Additionally marks workspaces whose namespace has been externally
    deleted as ``terminated`` so the UI stops showing them.
    """
    if not getattr(user, "is_super_admin", False):
        if not _can(user, "workspaces", AccessLevel.CONTRIBUTOR):
            raise HTTPException(
                status_code=403, detail="Contributor access required to reconcile",
            )

    repo = get_repository()
    provisioner = get_provisioner()
    k8s = get_k8s_client()

    reconciled = 0
    terminated = 0
    errors: list[dict[str, str]] = []

    # Pull all non-terminated workspaces (super admin perspective).
    workspaces = repo.list_workspaces_for_user(
        user.id, is_super_admin=True, include_terminated=False,
    )
    for ws in workspaces:
        try:
            ns_exists = await k8s.namespace_exists(ws.namespace)
        except Exception as e:
            errors.append({"slug": ws.slug, "error": str(e)})
            continue

        if not ns_exists:
            # Namespace was externally deleted — mark terminated so UI
            # stops showing a workspace that can't be recovered.
            if ws.status != WorkspaceStatus.TERMINATED:
                repo.update_workspace_status(
                    ws.id, WorkspaceStatus.TERMINATED,
                    status_message="Namespace not found in cluster",
                    terminated_at_now=True,
                )
                terminated += 1
            continue

        try:
            await provisioner.refresh_workspace_runtime_status(ws.id)
            reconciled += 1
        except Exception as e:
            errors.append({"slug": ws.slug, "error": str(e)})

    # Refresh Prometheus gauges so we see the new status breakdown.
    try:
        observe_workspace_counts(repo)
    except Exception:
        pass

    repo.log_audit(
        action="workspaces.reconcile",
        actor_id=user.id,
        details={
            "reconciled": reconciled,
            "terminated": terminated,
            "errors": len(errors),
        },
    )
    return {
        "reconciled": reconciled,
        "terminated_stale": terminated,
        "errors": errors,
    }


@router.get("/{workspace_id}/access", response_model=list[WorkspaceGroupAccess])
async def list_workspace_access(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.ADMIN, "grants")
    return get_repository().list_workspace_access_grants(workspace_id)


@router.put("/{workspace_id}/access", response_model=list[WorkspaceGroupAccess])
async def replace_workspace_access(
    workspace_id: UUID,
    payload: WorkspaceAccessUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_workspaces_enabled),
):
    workspace = get_repository().get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    await _require_action(
        user, workspace, WorkspaceAccessLevel.ADMIN, "grants")

    get_repository().replace_workspace_access(
        workspace_id, payload.grants, granted_by=user.id,
    )
    get_repository().log_audit(
        action="workspace.access.update",
        actor_id=user.id,
        workspace_id=workspace_id,
        details={"grant_count": len(payload.grants)},
    )
    return get_repository().list_workspace_access_grants(workspace_id)
