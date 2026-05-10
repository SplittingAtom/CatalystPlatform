"""Kubernetes infrastructure management API endpoints.

Skeleton for the K8s replacement of the legacy Docker-based Infrastructure
module. Activated when `infrastructure_mode == 'k8s'`. The list endpoints
currently return 501 - they will be filled in once the read-only parity work
lands.

The shared `/infrastructure/status` endpoint is owned by this module (rather
than the docker module) because it reports which backend is currently active.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from api.middleware.permissions import require_super_admin
from config.settings import get_infrastructure_mode
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/infrastructure", tags=["Infrastructure"])


# ============================================================================
# Response Models
# ============================================================================


class InfrastructureStatus(BaseModel):
    """Infrastructure module status reporting which backend (if any) is active."""

    mode: str  # 'disabled' | 'docker' | 'k8s'
    enabled: bool
    docker_available: bool
    docker_version: Optional[str] = None
    k8s_available: bool
    k8s_version: Optional[str] = None


# ============================================================================
# Internal helpers
# ============================================================================


def _check_mode_k8s() -> None:
    """404 if the active mode isn't k8s."""
    if get_infrastructure_mode() != "k8s":
        raise HTTPException(
            status_code=404,
            detail="Infrastructure module is not running in k8s mode",
        )


async def _probe_k8s() -> tuple[bool, Optional[str]]:
    """Best-effort liveness probe for the Kubernetes API server.

    Returns (available, git_version). Any failure (no kubeconfig, network,
    permission) is collapsed to (False, None) - this endpoint is public and
    must not leak cluster details on error.
    """
    try:
        from kubernetes_asyncio import client as k8s_client
        from kubernetes_asyncio import config as k8s_config

        try:
            k8s_config.load_incluster_config()
        except k8s_config.ConfigException:
            await k8s_config.load_kube_config()

        async with k8s_client.ApiClient() as api:
            version_api = k8s_client.VersionApi(api)
            version = await version_api.get_code()
            return True, getattr(version, "git_version", None)
    except Exception as e:
        logger.debug(f"K8s probe failed: {e}")
        return False, None


def _probe_docker() -> tuple[bool, Optional[str]]:
    """Best-effort liveness probe for the local Docker daemon.

    Reused from the legacy docker module so /status can report both backends.
    """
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


@router.get("/nodes")
async def list_nodes(user: CurrentUser = Depends(require_super_admin)) -> None:
    """List cluster nodes. Not yet implemented."""
    _check_mode_k8s()
    raise HTTPException(status_code=501, detail="Not implemented")


@router.get("/pods")
async def list_pods(user: CurrentUser = Depends(require_super_admin)) -> None:
    """List pods across namespaces. Not yet implemented."""
    _check_mode_k8s()
    raise HTTPException(status_code=501, detail="Not implemented")


@router.get("/deployments")
async def list_deployments(user: CurrentUser = Depends(require_super_admin)) -> None:
    """List deployments across namespaces. Not yet implemented."""
    _check_mode_k8s()
    raise HTTPException(status_code=501, detail="Not implemented")
