"""Kubernetes infrastructure management API endpoints.

Active when `infrastructure_mode == 'k8s'`. Provides read-only visibility into
the cluster the API runs on: namespaces, nodes, deployments, pods, and pod
logs. Mutating operations (restart, scale, delete) are intentionally not in
scope here - those will land in a follow-up once we've validated the read
surface against real UI usage.

The shared `/infrastructure/status` endpoint lives here (not in the docker
module) because it reports which backend is active.
"""

import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.middleware.permissions import require_super_admin
from api.services import k8s_inventory
from config.settings import get_infrastructure_mode
from kubernetes_asyncio.client.exceptions import ApiException
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/infrastructure", tags=["Infrastructure"])


# ============================================================================
# Response models
# ============================================================================


class InfrastructureStatus(BaseModel):
    mode: str  # 'disabled' | 'docker' | 'k8s'
    enabled: bool
    docker_available: bool
    docker_version: Optional[str] = None
    k8s_available: bool
    k8s_version: Optional[str] = None


class K8sNamespace(BaseModel):
    name: str
    status: str
    age_seconds: int
    labels: dict[str, str] = Field(default_factory=dict)


class K8sNode(BaseModel):
    name: str
    status: str
    roles: list[str]
    age_seconds: int
    internal_ip: Optional[str] = None
    kubelet_version: Optional[str] = None
    os_image: Optional[str] = None
    kernel_version: Optional[str] = None
    container_runtime: Optional[str] = None
    capacity_cpu: Optional[str] = None
    capacity_memory: Optional[str] = None
    allocatable_cpu: Optional[str] = None
    allocatable_memory: Optional[str] = None


class NodeDrive(BaseModel):
    """One real filesystem on a node, from node-exporter via Prometheus."""

    device: str
    mountpoint: str
    fstype: str
    size_bytes: int
    used_bytes: int
    avail_bytes: int
    used_percent: float


class NodeStorageResponse(BaseModel):
    """Per-node drive inventory keyed by node name. ``available`` is False
    when Prometheus / node-exporter can't be reached (the UI hides the
    storage section rather than erroring the whole Nodes tab)."""

    available: bool
    nodes: dict[str, list[NodeDrive]] = Field(default_factory=dict)


class K8sDeployment(BaseModel):
    name: str
    namespace: str
    replicas_desired: int
    replicas_ready: int
    replicas_available: int
    replicas_unavailable: int
    strategy: str
    age_seconds: int
    images: list[str] = Field(default_factory=list)


class K8sPodSummary(BaseModel):
    name: str
    namespace: str
    status: str
    phase: str
    ready: str
    restart_count: int
    age_seconds: int
    node: Optional[str] = None
    pod_ip: Optional[str] = None
    containers: int


class K8sContainerStatus(BaseModel):
    name: str
    image: str
    ready: bool
    restart_count: int
    state: str
    state_reason: Optional[str] = None


class K8sPodCondition(BaseModel):
    type: str
    status: str
    reason: Optional[str] = None
    message: Optional[str] = None
    last_transition: Optional[str] = None


class K8sPodDetails(K8sPodSummary):
    container_statuses: list[K8sContainerStatus] = Field(default_factory=list)
    init_container_statuses: list[K8sContainerStatus] = Field(default_factory=list)
    conditions: list[K8sPodCondition] = Field(default_factory=list)
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    node_selector: dict[str, str] = Field(default_factory=dict)
    qos_class: Optional[str] = None
    start_time: Optional[str] = None


class K8sPodLogs(BaseModel):
    namespace: str
    pod: str
    container: Optional[str] = None
    logs: str
    lines: int


class NamespaceListResponse(BaseModel):
    namespaces: list[K8sNamespace]
    count: int


class NodeListResponse(BaseModel):
    nodes: list[K8sNode]
    count: int


class DeploymentListResponse(BaseModel):
    deployments: list[K8sDeployment]
    count: int


class PodListResponse(BaseModel):
    pods: list[K8sPodSummary]
    count: int


# ============================================================================
# Internal helpers
# ============================================================================


def _check_mode_k8s() -> None:
    if get_infrastructure_mode() != "k8s":
        raise HTTPException(
            status_code=404,
            detail="Infrastructure module is not running in k8s mode",
        )


def _wrap_api_exception(e: Exception) -> HTTPException:
    """Map a kubernetes-asyncio exception to an HTTPException.

    404 from the cluster passes through; other errors collapse to 503 because
    they indicate a control-plane problem rather than something the caller
    can fix by retrying with different params.
    """
    if isinstance(e, ApiException):
        if e.status == 404:
            return HTTPException(status_code=404, detail="Resource not found")
        if e.status == 403:
            logger.warning(f"K8s RBAC denial: {e}")
            return HTTPException(
                status_code=503,
                detail="Catalyst's ServiceAccount lacks RBAC for this resource",
            )
        logger.error(f"K8s API error: status={e.status} reason={e.reason}")
    else:
        logger.error(f"Unexpected K8s client error: {e}")
    return HTTPException(
        status_code=503,
        detail="Failed to talk to the Kubernetes API",
    )


_VALID_K8S_NAME = re.compile(r"^[a-z0-9]([-a-z0-9]{0,251}[a-z0-9])?$")


def _validate_k8s_name(name: str, kind: str) -> str:
    """RFC 1123 DNS label/subdomain. Defensive: blocks path traversal in URLs."""
    if not _VALID_K8S_NAME.match(name):
        raise HTTPException(status_code=400, detail=f"Invalid {kind} name")
    return name


# ---------------------------------------------------------------------------
# Probes for /status
# ---------------------------------------------------------------------------


async def _probe_k8s() -> tuple[bool, Optional[str]]:
    try:
        from kubernetes_asyncio import client as k8s_client
        from kubernetes_asyncio import config as k8s_config

        try:
            k8s_config.load_incluster_config()
        except k8s_config.ConfigException:
            await k8s_config.load_kube_config()

        async with k8s_client.ApiClient() as api:
            version = await k8s_client.VersionApi(api).get_code()
            return True, getattr(version, "git_version", None)
    except Exception as e:
        logger.debug(f"K8s probe failed: {e}")
        return False, None


def _probe_docker() -> tuple[bool, Optional[str]]:
    try:
        from api.services.docker_service import DockerService

        if DockerService.is_available():
            return True, DockerService.get_version()
    except Exception as e:
        logger.debug(f"Docker probe failed: {e}")
    return False, None


# ============================================================================
# Endpoints
# ============================================================================


@router.get("/status", response_model=InfrastructureStatus)
async def get_infrastructure_status() -> InfrastructureStatus:
    """Report the active infrastructure mode and backend availability.

    Public (no auth) so the UI can render the right placeholder before the
    user has logged in.
    """
    mode = get_infrastructure_mode()
    docker_available, docker_version = _probe_docker()
    k8s_available, k8s_version = await _probe_k8s()
    return InfrastructureStatus(
        mode=mode,
        enabled=mode != "disabled",
        docker_available=docker_available,
        docker_version=docker_version,
        k8s_available=k8s_available,
        k8s_version=k8s_version,
    )


@router.get("/namespaces", response_model=NamespaceListResponse)
async def list_namespaces(
    user: CurrentUser = Depends(require_super_admin),
) -> NamespaceListResponse:
    _check_mode_k8s()
    try:
        items = await k8s_inventory.list_namespaces()
    except Exception as e:
        raise _wrap_api_exception(e)
    return NamespaceListResponse(
        namespaces=[K8sNamespace(**n) for n in items],
        count=len(items),
    )


@router.get("/nodes", response_model=NodeListResponse)
async def list_nodes(
    user: CurrentUser = Depends(require_super_admin),
) -> NodeListResponse:
    _check_mode_k8s()
    try:
        items = await k8s_inventory.list_nodes()
    except Exception as e:
        raise _wrap_api_exception(e)
    return NodeListResponse(
        nodes=[K8sNode(**n) for n in items],
        count=len(items),
    )


# Pseudo-filesystems carry no capacity information worth showing.
_FS_EXCLUDE = "tmpfs|ramfs|overlay|squashfs|iso9660"


@router.get("/nodes/storage", response_model=NodeStorageResponse)
async def nodes_storage(
    user: CurrentUser = Depends(require_super_admin),
) -> NodeStorageResponse:
    """Per-drive disk capacity/usage for every node, from node-exporter.

    The node-exporter DaemonSet labels each series with the node's name as
    ``instance``, so results key directly onto ``K8sNode.name``.
    """
    from core.compute.prometheus import fetch_instant

    _check_mode_k8s()
    selector = f'{{fstype!~"{_FS_EXCLUDE}"}}'
    size_series = await fetch_instant(f"node_filesystem_size_bytes{selector}")
    avail_series = await fetch_instant(f"node_filesystem_avail_bytes{selector}")
    free_series = await fetch_instant(f"node_filesystem_free_bytes{selector}")
    if not size_series:
        return NodeStorageResponse(available=False)

    def _key(metric: dict) -> tuple[str, str, str]:
        return (metric.get("instance", ""), metric.get("device", ""),
                metric.get("mountpoint", ""))

    avail_by_key = {_key(s["metric"]): s["value"] for s in avail_series}
    free_by_key = {_key(s["metric"]): s["value"] for s in free_series}
    nodes: dict[str, list[NodeDrive]] = {}
    for s in size_series:
        metric = s["metric"]
        instance, device, mountpoint = _key(metric)
        size = int(s["value"])
        if not instance or size <= 0:
            continue
        key = (instance, device, mountpoint)
        avail = int(avail_by_key.get(key, 0))
        # df semantics: used excludes the fs's reserved blocks (free != avail
        # on ext4 — ~5% is root-reserved), and Use% is used / (used + avail).
        free = int(free_by_key.get(key, avail))
        used = max(0, size - free)
        denom = used + avail
        nodes.setdefault(instance, []).append(NodeDrive(
            device=device,
            mountpoint=mountpoint,
            fstype=metric.get("fstype", ""),
            size_bytes=size,
            used_bytes=used,
            avail_bytes=avail,
            used_percent=round(100.0 * used / denom, 1) if denom else 0.0,
        ))
    for drives in nodes.values():
        # Root first, then the rest alphabetically — stable card layout.
        drives.sort(key=lambda d: (d.mountpoint != "/", d.mountpoint))
    return NodeStorageResponse(available=True, nodes=nodes)


@router.get("/deployments", response_model=DeploymentListResponse)
async def list_deployments(
    namespace: Optional[str] = Query(None, description="Filter by namespace"),
    user: CurrentUser = Depends(require_super_admin),
) -> DeploymentListResponse:
    _check_mode_k8s()
    if namespace:
        namespace = _validate_k8s_name(namespace, "namespace")
    try:
        items = await k8s_inventory.list_deployments(namespace=namespace)
    except Exception as e:
        raise _wrap_api_exception(e)
    return DeploymentListResponse(
        deployments=[K8sDeployment(**d) for d in items],
        count=len(items),
    )


@router.get("/pods", response_model=PodListResponse)
async def list_pods(
    namespace: Optional[str] = Query(None, description="Filter by namespace"),
    status: Optional[str] = Query(None, description="Filter by pod phase (Running, Pending, ...)"),
    user: CurrentUser = Depends(require_super_admin),
) -> PodListResponse:
    _check_mode_k8s()
    if namespace:
        namespace = _validate_k8s_name(namespace, "namespace")
    try:
        items = await k8s_inventory.list_pods(namespace=namespace, status=status)
    except Exception as e:
        raise _wrap_api_exception(e)
    return PodListResponse(
        pods=[K8sPodSummary(**p) for p in items],
        count=len(items),
    )


@router.get("/pods/{namespace}/{name}", response_model=K8sPodDetails)
async def get_pod(
    namespace: str,
    name: str,
    user: CurrentUser = Depends(require_super_admin),
) -> K8sPodDetails:
    _check_mode_k8s()
    namespace = _validate_k8s_name(namespace, "namespace")
    name = _validate_k8s_name(name, "pod")
    try:
        item = await k8s_inventory.get_pod(namespace, name)
    except Exception as e:
        raise _wrap_api_exception(e)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Pod not found: {namespace}/{name}")
    return K8sPodDetails(**item)


@router.get("/pods/{namespace}/{name}/logs", response_model=K8sPodLogs)
async def get_pod_logs(
    namespace: str,
    name: str,
    container: Optional[str] = Query(None, description="Container name (defaults to first)"),
    tail: int = Query(200, ge=1, le=10000, description="Number of lines from the end"),
    timestamps: bool = Query(True, description="Include timestamps"),
    previous: bool = Query(False, description="Get logs from previous container instance"),
    user: CurrentUser = Depends(require_super_admin),
) -> K8sPodLogs:
    _check_mode_k8s()
    namespace = _validate_k8s_name(namespace, "namespace")
    name = _validate_k8s_name(name, "pod")
    if container is not None:
        container = _validate_k8s_name(container, "container")
    try:
        logs = await k8s_inventory.get_pod_logs(
            namespace=namespace,
            name=name,
            container=container,
            tail_lines=tail,
            timestamps=timestamps,
            previous=previous,
        )
    except Exception as e:
        raise _wrap_api_exception(e)
    if logs is None:
        raise HTTPException(status_code=404, detail=f"Pod not found: {namespace}/{name}")
    line_count = len(logs.strip().split("\n")) if logs.strip() else 0
    return K8sPodLogs(
        namespace=namespace,
        pod=name,
        container=container,
        logs=logs,
        lines=line_count,
    )
