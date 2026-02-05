"""Infrastructure management API endpoints.

Provides access to Docker containers, stacks, and resource metrics.
Phase 1: Read-only monitoring (listing, stats, logs)
Phase 2: Container control operations (start, stop, restart)
"""

import json
import logging
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from api.middleware.permissions import require_super_admin
from api.middleware.rate_limit import get_rate_limiter
from api.services.docker_service import DockerService, PROTECTED_CONTAINERS
from config.settings import is_feature_enabled
from core.infra_audit_repository import get_infra_audit_repository
from models.auth import CurrentUser

logger = logging.getLogger(__name__)

# Rate limiter for container control operations (stricter than default)
# 10 requests per minute, 60 per hour
_control_rate_limiter = get_rate_limiter(
    requests_per_minute=10,
    requests_per_hour=60,
)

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
# Phase 2: Container Control Response Models
# ============================================================================


class ContainerActionResponse(BaseModel):
    """Response for container control actions."""

    success: bool
    container_id: str
    container_name: str
    action: str  # "started", "stopped", "restarted"
    message: str
    previous_state: Optional[str] = None
    current_state: Optional[str] = None


class ContainerActionResult(BaseModel):
    """Result for a single container in stack operations."""

    container_id: str
    container_name: str
    success: bool
    action: str
    message: str
    previous_state: Optional[str] = None
    current_state: Optional[str] = None


class StackActionResponse(BaseModel):
    """Response for stack control actions."""

    success: bool
    stack_name: str
    action: str
    results: list[ContainerActionResult]
    message: str


class ProtectedContainersResponse(BaseModel):
    """List of protected containers."""

    containers: list[str]
    count: int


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


# ============================================================================
# Phase 2: Container Control Endpoints
# ============================================================================


def _check_control_rate_limit(user: CurrentUser) -> None:
    """Check rate limit for container control operations.

    Args:
        user: Authenticated user

    Raises:
        HTTPException: If rate limit exceeded
    """
    key = f"infra_control:user:{user.id}"
    is_allowed, retry_after = _control_rate_limiter.is_allowed(key)
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail={
                "message": "Rate limit exceeded for infrastructure control operations. Please slow down.",
                "retry_after": retry_after,
            },
            headers={"Retry-After": str(retry_after)},
        )


def _get_request_metadata(request: Request) -> tuple[Optional[str], Optional[str]]:
    """Extract client IP and user agent from request.

    Args:
        request: FastAPI request

    Returns:
        Tuple of (ip_address, user_agent)
    """
    # Get IP address (check X-Forwarded-For for reverse proxy)
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        ip_address = forwarded_for.split(",")[0].strip()
    elif request.client:
        ip_address = request.client.host
    else:
        ip_address = None

    user_agent = request.headers.get("User-Agent")
    return ip_address, user_agent


@router.get("/protected-containers", response_model=ProtectedContainersResponse)
async def get_protected_containers(
    user: CurrentUser = Depends(require_super_admin),
) -> ProtectedContainersResponse:
    """Get list of protected containers.

    Protected containers cannot be controlled via the UI.
    Requires super_admin access.
    """
    _check_feature_enabled()

    return ProtectedContainersResponse(
        containers=list(PROTECTED_CONTAINERS),
        count=len(PROTECTED_CONTAINERS),
    )


@router.post("/containers/{container_id}/start", response_model=ContainerActionResponse)
async def start_container(
    container_id: str,
    request: Request,
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerActionResponse:
    """Start a stopped container.

    Requires super_admin access. Protected containers cannot be started.
    Rate limited: 10 requests/minute, 60/hour per user.
    """
    _check_feature_enabled()
    container_id = _validate_container_id(container_id)
    _check_control_rate_limit(user)

    ip_address, user_agent = _get_request_metadata(request)
    audit_repo = get_infra_audit_repository()

    success, message, info = DockerService.start_container(container_id)

    # Log the action
    audit_repo.log_container_action(
        action_type="container_started",
        user_id=str(user.id),
        container_id=info.get("container_id") if info else container_id,
        container_name=info.get("container_name") if info else None,
        success=success,
        error_message=message if not success else None,
        ip_address=ip_address,
        user_agent=user_agent,
        details=info,
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return ContainerActionResponse(
        success=True,
        container_id=info["container_id"],
        container_name=info["container_name"],
        action="started",
        message=message,
        previous_state=info.get("previous_state"),
        current_state=info.get("current_state"),
    )


@router.post("/containers/{container_id}/stop", response_model=ContainerActionResponse)
async def stop_container(
    container_id: str,
    request: Request,
    timeout: int = Query(10, ge=1, le=120, description="Seconds to wait for graceful shutdown"),
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerActionResponse:
    """Stop a running container.

    After timeout seconds, Docker sends SIGKILL.
    Requires super_admin access. Protected containers cannot be stopped.
    Rate limited: 10 requests/minute, 60/hour per user.
    """
    _check_feature_enabled()
    container_id = _validate_container_id(container_id)
    _check_control_rate_limit(user)

    ip_address, user_agent = _get_request_metadata(request)
    audit_repo = get_infra_audit_repository()

    success, message, info = DockerService.stop_container(container_id, timeout=timeout)

    # Log the action
    audit_repo.log_container_action(
        action_type="container_stopped",
        user_id=str(user.id),
        container_id=info.get("container_id") if info else container_id,
        container_name=info.get("container_name") if info else None,
        success=success,
        error_message=message if not success else None,
        ip_address=ip_address,
        user_agent=user_agent,
        details={**(info or {}), "timeout": timeout},
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return ContainerActionResponse(
        success=True,
        container_id=info["container_id"],
        container_name=info["container_name"],
        action="stopped",
        message=message,
        previous_state=info.get("previous_state"),
        current_state=info.get("current_state"),
    )


@router.post("/containers/{container_id}/restart", response_model=ContainerActionResponse)
async def restart_container(
    container_id: str,
    request: Request,
    timeout: int = Query(10, ge=1, le=120, description="Seconds to wait for graceful shutdown"),
    user: CurrentUser = Depends(require_super_admin),
) -> ContainerActionResponse:
    """Restart a container.

    Requires super_admin access. Protected containers cannot be restarted.
    Rate limited: 10 requests/minute, 60/hour per user.
    """
    _check_feature_enabled()
    container_id = _validate_container_id(container_id)
    _check_control_rate_limit(user)

    ip_address, user_agent = _get_request_metadata(request)
    audit_repo = get_infra_audit_repository()

    success, message, info = DockerService.restart_container(container_id, timeout=timeout)

    # Log the action
    audit_repo.log_container_action(
        action_type="container_restarted",
        user_id=str(user.id),
        container_id=info.get("container_id") if info else container_id,
        container_name=info.get("container_name") if info else None,
        success=success,
        error_message=message if not success else None,
        ip_address=ip_address,
        user_agent=user_agent,
        details={**(info or {}), "timeout": timeout},
    )

    if not success:
        raise HTTPException(status_code=400, detail=message)

    return ContainerActionResponse(
        success=True,
        container_id=info["container_id"],
        container_name=info["container_name"],
        action="restarted",
        message=message,
        previous_state=info.get("previous_state"),
        current_state=info.get("current_state"),
    )


@router.post("/stacks/{stack_name}/restart", response_model=StackActionResponse)
async def restart_stack(
    stack_name: str,
    request: Request,
    timeout: int = Query(30, ge=1, le=300, description="Seconds to wait per container"),
    user: CurrentUser = Depends(require_super_admin),
) -> StackActionResponse:
    """Restart all containers in a stack sequentially.

    Containers are restarted one at a time for safety.
    Requires super_admin access. Protected containers are skipped.
    Rate limited: 10 requests/minute, 60/hour per user.
    """
    _check_feature_enabled()

    # Validate stack name format (same as container ID)
    if not CONTAINER_ID_PATTERN.match(stack_name):
        raise HTTPException(status_code=400, detail="Invalid stack name format")

    _check_control_rate_limit(user)

    ip_address, user_agent = _get_request_metadata(request)
    audit_repo = get_infra_audit_repository()

    all_success, results, summary = DockerService.restart_stack(stack_name, timeout=timeout)

    # Log the stack action
    audit_repo.log_stack_action(
        action_type="stack_restarted",
        user_id=str(user.id),
        stack_name=stack_name,
        success=all_success,
        error_message=summary if not all_success else None,
        ip_address=ip_address,
        user_agent=user_agent,
        details={
            "timeout": timeout,
            "results": results,
        },
    )

    return StackActionResponse(
        success=all_success,
        stack_name=stack_name,
        action="restarted",
        results=[ContainerActionResult(**r) for r in results],
        message=summary,
    )
