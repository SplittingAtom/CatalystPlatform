"""Read-only inventory of the Kubernetes cluster the API is running on.

Backs the `/infrastructure/*` endpoints when `infrastructure_mode == 'k8s'`.
Intentionally separate from `core/compute/k8s_client.py`: that module is the
workspace provisioner and owns CRUD over a narrow set of objects in dynamic
namespaces. This module is cluster-wide read-only and has no business mixing
with provisioning state.

All functions return plain dicts so the route layer can validate them through
Pydantic models without coupling to kubernetes-asyncio types.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from kubernetes_asyncio import client as k8s
from kubernetes_asyncio import config as k8s_config

from api.services.docker_service import SECRET_LOG_PATTERNS

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Client lifecycle
# ---------------------------------------------------------------------------
#
# kubernetes-asyncio's ApiClient wraps an aiohttp ClientSession; building one
# per request is wasteful. We cache a single client at module scope, lazily
# loading the kubeconfig on first use. The API process stays alive for the
# lifetime of the pod, so a single client is safe.

_api_client: Optional[k8s.ApiClient] = None


async def _ensure_loaded() -> k8s.ApiClient:
    global _api_client
    if _api_client is not None:
        return _api_client

    try:
        k8s_config.load_incluster_config()
    except k8s_config.ConfigException:
        await k8s_config.load_kube_config()

    _api_client = k8s.ApiClient()
    return _api_client


async def shutdown() -> None:
    """Close the cached client. Called from app shutdown if needed."""
    global _api_client
    if _api_client is not None:
        await _api_client.close()
        _api_client = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _age_seconds(t: Optional[datetime]) -> int:
    if t is None:
        return 0
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return int((datetime.now(timezone.utc) - t).total_seconds())


def _container_state(state: Any) -> tuple[str, Optional[str]]:
    """Collapse a V1ContainerState into (state_name, reason)."""
    if state is None:
        return "unknown", None
    if state.running:
        return "running", None
    if state.waiting:
        return "waiting", state.waiting.reason
    if state.terminated:
        return "terminated", state.terminated.reason
    return "unknown", None


def _container_status(status: Any) -> dict[str, Any]:
    state, reason = _container_state(status.state)
    return {
        "name": status.name,
        "image": status.image,
        "ready": bool(status.ready),
        "restart_count": int(status.restart_count or 0),
        "state": state,
        "state_reason": reason,
    }


def _node_roles(labels: dict[str, str]) -> list[str]:
    prefix = "node-role.kubernetes.io/"
    return sorted([k[len(prefix):] for k in labels if k.startswith(prefix)] or ["worker"])


def _node_status(node: Any) -> str:
    for cond in (node.status.conditions or []):
        if cond.type == "Ready":
            return "Ready" if cond.status == "True" else "NotReady"
    return "Unknown"


def _format_pod_ready(statuses: list[Any]) -> str:
    if not statuses:
        return "0/0"
    ready = sum(1 for s in statuses if s.ready)
    return f"{ready}/{len(statuses)}"


def _safe_dict(d: Optional[dict[str, str]]) -> dict[str, str]:
    return dict(d) if d else {}


# ---------------------------------------------------------------------------
# List operations
# ---------------------------------------------------------------------------


async def list_namespaces() -> list[dict[str, Any]]:
    api_client = await _ensure_loaded()
    core = k8s.CoreV1Api(api_client)
    resp = await core.list_namespace()
    out: list[dict[str, Any]] = []
    for ns in resp.items:
        out.append({
            "name": ns.metadata.name,
            "status": (ns.status.phase if ns.status else None) or "Unknown",
            "age_seconds": _age_seconds(ns.metadata.creation_timestamp),
            "labels": _safe_dict(ns.metadata.labels),
        })
    return out


async def list_nodes() -> list[dict[str, Any]]:
    api_client = await _ensure_loaded()
    core = k8s.CoreV1Api(api_client)
    resp = await core.list_node()
    out: list[dict[str, Any]] = []
    for node in resp.items:
        addresses = {a.type: a.address for a in (node.status.addresses or [])}
        info = node.status.node_info
        capacity = node.status.capacity or {}
        allocatable = node.status.allocatable or {}
        out.append({
            "name": node.metadata.name,
            "status": _node_status(node),
            "roles": _node_roles(_safe_dict(node.metadata.labels)),
            "age_seconds": _age_seconds(node.metadata.creation_timestamp),
            "internal_ip": addresses.get("InternalIP"),
            "kubelet_version": info.kubelet_version if info else None,
            "os_image": info.os_image if info else None,
            "kernel_version": info.kernel_version if info else None,
            "container_runtime": info.container_runtime_version if info else None,
            "capacity_cpu": capacity.get("cpu"),
            "capacity_memory": capacity.get("memory"),
            "allocatable_cpu": allocatable.get("cpu"),
            "allocatable_memory": allocatable.get("memory"),
        })
    return out


async def list_deployments(namespace: Optional[str] = None) -> list[dict[str, Any]]:
    api_client = await _ensure_loaded()
    apps = k8s.AppsV1Api(api_client)
    if namespace:
        resp = await apps.list_namespaced_deployment(namespace)
    else:
        resp = await apps.list_deployment_for_all_namespaces()
    out: list[dict[str, Any]] = []
    for d in resp.items:
        spec = d.spec
        status = d.status
        containers = (spec.template.spec.containers or []) if spec and spec.template and spec.template.spec else []
        strategy = spec.strategy.type if (spec and spec.strategy) else "RollingUpdate"
        out.append({
            "name": d.metadata.name,
            "namespace": d.metadata.namespace,
            "replicas_desired": int(spec.replicas or 0) if spec else 0,
            "replicas_ready": int(status.ready_replicas or 0) if status else 0,
            "replicas_available": int(status.available_replicas or 0) if status else 0,
            "replicas_unavailable": int(status.unavailable_replicas or 0) if status else 0,
            "strategy": strategy,
            "age_seconds": _age_seconds(d.metadata.creation_timestamp),
            "images": [c.image for c in containers],
        })
    return out


async def list_pods(
    namespace: Optional[str] = None,
    status: Optional[str] = None,
) -> list[dict[str, Any]]:
    api_client = await _ensure_loaded()
    core = k8s.CoreV1Api(api_client)
    if namespace:
        resp = await core.list_namespaced_pod(namespace)
    else:
        resp = await core.list_pod_for_all_namespaces()

    out: list[dict[str, Any]] = []
    for p in resp.items:
        phase = (p.status.phase if p.status else None) or "Unknown"
        if status and phase.lower() != status.lower():
            continue
        cs = p.status.container_statuses or [] if p.status else []
        out.append({
            "name": p.metadata.name,
            "namespace": p.metadata.namespace,
            "phase": phase,
            "status": phase,
            "ready": _format_pod_ready(cs),
            "restart_count": sum(int(s.restart_count or 0) for s in cs),
            "age_seconds": _age_seconds(p.metadata.creation_timestamp),
            "node": p.spec.node_name if p.spec else None,
            "pod_ip": p.status.pod_ip if p.status else None,
            "containers": len(p.spec.containers or []) if p.spec else 0,
        })
    return out


async def get_pod(namespace: str, name: str) -> Optional[dict[str, Any]]:
    api_client = await _ensure_loaded()
    core = k8s.CoreV1Api(api_client)
    try:
        p = await core.read_namespaced_pod(name=name, namespace=namespace)
    except k8s.exceptions.ApiException as e:
        if e.status == 404:
            return None
        raise

    cs = p.status.container_statuses or [] if p.status else []
    ics = p.status.init_container_statuses or [] if p.status else []
    conditions = []
    if p.status and p.status.conditions:
        for c in p.status.conditions:
            conditions.append({
                "type": c.type,
                "status": c.status,
                "reason": c.reason,
                "message": c.message,
                "last_transition": c.last_transition_time.isoformat() if c.last_transition_time else None,
            })

    return {
        "name": p.metadata.name,
        "namespace": p.metadata.namespace,
        "phase": (p.status.phase if p.status else None) or "Unknown",
        "status": (p.status.phase if p.status else None) or "Unknown",
        "ready": _format_pod_ready(cs),
        "restart_count": sum(int(s.restart_count or 0) for s in cs),
        "age_seconds": _age_seconds(p.metadata.creation_timestamp),
        "node": p.spec.node_name if p.spec else None,
        "pod_ip": p.status.pod_ip if p.status else None,
        "containers": len(p.spec.containers or []) if p.spec else 0,
        "container_statuses": [_container_status(s) for s in cs],
        "init_container_statuses": [_container_status(s) for s in ics],
        "conditions": conditions,
        "labels": _safe_dict(p.metadata.labels),
        "annotations": _safe_dict(p.metadata.annotations),
        "node_selector": _safe_dict(p.spec.node_selector if p.spec else None),
        "qos_class": p.status.qos_class if p.status else None,
        "start_time": p.status.start_time.isoformat() if (p.status and p.status.start_time) else None,
    }


async def get_pod_logs(
    namespace: str,
    name: str,
    container: Optional[str] = None,
    tail_lines: int = 200,
    timestamps: bool = True,
    previous: bool = False,
) -> Optional[str]:
    """Return the last ``tail_lines`` of pod log output, secrets redacted.

    Returns ``None`` if the pod (or container) does not exist; raises
    ApiException for other API-level errors so the route layer can map them.
    """
    api_client = await _ensure_loaded()
    core = k8s.CoreV1Api(api_client)
    try:
        raw = await core.read_namespaced_pod_log(
            name=name,
            namespace=namespace,
            container=container,
            tail_lines=tail_lines,
            timestamps=timestamps,
            previous=previous,
        )
    except k8s.exceptions.ApiException as e:
        if e.status == 404:
            return None
        raise

    return _sanitize_logs(raw or "")


def _sanitize_logs(logs: str) -> str:
    """Redact common secret patterns. Mirrors DockerService log handling."""
    result = logs
    for pattern in SECRET_LOG_PATTERNS:
        result = pattern.sub("***REDACTED***", result)
    return result
