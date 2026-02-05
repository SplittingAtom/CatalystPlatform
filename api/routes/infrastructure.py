"""Infrastructure management API endpoints.

Provides read-only access to Docker containers, stacks, and resource metrics.
This is Phase 1 (read-only monitoring). Phase 2 will add control operations.
"""

import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.middleware.permissions import require_super_admin
from api.services.docker_service import DockerService
from config.settings import is_feature_enabled
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

# Valid container ID pattern: alphanumeric with dashes, underscores, dots
# Max length 128 (Docker's container name limit)
CONTAINER_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")

router = APIRouter(prefix="/infrastructure", tags=["Infrastructure"])


# ============================================================================
# Response Models
# ============================================================================


class InfrastructureStatus(BaseModel):
    """Infrastructure module status."""

    enabled: bool
    docker_available: bool
    docker_version: Optional[str] = None


class DockerStack(BaseModel):
    """Docker Compose stack summary."""

    name: str
    services_count: int
    running_count: int
    status: str  # "running", "partial", "stopped"


class StackListResponse(BaseModel):
    """List of Docker stacks."""

    stacks: list[DockerStack]
    count: int


class ContainerSummary(BaseModel):
    """Container summary for list views."""

    id: str
    name: str
    image: str
    status: str  # "running", "exited", "paused", "restarting"
    state: str
    created_at: str
    started_at: Optional[str] = None
    stack: Optional[str] = None
    service: Optional[str] = None
    ports: list[str] = Field(default_factory=list)
    health: Optional[str] = None  # "healthy", "unhealthy", "starting"


class ContainerListResponse(BaseModel):
    """List of containers."""

    containers: list[ContainerSummary]
    count: int


class ContainerStats(BaseModel):
    """Container resource statistics."""

    cpu_percent: float
    memory_usage_mb: float
    memory_limit_mb: float
    memory_percent: float


class ContainerDetails(ContainerSummary):
    """Detailed container information."""

    networks: list[str] = Field(default_factory=list)
    volumes: list[str] = Field(default_factory=list)
    environment: list[str] = Field(default_factory=list)  # Sanitized
    stats: Optional[ContainerStats] = None


class ContainerLogsResponse(BaseModel):
    """Container logs response."""

    container_id: str
    container_name: str
    logs: str
    lines: int


# ============================================================================
# Endpoints
# ============================================================================


def _check_feature_enabled() -> None:
    """Check if the infrastructure feature is enabled."""
    if not is_feature_enabled("infrastructure_enabled"):
        raise HTTPException(
            status_code=404,
            detail="Infrastructure module is not enabled",
        )


def _validate_container_id(container_id: str) -> str:
    """Validate container ID format to prevent injection attacks.

    Args:
        container_id: Container ID or name to validate

    Returns:
        The validated container ID

    Raises:
        HTTPException: If the container ID format is invalid
    """
    if not CONTAINER_ID_PATTERN.match(container_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid container ID format",
        )
    return container_id


@router.get("/status", response_model=InfrastructureStatus)
async def get_infrastructure_status() -> InfrastructureStatus:
    """Get infrastructure module status.

    Returns feature flag status and Docker daemon availability.
    This endpoint is public (no auth required) for status checks.
    """
    enabled = is_feature_enabled("infrastructure_enabled")
    docker_available = DockerService.is_available()
    docker_version = DockerService.get_version() if docker_available else None

    return InfrastructureStatus(
        enabled=enabled,
        docker_available=docker_available,
        docker_version=docker_version,
    )


@router.get("/stacks", response_model=StackListResponse)
async def list_stacks(
    user: CurrentUser = Depends(require_super_admin),
) -> StackListResponse:
    """List Docker Compose stacks.

    Groups containers by their compose project label and shows status.
    Requires super_admin access.
    """
    _check_feature_enabled()

    stacks = DockerService.list_stacks()

    return StackListResponse(
        stacks=[DockerStack(**s) for s in stacks],
        count=len(stacks),
    )


@router.get("/containers", response_model=ContainerListResponse)
async def list_containers(
    stack: Optional[str] = Query(None, description="Filter by stack name"),
    status: Optional[str] = Query(None, description="Filter by status (running, exited, etc.)"),
    all: bool = Query(True, description="Include stopped containers"),
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerListResponse:
    """List all Docker containers.

    Returns summary information for all containers.
    Requires super_admin access.
    """
    _check_feature_enabled()

    # Build filters
    filters = {}
    if stack:
        filters["label"] = f"com.docker.compose.project={stack}"
    if status:
        filters["status"] = status

    containers = DockerService.list_containers(all=all, filters=filters if filters else None)

    return ContainerListResponse(
        containers=[ContainerSummary(**c) for c in containers],
        count=len(containers),
    )


@router.get("/containers/{container_id}", response_model=ContainerDetails)
async def get_container(
    container_id: str,
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerDetails:
    """Get detailed information about a specific container.

    Includes networks, volumes, sanitized environment variables, and live stats.
    Requires super_admin access.
    """
    _check_feature_enabled()
    container_id = _validate_container_id(container_id)

    container = DockerService.get_container(container_id)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container not found: {container_id}")

    # Convert stats if present
    stats = None
    if container.get("stats"):
        stats = ContainerStats(**container["stats"])

    return ContainerDetails(
        **{k: v for k, v in container.items() if k != "stats"},
        stats=stats,
    )


@router.get("/containers/{container_id}/stats", response_model=ContainerStats)
async def get_container_stats(
    container_id: str,
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerStats:
    """Get live resource statistics for a container.

    Returns CPU and memory usage. Only available for running containers.
    Requires super_admin access.
    """
    _check_feature_enabled()
    container_id = _validate_container_id(container_id)

    stats = DockerService.get_container_stats(container_id)
    if not stats:
        raise HTTPException(
            status_code=404,
            detail=f"Stats not available for container: {container_id}",
        )

    return ContainerStats(**stats)


@router.get("/containers/{container_id}/logs", response_model=ContainerLogsResponse)
async def get_container_logs(
    container_id: str,
    tail: int = Query(100, ge=1, le=10000, description="Number of lines from the end"),
    timestamps: bool = Query(True, description="Include timestamps"),
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerLogsResponse:
    """Get container logs.

    Returns the last N lines of container output. Logs are sanitized to hide
    potential secrets (JWT tokens, API keys, passwords, etc.).
    Requires super_admin access.
    """
    _check_feature_enabled()
    container_id = _validate_container_id(container_id)

    # Get container first to get name and verify it exists
    container = DockerService.get_container(container_id)
    if not container:
        raise HTTPException(status_code=404, detail=f"Container not found: {container_id}")

    logs = DockerService.get_container_logs(
        container_id,
        tail=tail,
        timestamps=timestamps,
    )
    if logs is None:
        raise HTTPException(
            status_code=404,
            detail=f"Could not retrieve logs for container: {container_id}",
        )

    # Count actual lines
    line_count = len(logs.strip().split("\n")) if logs.strip() else 0

    return ContainerLogsResponse(
        container_id=container["id"],
        container_name=container["name"],
        logs=logs,
        lines=line_count,
    )
