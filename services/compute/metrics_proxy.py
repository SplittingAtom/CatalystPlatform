"""Named-query metrics proxy — the ONLY path between users and Prometheus
(spec 1f94d8b3 D18/D19).

The browser never talks to Prometheus. Callers pick from a FIXED vocabulary of
named queries and a window; the label selector is injected server-side from the
caller's GBAC scope (a Runtime's namespace, a Workspace's namespaces, or nothing
for cluster capacity). There is NO raw PromQL passthrough — unknown query names
return 400, non-members 403. Live charts use the SSE variants (5–10 s ticks).

This proxy serves OPERATIONAL signals only. Token/usage accounting stays on the
gateway-DB REST path (D19) and is never sourced here.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from api.middleware.auth import get_current_user
from api.routes.workspaces import get_repository, require_workspaces_enabled
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(tags=["metrics"])

PROM_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090").rstrip("/")

# window -> (range_seconds, step_seconds)
WINDOWS: dict[str, tuple[int, int]] = {
    "1h": (3600, 30),
    "24h": (86400, 300),
    "7d": (604800, 1800),
}

# ── Fixed query vocabulary ──────────────────────────────────────────────────
# {ns} is a namespace label-matcher fragment injected server-side (e.g.
# 'namespace="catalyst-ws-abc"' or 'namespace=~"a|b"'). Callers NEVER supply it.
RUNTIME_QUERIES: dict[str, str] = {
    "runtime_cpu": 'sum(rate(container_cpu_usage_seconds_total{{{ns},container!="",image!=""}}[5m]))',
    "runtime_memory": 'sum(container_memory_working_set_bytes{{{ns},container!="",image!=""}})',
    "runtime_network": (
        'sum(rate(container_network_receive_bytes_total{{{ns}}}[5m]))'
        ' + sum(rate(container_network_transmit_bytes_total{{{ns}}}[5m]))'
    ),
    "runtime_pv_usage": 'sum(kubelet_volume_stats_used_bytes{{{ns}}})',
}
RUNTIME_UNITS = {
    "runtime_cpu": "cores", "runtime_memory": "bytes",
    "runtime_network": "bytes/s", "runtime_pv_usage": "bytes",
}

# Application request metrics from Traefik per-service metrics (v1.3 D18). One
# app = one namespace = one Traefik service (<namespace>-<ingress>-<port>), so
# {svc} scopes to the app's namespace. Only valid for application-typed Runtimes.
APP_QUERIES: dict[str, str] = {
    "app_request_rate": 'sum(rate(traefik_service_requests_total{{{svc}}}[5m]))',
    "app_error_rate": (
        'sum(rate(traefik_service_requests_total{{{svc},code=~"5.."}}[5m]))'
        ' / clamp_min(sum(rate(traefik_service_requests_total{{{svc}}}[5m])), 1)'
    ),
    "app_latency": (
        'histogram_quantile(0.95, sum(rate('
        'traefik_service_request_duration_seconds_bucket{{{svc}}}[5m])) by (le))'
    ),
}
APP_UNITS = {"app_request_rate": "req/s", "app_error_rate": "ratio", "app_latency": "s"}

# Agent operational metrics (v1.4 D18) from the invocation service, scoped by the
# agent's namespace. Token accounting stays on the DB path (D19), never here.
AGENT_QUERIES: dict[str, str] = {
    "agent_invocations": 'sum(rate(catalyst_agent_invocations_total{{{ns}}}[5m]))',
    "agent_run_duration": (
        'histogram_quantile(0.95, sum(rate('
        'catalyst_agent_run_duration_seconds_bucket{{{ns}}}[5m])) by (le))'
    ),
    "agent_queue_depth": 'sum(catalyst_agent_active_runs{{{ns}}})',
}
AGENT_UNITS = {"agent_invocations": "inv/s", "agent_run_duration": "s", "agent_queue_depth": "runs"}

# Instant snapshots (multi-value dicts), not time series.
SCOPE_QUERIES = {"workspace_rollup", "cluster_capacity"}

# Nothing is reserved anymore — all three types are live as of v1.4.
RESERVED_QUERIES: set[str] = set()

ALL_KNOWN = (set(RUNTIME_QUERIES) | set(APP_QUERIES) | set(AGENT_QUERIES)
             | SCOPE_QUERIES | RESERVED_QUERIES)


def _validate_query_name(query: str, allowed: set[str]) -> None:
    if query in RESERVED_QUERIES:
        raise HTTPException(status_code=400,
                            detail=f"Query '{query}' is reserved for a future release.")
    if query not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown metrics query '{query}'. Allowed: {', '.join(sorted(allowed))}.",
        )


def _validate_window(window: str) -> tuple[int, int]:
    if window not in WINDOWS:
        raise HTTPException(status_code=400,
                            detail=f"Unknown window '{window}'. Allowed: {', '.join(WINDOWS)}.")
    return WINDOWS[window]


# ── GBAC scope resolution (server-side selector injection) ──────────────────

def _runtime_or_403(runtime_id: UUID, user: CurrentUser):
    """Load a Runtime the caller may view, else 404/403. Returns the Workspace."""
    repo = get_repository()
    ws = repo.get_workspace(runtime_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="runtime not found")
    if getattr(user, "is_super_admin", False) or ws.owner_id == user.id:
        return ws
    visible = {w.id for w in repo.list_workspaces_for_user(user.id, include_terminated=True)}
    if ws.id in visible:
        return ws
    raise HTTPException(status_code=403, detail="not a member of this runtime's workspace")


async def _viewable_runtime(runtime_id: UUID, user: CurrentUser, cache: "dict | None" = None):
    """:func:`_runtime_or_403`, plus what a Workspace member may see of a shared
    deployment (CAT-399). A private one answers 404, like one that is not there."""
    from services.compute import deployment_access as da

    try:
        return await run_in_threadpool(_runtime_or_403, runtime_id, user)
    except HTTPException as refused:
        if refused.status_code != 403:
            raise
        repo = get_repository()
        ws = await run_in_threadpool(repo.get_workspace, runtime_id)
        if ws is None or not da.is_deployed(ws):
            raise
        await da.authorize(ws, user, da.Action.VIEW, repo, cache=cache)
        return ws


def _workspace_namespaces(workspace: str, user: CurrentUser) -> list[str]:
    """Namespaces of the caller's visible Runtimes in a Workspace (org).

    Workspace membership is derived from project_ref = '<org>/<repo>'. A caller
    with zero visible Runtimes in the org gets 403.
    """
    repo = get_repository()
    rows = repo.list_workspaces_for_user(
        user.id, is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=False)
    prefix = f"{workspace}/"
    ns = [w.namespace for w in rows
          if (getattr(w, "project_ref", "") or "").startswith(prefix)]
    if not ns:
        raise HTTPException(status_code=403,
                            detail="no visible runtimes in this workspace")
    return ns


def _ns_selector(namespaces: list[str]) -> str:
    if len(namespaces) == 1:
        return f'namespace="{namespaces[0]}"'
    escaped = "|".join(namespaces)
    return f'namespace=~"{escaped}"'


# ── Prometheus execution ────────────────────────────────────────────────────

# Shared pooled client (Cycle 1 T2): reused across all Prometheus queries so we
# pay TCP/TLS setup once and keep connections alive, instead of a new client per
# call. Created lazily inside the event loop on first use.
_prom_client: httpx.AsyncClient | None = None


def _get_prom_client() -> httpx.AsyncClient:
    global _prom_client
    if _prom_client is None:
        _prom_client = httpx.AsyncClient(
            timeout=4.0,
            limits=httpx.Limits(max_connections=128, max_keepalive_connections=32),
        )
    return _prom_client


async def _prom(path: str, params: dict) -> dict:
    try:
        r = await _get_prom_client().get(f"{PROM_URL}{path}", params=params)
        if r.status_code != 200:
            return {}
        d = r.json()
        return d if d.get("status") == "success" else {}
    except Exception as e:
        logger.debug("prometheus query failed: %s", e)
        return {}


async def _range_series(promql: str, window_s: int, step_s: int) -> list[list[float]]:
    end = time.time()
    d = await _prom("/api/v1/query_range", {
        "query": promql, "start": str(end - window_s), "end": str(end), "step": str(step_s),
    })
    result = (d.get("data") or {}).get("result") or []
    if not result:
        return []
    out: list[list[float]] = []
    for t, v in result[0].get("values", []):
        try:
            value = float(v)
        except (TypeError, ValueError):
            continue
        # histogram_quantile emits "NaN" before enough samples exist;
        # float("NaN") parses fine and then poisons the JSON encoding.
        if value != value or value in (float("inf"), float("-inf")):
            continue
        out.append([float(t), value])
    return out


async def _by_namespace(promql: str) -> dict[str, float]:
    """One instant query that returns a value PER namespace.

    The multiplexed project stream uses this so a project with nine Workloads
    costs two Prometheus queries per tick instead of eighteen.
    """
    d = await _prom("/api/v1/query", {"query": promql})
    out: dict[str, float] = {}
    for row in ((d.get("data") or {}).get("result") or []):
        try:
            out[row["metric"]["namespace"]] = float(row["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return out


async def _scalar(promql: str) -> float:
    d = await _prom("/api/v1/query", {"query": promql})
    result = (d.get("data") or {}).get("result") or []
    if not result:
        return 0.0
    try:
        return float(result[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return 0.0


# ── Query builders ──────────────────────────────────────────────────────────

_PER_RUNTIME = set(RUNTIME_QUERIES) | set(APP_QUERIES) | set(AGENT_QUERIES)


def _runtime_promql(namespace: str, query: str) -> str:
    """Build the scoped PromQL for a per-Runtime / App / Agent query. Apps scope
    by their Traefik service; Runtimes + Agents by their pod namespace."""
    if query in APP_QUERIES:
        svc = f'service=~"{namespace}-.*@kubernetes"'
        return APP_QUERIES[query].format(svc=svc)
    if query in AGENT_QUERIES:
        return AGENT_QUERIES[query].format(ns=f'namespace="{namespace}"')
    return RUNTIME_QUERIES[query].format(ns=f'namespace="{namespace}"')


def _unit_for(query: str) -> str:
    return (RUNTIME_UNITS.get(query) or APP_UNITS.get(query)
            or AGENT_UNITS.get(query) or "")


async def runtime_series(namespace: str, query: str, window: str) -> dict:
    """One per-Runtime/App/Agent named query over a window, scoped to namespace."""
    _validate_query_name(query, _PER_RUNTIME)
    window_s, step_s = _validate_window(window)
    series = await _range_series(_runtime_promql(namespace, query), window_s, step_s)
    return {"query": query, "window": window, "unit": _unit_for(query), "series": series}


async def runtime_instant(namespace: str, query: str) -> float:
    _validate_query_name(query, _PER_RUNTIME)
    return await _scalar(_runtime_promql(namespace, query))


# Short TTL cache (Cycle 1 T3): landing tiles + every 7s SSE tick hit this; a
# few seconds of staleness is fine and spares Prometheus a repeated 8-query fan-out.
_CAPACITY_TTL = float(os.getenv("CAPACITY_CACHE_TTL", "5.0"))
_capacity_cache: tuple[float, dict] | None = None


async def cluster_capacity() -> dict:
    """Cluster CPU / RAM / node-health / volume rollup — the SINGLE source for
    both GET /capacity and the landing-page cluster tiles (D18). Shape matches
    the legacy /capacity response so consumers need no change; every number now
    comes from Prometheus rather than a bespoke k8s computation.

    Cycle 1 T3: the 8 independent scalar queries run concurrently (gather) and
    the result is cached for _CAPACITY_TTL seconds.
    """
    global _capacity_cache
    now = time.time()
    if _capacity_cache is not None and now - _capacity_cache[0] < _CAPACITY_TTL:
        return _capacity_cache[1]
    (cpu_used, cpu_total, mem_total, mem_avail, nodes_ready, nodes_total,
     vol_count, vol_bytes) = await asyncio.gather(
        _scalar('sum(rate(node_cpu_seconds_total{mode!="idle"}[2m]))'),
        _scalar('count(node_cpu_seconds_total{mode="idle"})'),
        _scalar('sum(node_memory_MemTotal_bytes)'),
        _scalar('sum(node_memory_MemAvailable_bytes)'),
        _scalar('count(kube_node_status_condition{condition="Ready",status="true"})'),
        _scalar('count(kube_node_info)'),
        # Workspace (Runtime) volumes: count + provisioned GiB across all
        # workspace namespaces (mounted or not) via kube-state-metrics.
        _scalar('count(kube_persistentvolumeclaim_info{namespace=~"catalyst-ws-.*"})'),
        _scalar('sum(kube_persistentvolumeclaim_resource_requests_storage_bytes{namespace=~"catalyst-ws-.*"})'),
    )
    mem_used = max(0.0, mem_total - mem_avail)
    result = {
        "query": "cluster_capacity",
        "nodes": {"ready": int(nodes_ready), "total": int(nodes_total)},
        "cpu": {"used": round(cpu_used, 2), "total": round(cpu_total, 2), "unit": "cores",
                "percent": round(cpu_used / cpu_total * 100.0, 1) if cpu_total else 0.0},
        "memory": {"used": round(mem_used / 2**30, 1), "total": round(mem_total / 2**30, 1),
                   "unit": "GiB",
                   "percent": round(mem_used / mem_total * 100.0, 1) if mem_total else 0.0},
        "volumes": {"count": int(vol_count), "provisioned_gib": round(vol_bytes / 2**30, 1)},
    }
    _capacity_cache = (now, result)
    return result


async def workspace_rollup(namespaces: list[str]) -> dict:
    """Aggregate current usage across a Workspace's Runtimes + a per-Runtime
    top list (by CPU) for the Workspace metrics tab."""
    sel = _ns_selector(namespaces)
    # Cycle 1 T3: the 5 independent queries run concurrently (gather).
    cpu, mem, d, cpu_hard, mem_hard = await asyncio.gather(
        _scalar(f'sum(rate(container_cpu_usage_seconds_total{{{sel},container!="",image!=""}}[5m]))'),
        _scalar(f'sum(container_memory_working_set_bytes{{{sel},container!="",image!=""}})'),
        # Top Runtimes by CPU (grouped by namespace = one per Runtime).
        _prom("/api/v1/query", {
            "query": f'sort_desc(sum by (namespace) (rate(container_cpu_usage_seconds_total{{{sel},container!="",image!=""}}[5m])))'
        }),
        # Quota consumption vs the namespaces' ResourceQuotas (kube-state-metrics).
        _scalar(f'sum(kube_resourcequota{{{sel},resource="requests.cpu",type="hard"}})'),
        _scalar(f'sum(kube_resourcequota{{{sel},resource="requests.memory",type="hard"}})'),
    )
    top = []
    for r in ((d.get("data") or {}).get("result") or [])[:10]:
        try:
            top.append({"namespace": r["metric"].get("namespace", ""),
                        "cpu_cores": round(float(r["value"][1]), 3)})
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return {
        "query": "workspace_rollup",
        "runtime_count": len(namespaces),
        "cpu_cores": round(cpu, 3),
        "memory_bytes": round(mem, 0),
        "quota": {
            "cpu_cores": round(cpu_hard, 2),
            "memory_bytes": round(mem_hard, 0),
        },
        "top_runtimes": top,
    }


# ── SSE helper ──────────────────────────────────────────────────────────────

async def _sse(request: Request, tick):
    """Stream ``data: {json}`` frames every ~7 s until the client disconnects.
    ``tick`` is an async callable returning the payload dict."""
    async def gen():
        while True:
            if await request.is_disconnected():
                break
            try:
                payload = await tick()
                yield f"data: {json.dumps(payload)}\n\n"
            except Exception as e:  # never kill the stream on a transient error
                yield f"event: error\ndata: {json.dumps({'detail': str(e)[:200]})}\n\n"
            await asyncio.sleep(7)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive",
    })


# ── Routes: per-Runtime ─────────────────────────────────────────────────────

@router.get("/runtimes/{runtime_id}/metrics/series")
async def runtime_metric_series(runtime_id: UUID, query: str, window: str = "1h",
                                user: CurrentUser = Depends(get_current_user),
                                _: None = Depends(require_workspaces_enabled)):
    ws = await _viewable_runtime(runtime_id, user)
    return await runtime_series(ws.namespace, query, window)


@router.get("/runtimes/{runtime_id}/metrics/stream")
async def runtime_metric_stream(runtime_id: UUID, request: Request, query: str,
                                window: str = "1h",
                                user: CurrentUser = Depends(get_current_user),
                                _: None = Depends(require_workspaces_enabled)):
    """One SSE stream for one or more named queries (spec 18a40ef3).

    ``query`` accepts a comma-separated list from the fixed vocabulary. A
    single name keeps the legacy ``{query, unit, t, value}`` frame shape the
    metrics modal parses; multiple names emit one keyed frame per tick plus
    the Runtime's limits so the client can normalize to percent without a
    second call.
    """
    ws = await _viewable_runtime(runtime_id, user)
    names = [part.strip() for part in query.split(",") if part.strip()]
    if not names:
        raise HTTPException(status_code=400, detail="query is required")
    for name in names:
        _validate_query_name(name, _PER_RUNTIME)
    _validate_window(window)

    if len(names) == 1:
        single = names[0]

        async def tick():
            return {"query": single, "unit": _unit_for(single), "t": time.time(),
                    "value": await runtime_instant(ws.namespace, single)}
        return await _sse(request, tick)

    limits = {"cpus": float(getattr(ws, "cpus", 0) or 0),
              "memory_mb": int(getattr(ws, "memory_mb", 0) or 0)}

    async def tick():
        values = await asyncio.gather(
            *(runtime_instant(ws.namespace, name) for name in names))
        return {"t": time.time(), "limits": limits,
                "series": {name: {"value": value, "unit": _unit_for(name)}
                           for name, value in zip(names, values)}}
    return await _sse(request, tick)


# ── Route: multiplexed project stream (N connections -> 1) ──────────────────

# Fixed vocabulary, same rule as everywhere else in this proxy: the caller
# picks nothing, {ns} is injected server-side. Grouped by namespace so one
# query answers for every Workload in the project at once.
PROJECT_QUERIES: dict[str, str] = {
    "cpu_cores": 'sum by (namespace) (rate(container_cpu_usage_seconds_total{{{ns},container!="",image!=""}}[5m]))',
    "memory_bytes": 'sum by (namespace) (container_memory_working_set_bytes{{{ns},container!="",image!=""}})',
}

# A project page with more Workloads than this is not a real shape; the cap
# keeps one request from building an unbounded label matcher.
MAX_STREAM_RUNTIMES = 24


@router.get("/metrics/runtimes/stream")
async def project_runtime_stream(request: Request, ids: str,
                                 user: CurrentUser = Depends(get_current_user),
                                 _: None = Depends(require_workspaces_enabled)):
    """Status + CPU/memory for MANY Runtimes over ONE connection (spec
    e9523fa8 D13).

    Every Runtime opening its own ``/metrics/stream`` meant a project with nine
    Workloads held nine SSE connections, and the tile grid makes that the norm.
    The BFF resolves a project to its Runtime ids and calls this; the
    per-Runtime stream stays for the metrics dialog.

    Scoping is identical to the per-Runtime endpoint: every id goes through
    ``_viewable_runtime``, so a non-member is rejected rather than served an
    empty stream.
    """
    raw = [part.strip() for part in ids.split(",") if part.strip()]
    if not raw:
        raise HTTPException(status_code=400, detail="ids is required")
    if len(raw) > MAX_STREAM_RUNTIMES:
        raise HTTPException(
            status_code=400,
            detail=f"at most {MAX_STREAM_RUNTIMES} runtimes per stream")
    try:
        runtime_ids = [UUID(part) for part in raw]
    except ValueError:
        raise HTTPException(status_code=400, detail="ids must be runtime UUIDs")

    async def _scope() -> list[tuple[str, str]]:
        """(runtime_id, namespace) for the ids the caller may view.

        Each id goes through the same check as the per-Runtime stream. Ids the
        caller cannot see are DROPPED rather than failing the request: a shared
        project legitimately lists a teammate's Workloads, and the per-Runtime
        stream would equally serve nothing for those. If the caller can see
        none of them they are not a member at all — that is the 403 case.
        """
        out: list[tuple[str, str]] = []
        roles: dict = {}
        for rid in runtime_ids:
            try:
                out.append((str(rid), (await _viewable_runtime(rid, user, roles)).namespace))
            except HTTPException:
                continue
        if not out:
            raise HTTPException(
                status_code=403, detail="not a member of these runtimes' workspace")
        return out

    scoped = await _scope()
    namespaces = [ns for _rid, ns in scoped]
    selector = _ns_selector(namespaces)
    repo = get_repository()

    async def tick() -> dict:
        cpu, memory = await asyncio.gather(
            _by_namespace(PROJECT_QUERIES["cpu_cores"].format(ns=selector)),
            _by_namespace(PROJECT_QUERIES["memory_bytes"].format(ns=selector)),
        )
        # Status comes from the database, not Prometheus: it is the thing the
        # tiles and tab badges key off, and it must be exact.
        rows = await run_in_threadpool(
            lambda: {str(w.id): w for w in
                     (repo.get_workspace(UUID(rid)) for rid, _ns in scoped) if w is not None})
        workloads: dict[str, dict] = {}
        for rid, ns in scoped:
            row = rows.get(rid)
            workloads[rid] = {
                "status": getattr(row, "status", None),
                "status_message": getattr(row, "status_message", None),
                "cpu_cores": round(cpu.get(ns, 0.0), 4),
                "cpu_limit": float(getattr(row, "cpus", 0) or 0),
                "memory_bytes": round(memory.get(ns, 0.0), 0),
                "memory_limit_bytes": int(getattr(row, "memory_mb", 0) or 0) * 2 ** 20,
            }
        return {"t": time.time(), "workloads": workloads}

    return await _sse(request, tick)


# ── Routes: scope-level (workspace rollup + cluster capacity) ───────────────

@router.get("/metrics/query")
async def scope_metric_query(query: str, workspace: str | None = None,
                             user: CurrentUser = Depends(get_current_user),
                             _: None = Depends(require_workspaces_enabled)):
    _validate_query_name(query, SCOPE_QUERIES)
    if query == "cluster_capacity":
        return await cluster_capacity()
    if not workspace:
        raise HTTPException(status_code=400, detail="workspace_rollup requires ?workspace=<org>")
    namespaces = await run_in_threadpool(_workspace_namespaces, workspace, user)
    return await workspace_rollup(namespaces)


@router.get("/metrics/stream")
async def scope_metric_stream(request: Request, query: str, workspace: str | None = None,
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    _validate_query_name(query, SCOPE_QUERIES)
    if query == "workspace_rollup" and not workspace:
        raise HTTPException(status_code=400, detail="workspace_rollup requires ?workspace=<org>")
    namespaces = (await run_in_threadpool(_workspace_namespaces, workspace, user)
                  if query == "workspace_rollup" else [])

    async def tick():
        return await (cluster_capacity() if query == "cluster_capacity"
                      else workspace_rollup(namespaces))
    return await _sse(request, tick)


# ── Routes: Model Serving (spec fb278c86 D21) ───────────────────────────────

# The D18 named-query vocabulary gains EXACTLY three model queries (D21):
# request rate, p95 latency, error rate — sourced from the serving router's
# counters, which carry workspace/project/model labels. Per-key and status
# breakdowns are NOT here by design: the inference log answers those via SQL
# (no per-key cardinality in Prometheus — Runtimes D19 split).
MODEL_QUERIES: dict[str, str] = {
    "model_request_rate": (
        'sum(rate(serving_router_requests_total{{'
        'workspace="{ws}",project="{proj}",model="{model}"}}[5m]))'),
    "model_error_rate": (
        'sum(rate(serving_router_requests_total{{'
        'workspace="{ws}",project="{proj}",model="{model}",status!~"2.."}}[5m]))'),
    "model_latency": (
        'histogram_quantile(0.95, sum by (le) '
        '(rate(serving_router_latency_seconds_bucket{{'
        'workspace="{ws}",project="{proj}",model="{model}"}}[5m])))'),
}
MODEL_UNITS = {"model_request_rate": "req/s", "model_error_rate": "req/s",
               "model_latency": "s"}

ALL_KNOWN |= set(MODEL_QUERIES)

_LABEL_SAFE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


def _model_scope_or_403(workspace: str, project: str, model: str, user: CurrentUser) -> None:
    """Project membership for model metrics: the caller must have at least one
    visible Runtime in this workspace/project (the Model Deployment itself
    counts). Same derivation as the workspace rollup; non-members get 403,
    and the browser never reaches Prometheus. A private deployment's metrics are
    its owner's and super-admins' (CAT-399): anyone else gets 404."""
    for part in (workspace, project):
        if not _LABEL_SAFE.match(part or ""):
            raise HTTPException(status_code=400, detail="invalid scope")
    repo = get_repository()
    rows = repo.list_workspaces_for_user(
        user.id, is_super_admin=getattr(user, "is_super_admin", False),
        include_terminated=False)
    ref = f"{workspace}/{project}"
    if not any((getattr(w, "project_ref", "") or "") == ref for w in rows):
        raise HTTPException(status_code=403,
                            detail="no visible runtimes in this project")
    deployment = repo.model_deployment_access(workspace, project, model)
    if (deployment is not None and deployment["access"] != "workspace"
            and not getattr(user, "is_super_admin", False)
            and str(deployment["owner_id"] or "") != str(user.id)):
        raise HTTPException(status_code=404, detail="no deployment for this model")


def _model_promql(workspace: str, project: str, model: str, name: str) -> str:
    if not _LABEL_SAFE.match(model or ""):
        raise HTTPException(status_code=400, detail="invalid model name")
    return MODEL_QUERIES[name].format(ws=workspace, proj=project, model=model)


@router.get("/metrics/models/{workspace}/{project}/{model}/series")
async def model_metric_series(workspace: str, project: str, model: str,
                              query: str, window: str = "1h",
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    _validate_query_name(query, set(MODEL_QUERIES))
    window_s, step_s = _validate_window(window)
    await run_in_threadpool(_model_scope_or_403, workspace, project, model, user)
    series = await _range_series(
        _model_promql(workspace, project, model, query), window_s, step_s)
    return {"query": query, "unit": MODEL_UNITS[query], "series": series}


@router.get("/metrics/models/{workspace}/{project}/{model}/stream")
async def model_metric_stream(request: Request, workspace: str, project: str,
                              model: str, query: str,
                              user: CurrentUser = Depends(get_current_user),
                              _: None = Depends(require_workspaces_enabled)):
    """SSE frames for the model page sparklines (D21) — comma-separated names
    from the three-entry vocabulary."""
    names = [part.strip() for part in query.split(",") if part.strip()]
    if not names:
        raise HTTPException(status_code=400, detail="query is required")
    for name in names:
        _validate_query_name(name, set(MODEL_QUERIES))
    await run_in_threadpool(_model_scope_or_403, workspace, project, model, user)

    async def tick():
        values = await asyncio.gather(
            *(_scalar(_model_promql(workspace, project, model, name))
              for name in names))
        return {"t": time.time(),
                "series": {name: {"value": value, "unit": MODEL_UNITS[name]}
                           for name, value in zip(names, values)}}
    return await _sse(request, tick)
