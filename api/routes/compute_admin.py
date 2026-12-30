"""Admin-only Compute module routes.

User-facing workspace operations live in ``api/routes/workspaces.py``.
This file backs the **Compute** page in the user dropdown: runtime
catalog management, Kaniko builds, package bundles, templates,
cluster capacity, and a PyPI version-lookup proxy used by the package
bundle builder UI.

Permission model:
  * All endpoints require ``compute`` module reader access.
  * Mutating endpoints require ``compute`` module contributor access.
  * super_admin always allowed.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Optional
from uuid import UUID

import httpx
import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri
from core.compute.config import get_compute_settings
from core.compute.k8s_client import get_k8s_client
from core.compute.kaniko_builder import KanikoBuilder
from core.compute.names import generate_workspace_slug, is_valid_slug
from core.compute.admin_repository import ComputeAdminRepository
from core.permissions import has_access
from models.auth import AccessLevel, CurrentUser
from models.compute import (
    ClusterMetrics,
    ComputeBuild,
    ComputeRuntimeStatus,
    DockerfileUpdateRequest,
    NodeInfo,
    PackageBundle,
    PackageBundleCreate,
    PackageBundleUpdate,
    PyPiLookupResponse,
    Runtime,
    RuntimeBuildRequest,
    RuntimeForkRequest,
    RuntimeImportRequest,
    RuntimeUpdate,
    StorageContainer,
    StorageContainerSummary,
    StorageContainersResponse,
    Template,
    TemplateCreate,
    TemplateUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/compute", tags=["Compute Admin"])


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------

_repository: Optional[ComputeAdminRepository] = None


def get_repository() -> ComputeAdminRepository:
    global _repository
    if _repository is None:
        uri = get_app_db_uri()
        if not uri:
            raise HTTPException(status_code=500, detail="Application database not configured")
        _repository = ComputeAdminRepository(uri)
    return _repository


def get_kaniko_builder() -> KanikoBuilder:
    return KanikoBuilder(
        repository=get_repository(),
        k8s=get_k8s_client(),
        settings=get_compute_settings(),
    )


def require_compute_enabled() -> None:
    from core.config_repository import ConfigRepository

    uri = get_app_db_uri()
    if not uri:
        raise HTTPException(status_code=500, detail="Application database not configured")
    flag = ConfigRepository(uri).get_flag("compute_admin_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(status_code=404, detail="Compute admin feature is not enabled")


def _can(user: CurrentUser, level: AccessLevel) -> bool:
    return has_access(user, "compute", level)


def _require_read(user: CurrentUser) -> None:
    if not _can(user, AccessLevel.READER):
        raise HTTPException(status_code=403, detail="Compute read access required")


def _require_write(user: CurrentUser) -> None:
    if not _can(user, AccessLevel.CONTRIBUTOR):
        raise HTTPException(status_code=403, detail="Compute contributor access required")


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@router.get("/health")
def compute_admin_health():
    from core.config_repository import ConfigRepository

    uri = get_app_db_uri()
    db_ok = False
    feature_enabled = False
    if uri:
        db_ok = get_repository().health_check()
        try:
            flag = ConfigRepository(uri).get_flag("compute_admin_enabled")
            feature_enabled = bool(flag and flag.enabled)
        except Exception:
            pass
    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


@router.get("/lake-keys/owner-applications")
def list_owner_key_applications(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Applications that still read the lake with their owner's key instead of
    one limited to the tables in their foundry.yaml (CAT-384)."""
    _require_read(user)
    applications = get_repository().list_owner_key_applications()
    return {"applications": applications, "total": len(applications)}


# ---------------------------------------------------------------------------
# Runtimes
# ---------------------------------------------------------------------------


@router.get("/runtimes", response_model=list[Runtime])
def list_runtimes(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_read(user)
    return get_repository().list_runtimes()


@router.post("/runtimes/import", response_model=Runtime, status_code=202)
async def import_runtime(
    payload: RuntimeImportRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Create a runtime by wrapping an existing image via Kaniko."""
    _require_write(user)
    slug = payload.slug or generate_workspace_slug()
    if not is_valid_slug(slug):
        raise HTTPException(status_code=400, detail=f"Invalid slug '{slug}'")
    builder = get_kaniko_builder()
    runtime, _build = await builder.build_imported_runtime(
        slug=slug,
        name=payload.name,
        description=payload.description,
        source_image=payload.source_image,
        app_port=payload.app_port,
        started_by=user.id,
    )
    return runtime


@router.post("/runtimes/build", response_model=Runtime, status_code=202)
async def build_runtime_from_dockerfile(
    payload: RuntimeBuildRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Build a runtime from a user-supplied Dockerfile via Kaniko."""
    _require_write(user)
    slug = payload.slug or generate_workspace_slug()
    if not is_valid_slug(slug):
        raise HTTPException(status_code=400, detail=f"Invalid slug '{slug}'")
    builder = get_kaniko_builder()
    runtime, _build = await builder.build_dockerfile_runtime(
        slug=slug,
        name=payload.name,
        description=payload.description,
        dockerfile=payload.dockerfile,
        app_port=payload.app_port,
        started_by=user.id,
    )
    return runtime


@router.post("/runtimes/{runtime_id}/fork", response_model=Runtime, status_code=202)
async def fork_runtime(
    runtime_id: UUID,
    payload: RuntimeForkRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Fork an existing runtime into a new one and build it.

    The fork starts from the source's current Dockerfile (or a
    ``FROM <source image>`` wrapper when none is stored) and copies its app
    port and supported types; name/description/slug come from the payload.
    Works on builtins too — forking is the supported way to customize one.
    """
    _require_write(user)
    repo = get_repository()
    source = repo.get_runtime(runtime_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    slug = payload.slug or generate_workspace_slug()
    if not is_valid_slug(slug):
        raise HTTPException(status_code=400, detail=f"Invalid slug '{slug}'")
    builder = get_kaniko_builder()
    try:
        runtime, _build = await builder.fork_runtime(
            source,
            slug=slug,
            name=payload.name,
            description=(payload.description
                         if payload.description is not None
                         else source.description),
            app_port=payload.app_port,
            started_by=user.id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except psycopg2.errors.UniqueViolation as e:
        raise HTTPException(
            status_code=409,
            detail=f"A container with slug '{slug}' already exists",
        ) from e
    return runtime


@router.patch("/runtimes/{runtime_id}", response_model=Runtime)
def update_runtime(
    runtime_id: UUID,
    payload: RuntimeUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    repo = get_repository()
    current = repo.get_runtime(runtime_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    if current.source_type.value == "builtin" and payload.status is None:
        # Allow status toggles on builtins but not rename/port edits: the
        # DB seed owns those and re-running migrations could stomp changes.
        if any(x is not None for x in (payload.name, payload.description, payload.app_port)):
            raise HTTPException(
                status_code=400,
                detail="Cannot modify builtin runtime fields (only status)",
            )
    updated = repo.update_runtime(
        runtime_id,
        name=payload.name,
        description=payload.description,
        app_port=payload.app_port,
        status=payload.status,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    return updated


@router.delete("/runtimes/{runtime_id}", status_code=204)
def delete_runtime(
    runtime_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    if runtime.source_type.value == "builtin":
        raise HTTPException(
            status_code=400, detail="Builtin runtimes cannot be deleted"
        )
    try:
        ok = repo.delete_runtime(runtime_id)
    except Exception as e:
        # Most commonly a FK from workspaces/templates.
        raise HTTPException(
            status_code=409,
            detail=f"Runtime is in use: {e}",
        ) from e
    if not ok:
        raise HTTPException(status_code=404, detail="Runtime not found")


# ---------------------------------------------------------------------------
# Builds (status + logs)
# ---------------------------------------------------------------------------


@router.get("/runtimes/{runtime_id}/builds", response_model=list[ComputeBuild])
def list_builds(
    runtime_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_read(user)
    return get_repository().list_builds_for_runtime(runtime_id, limit=limit)


@router.get("/runtimes/{runtime_id}/builds/latest", response_model=ComputeBuild)
async def latest_build(
    runtime_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Return the most recent build, opportunistically refreshed from k8s."""
    _require_read(user)
    repo = get_repository()
    latest = repo.get_latest_build_for_runtime(runtime_id)
    if latest is None:
        raise HTTPException(status_code=404, detail="No builds for this runtime")
    try:
        refreshed = await get_kaniko_builder().refresh_build(latest.id)
        if refreshed is not None:
            return refreshed
    except Exception as e:
        logger.warning("Could not refresh build status: %s", e)
    return latest


# ---------------------------------------------------------------------------
# Versions & Dockerfile editing
# ---------------------------------------------------------------------------


@router.get("/runtimes/{runtime_id}/versions", response_model=list[ComputeBuild])
def list_runtime_versions(
    runtime_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """List every build of a runtime, newest version first.

    Each entry includes ``version_number``, ``image_tag``, ``status``, and a
    ``is_active`` flag marking which version the runtime currently launches.
    """
    _require_read(user)
    return get_repository().list_versions_for_runtime(runtime_id, limit=limit)


@router.post(
    "/runtimes/{runtime_id}/versions/{build_id}/activate",
    response_model=Runtime,
)
def activate_runtime_version(
    runtime_id: UUID,
    build_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Point the runtime at a past version's image.

    Updates ``active_version_id`` and rewrites ``runtime.image`` to the
    version's tag so subsequently provisioned workspaces pull that exact
    image. Running workspaces are unaffected.
    """
    _require_write(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    build = repo.get_build(build_id)
    if build is None or build.runtime_id != runtime.id:
        raise HTTPException(status_code=404, detail="Version not found for this runtime")
    if build.status.value != "complete":
        raise HTTPException(
            status_code=400,
            detail=f"Cannot activate a build in status '{build.status.value}' (must be 'complete').",
        )
    if build.deprecated_at is not None:
        raise HTTPException(
            status_code=400,
            detail=f"Version v{build.version_number} is deprecated. Restore it before activating.",
        )
    updated = repo.set_active_version(runtime_id, build_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    repo.log_audit(
        action="runtime.activate_version",
        actor_id=user.id,
        runtime_id=runtime_id,
        details={"build_id": str(build_id), "version": build.version_number},
    )
    return updated


@router.post(
    "/runtimes/{runtime_id}/versions/{build_id}/deprecate",
    response_model=ComputeBuild,
)
def deprecate_runtime_version(
    runtime_id: UUID,
    build_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Soft-deprecate a version: it can no longer be activated or pinned by
    new workspaces. Existing workspaces running it are unaffected. The active
    version cannot be deprecated — activate another version first."""
    _require_write(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    build = repo.get_build(build_id)
    if build is None or build.runtime_id != runtime.id:
        raise HTTPException(status_code=404, detail="Version not found for this runtime")
    if runtime.active_version_id == build.id:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Version v{build.version_number} is the active version. "
                "Activate another version before deprecating this one."
            ),
        )
    updated = repo.set_version_deprecation(build_id, deprecated=True, actor_id=user.id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Version not found")
    repo.log_audit(
        action="runtime.deprecate_version",
        actor_id=user.id,
        runtime_id=runtime_id,
        details={"build_id": str(build_id), "version": build.version_number},
    )
    return updated


@router.post(
    "/runtimes/{runtime_id}/versions/{build_id}/restore",
    response_model=ComputeBuild,
)
def restore_runtime_version(
    runtime_id: UUID,
    build_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Lift a version's deprecation so it can be activated and pinned again."""
    _require_write(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    build = repo.get_build(build_id)
    if build is None or build.runtime_id != runtime.id:
        raise HTTPException(status_code=404, detail="Version not found for this runtime")
    updated = repo.set_version_deprecation(build_id, deprecated=False)
    if updated is None:
        raise HTTPException(status_code=404, detail="Version not found")
    repo.log_audit(
        action="runtime.restore_version",
        actor_id=user.id,
        runtime_id=runtime_id,
        details={"build_id": str(build_id), "version": build.version_number},
    )
    return updated


@router.post(
    "/runtimes/{runtime_id}/versions/{build_id}/rebuild",
    response_model=ComputeBuild,
    status_code=202,
)
async def rebuild_runtime_version(
    runtime_id: UUID,
    build_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Start a new build using an older version's Dockerfile.

    The source Dockerfile is whatever that build was compiled with (persisted
    on ``compute_builds.dockerfile``). A brand-new build row and version
    number are created.
    """
    _require_write(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    source = repo.get_build(build_id)
    if source is None or source.runtime_id != runtime.id:
        raise HTTPException(status_code=404, detail="Version not found for this runtime")
    if not source.dockerfile and not runtime.source_image:
        raise HTTPException(
            status_code=400,
            detail="This version has no saved Dockerfile; cannot rebuild.",
        )
    dockerfile = source.dockerfile or f"FROM {runtime.source_image}\n"
    return await get_kaniko_builder().build_runtime(
        runtime,
        dockerfile,
        started_by=user.id,
        note=f"Rebuild of v{source.version_number}",
    )


@router.get("/runtimes/{runtime_id}/dockerfile")
def get_runtime_dockerfile(
    runtime_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Return the current Dockerfile stored on the runtime (may be empty)."""
    _require_read(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    return {"dockerfile": repo.get_runtime_dockerfile(runtime_id) or ""}


@router.put("/runtimes/{runtime_id}/dockerfile", response_model=Runtime)
async def update_runtime_dockerfile_endpoint(
    runtime_id: UUID,
    payload: DockerfileUpdateRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Save a new Dockerfile for a runtime and optionally trigger a build."""
    _require_write(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")

    # Save the edited Dockerfile even when the caller opts out of building —
    # that way the next explicit build picks it up.
    updated = repo.update_runtime_dockerfile(runtime_id, payload.dockerfile)
    if updated is None:
        raise HTTPException(status_code=404, detail="Runtime not found")

    if payload.rebuild:
        await get_kaniko_builder().build_runtime(
            updated,
            payload.dockerfile,
            started_by=user.id,
            note=payload.note,
        )
        updated = repo.get_runtime(runtime_id)
        assert updated is not None
    return updated


@router.get("/runtimes/{runtime_id}/logs")
async def runtime_build_logs(
    runtime_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Return the latest Kaniko build's persisted or live logs."""
    _require_read(user)
    repo = get_repository()
    runtime = repo.get_runtime(runtime_id)
    if runtime is None:
        raise HTTPException(status_code=404, detail="Runtime not found")
    latest = repo.get_latest_build_for_runtime(runtime_id)
    if latest is None:
        return {"status": "unknown", "logs": "No builds yet."}

    # If the build already finished we have logs persisted; otherwise fetch
    # a fresh tail from the pod.
    if latest.finished_at is not None and latest.logs:
        return {"status": latest.status.value, "logs": latest.logs}
    try:
        live = await get_kaniko_builder().fetch_live_logs(runtime.slug)
    except Exception as e:
        live = f"Failed to fetch logs: {e}"
    return {"status": latest.status.value, "logs": live}


# ---------------------------------------------------------------------------
# Package bundles
# ---------------------------------------------------------------------------


@router.get("/packages", response_model=list[PackageBundle])
def list_packages(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_read(user)
    return get_repository().list_packages()


@router.post("/packages", response_model=PackageBundle, status_code=201)
def create_package(
    payload: PackageBundleCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    return get_repository().create_package(
        name=payload.name,
        description=payload.description,
        requirements=payload.requirements,
        owner_id=user.id,
    )


@router.get("/packages/{package_id}", response_model=PackageBundle)
def get_package(
    package_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_read(user)
    pkg = get_repository().get_package(package_id)
    if pkg is None:
        raise HTTPException(status_code=404, detail="Package not found")
    return pkg


@router.patch("/packages/{package_id}", response_model=PackageBundle)
def update_package(
    package_id: UUID,
    payload: PackageBundleUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    updated = get_repository().update_package(
        package_id,
        name=payload.name,
        description=payload.description,
        requirements=payload.requirements,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Package not found")
    return updated


@router.post("/packages/{package_id}/duplicate", response_model=PackageBundle, status_code=201)
def duplicate_package(
    package_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    duplicate = get_repository().duplicate_package(package_id, owner_id=user.id)
    if duplicate is None:
        raise HTTPException(status_code=404, detail="Package not found")
    return duplicate


@router.delete("/packages/{package_id}", status_code=204)
def delete_package(
    package_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    if not get_repository().delete_package(package_id):
        raise HTTPException(status_code=404, detail="Package not found")


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


@router.get("/templates", response_model=list[Template])
def list_templates(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_read(user)
    return get_repository().list_templates()


@router.post("/templates", response_model=Template, status_code=201)
def create_template(
    payload: TemplateCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    repo = get_repository()
    if repo.get_runtime(payload.runtime_id) is None:
        raise HTTPException(status_code=400, detail="runtime_id does not exist")
    return repo.create_template(
        name=payload.name,
        description=payload.description,
        runtime_id=payload.runtime_id,
        package_id=payload.package_id,
        cpus=payload.cpus,
        memory_mb=payload.memory_mb,
        storage_gb=payload.storage_gb,
        owner_id=user.id,
    )


@router.patch("/templates/{template_id}", response_model=Template)
def update_template(
    template_id: UUID,
    payload: TemplateUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    updated = get_repository().update_template(
        template_id,
        name=payload.name,
        description=payload.description,
        runtime_id=payload.runtime_id,
        package_id=payload.package_id,
        cpus=payload.cpus,
        memory_mb=payload.memory_mb,
        storage_gb=payload.storage_gb,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return updated


@router.delete("/templates/{template_id}", status_code=204)
def delete_template(
    template_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_write(user)
    if not get_repository().delete_template(template_id):
        raise HTTPException(status_code=404, detail="Template not found")


# ---------------------------------------------------------------------------
# Cluster metrics
# ---------------------------------------------------------------------------


@router.get("/cluster", response_model=ClusterMetrics)
async def cluster_metrics(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    _require_read(user)
    raw = await get_k8s_client().cluster_metrics()
    return ClusterMetrics(
        nodes=[NodeInfo(**n) for n in raw.get("nodes", [])],
        nodes_ready=raw.get("nodes_ready", 0),
        nodes_total=raw.get("nodes_total", 0),
        total_cpu_cores=raw.get("total_cpu_cores", 0.0),
        used_cpu_cores=raw.get("used_cpu_cores", 0.0),
        total_memory_gib=raw.get("total_memory_gib", 0.0),
        used_memory_gib=raw.get("used_memory_gib", 0.0),
        total_pods=raw.get("total_pods", 0),
        workspace_pods=raw.get("workspace_pods", 0),
    )


# ---------------------------------------------------------------------------
# Storage containers (workspace PVCs + backing PVs)
# ---------------------------------------------------------------------------


def _parse_k8s_storage_quantity(raw: Any) -> int:
    """Parse a Kubernetes storage quantity (``5Gi``, ``500Mi``, ``1Ti``) to bytes.

    Supports SI (k/M/G/T/P/E) and binary (Ki/Mi/Gi/Ti/Pi/Ei) suffixes, plus
    plain numeric strings. Returns 0 on unparsable input so we never fail
    the whole storage endpoint over a malformed PVC.
    """
    if raw is None:
        return 0
    s = str(raw).strip()
    if not s:
        return 0
    # Binary units first (case-sensitive): Ki, Mi, Gi, Ti, Pi, Ei
    bin_units = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3,
                 "Ti": 1024**4, "Pi": 1024**5, "Ei": 1024**6}
    for suffix, mult in bin_units.items():
        if s.endswith(suffix):
            try:
                return int(float(s[: -len(suffix)]) * mult)
            except ValueError:
                return 0
    si_units = {"k": 1_000, "M": 1_000_000, "G": 1_000_000_000,
                "T": 1_000_000_000_000, "P": 10**15, "E": 10**18}
    for suffix, mult in si_units.items():
        if s.endswith(suffix):
            try:
                return int(float(s[: -len(suffix)]) * mult)
            except ValueError:
                return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


async def _measure_workspace_usage(namespace: str, slug: str) -> tuple[Optional[int], Optional[int]]:
    """Return ``(used_bytes, available_bytes)`` for a running workspace's PVC.

    Uses ``df -k /home/workspace`` inside the pod. Returns ``(None, None)``
    if the pod isn't running or ``df`` can't parse. Short-circuits fast —
    the exec call has its own internal timeout via ``list_workspace_pods``.
    """
    try:
        raw = await get_k8s_client().exec_in_workspace(
            namespace, slug,
            ["sh", "-c", "df -k /home/workspace 2>/dev/null | tail -n1"],
        )
    except Exception:
        return None, None
    parts = raw.strip().split()
    # df -k output: Filesystem 1K-blocks Used Available Use% Mounted
    if len(parts) < 5:
        return None, None
    try:
        used_kb = int(parts[2])
        avail_kb = int(parts[3])
    except (ValueError, IndexError):
        return None, None
    return used_kb * 1024, avail_kb * 1024


@router.get("/storage/containers", response_model=StorageContainersResponse)
async def list_storage_containers(
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Return every workspace PVC in the cluster with its usage and owner.

    Composition:
      1. List all PVCs labeled ``managed-by=catalyst-compute`` (cluster-wide).
      2. Join against the ``compute_workspaces`` DB rows by slug.
      3. For each PVC bound to a *running* workspace, exec ``df`` in parallel
         to get actual usage. Stopped/errored workspaces report requested
         size only (pod isn't up to measure live).
      4. Fetch the backing PV for capacity + phase.
    """
    _require_read(user)

    k8s = get_k8s_client()
    repo = get_repository()

    # 1) All managed PVCs.
    try:
        pvcs = await k8s.list_workspace_pvcs()
    except Exception as e:
        logger.exception("list_workspace_pvcs failed")
        raise HTTPException(status_code=502, detail=f"Cluster query failed: {e}")

    # 2) Workspace rows keyed by slug (one DB hit, including terminated so
    #    we can flag orphan PVCs whose row was hard-deleted or terminated).
    workspaces_by_slug: dict[str, Any] = {}
    try:
        all_ws = repo.list_workspaces_for_user(
            user.id, is_super_admin=True, include_terminated=True,
        )
        for w in all_ws:
            workspaces_by_slug[w.slug] = w
    except Exception as e:
        logger.warning("storage/containers: DB workspace lookup failed: %s", e)

    # 3) Pre-compute which PVCs we'll measure live so we can fire the execs
    # in parallel and bound the total wall-clock time.
    containers: list[StorageContainer] = []
    usage_tasks: list[tuple[int, str, str]] = []  # (index, namespace, slug)

    for i, pvc in enumerate(pvcs):
        meta = pvc.metadata
        name = meta.name
        namespace = meta.namespace
        labels = meta.labels or {}
        slug = labels.get("catalyst.io/workspace-slug")
        # Requested size from the PVC spec.
        requested = 0
        try:
            requests = pvc.spec.resources.requests or {}
            requested = _parse_k8s_storage_quantity(requests.get("storage"))
        except Exception:
            pass
        pv_name = pvc.spec.volume_name
        # 4) Backing PV (only if bound).
        pv_capacity = None
        pv_phase = None
        if pv_name:
            try:
                pv = await k8s.read_persistent_volume(pv_name)
                if pv is not None:
                    cap = (pv.spec.capacity or {}).get("storage")
                    pv_capacity = _parse_k8s_storage_quantity(cap) or None
                    pv_phase = getattr(pv.status, "phase", None)
            except Exception as e:
                logger.debug("read_pv(%s): %s", pv_name, e)

        ws = workspaces_by_slug.get(slug) if slug else None
        orphan = ws is None or ws.status.value == "terminated"

        container = StorageContainer(
            pvc_name=name,
            namespace=namespace,
            storage_class=pvc.spec.storage_class_name,
            workspace_id=(ws.id if ws else None),
            workspace_slug=slug,
            workspace_name=(ws.name if ws else None),
            workspace_status=(ws.status.value if ws else None),
            runtime_slug=(ws.runtime_slug if ws else None),
            pvc_phase=getattr(pvc.status, "phase", "Unknown") or "Unknown",
            pv_name=pv_name,
            pv_capacity_bytes=pv_capacity,
            pv_phase=pv_phase,
            requested_bytes=requested,
            orphan=orphan,
            created_at=getattr(meta, "creation_timestamp", None),
        )
        containers.append(container)
        # Queue a live df measurement only for running workspaces.
        if ws is not None and ws.status.value == "ready" and slug:
            usage_tasks.append((i, namespace, slug))

    # Fire df calls concurrently with a hard overall deadline.
    async def _one(i: int, ns: str, slug: str):
        used, avail = await _measure_workspace_usage(ns, slug)
        return i, used, avail

    if usage_tasks:
        try:
            results = await asyncio.wait_for(
                asyncio.gather(*[_one(*t) for t in usage_tasks], return_exceptions=True),
                timeout=10.0,
            )
        except asyncio.TimeoutError:
            results = []
        for r in results:
            if isinstance(r, Exception) or not isinstance(r, tuple):
                continue
            idx, used, avail = r
            if used is not None:
                containers[idx].used_bytes = used
                containers[idx].available_bytes = avail
                containers[idx].usage_source = "df"
                req = containers[idx].requested_bytes
                if req > 0:
                    containers[idx].utilization_percent = round(
                        (used / req) * 100, 1
                    )
            else:
                containers[idx].usage_source = "unavailable"

    # 5) Summary rollups.
    summary = StorageContainerSummary(total_pvs=len(containers))
    for c in containers:
        summary.total_requested_bytes += c.requested_bytes
        if c.used_bytes is not None:
            summary.total_used_bytes += c.used_bytes
            summary.measured_usage_containers += 1
        if c.orphan:
            summary.orphan_count += 1
            summary.orphan_requested_bytes += c.requested_bytes
        elif c.workspace_status in ("ready", "starting", "provisioning", "pending"):
            summary.running_count += 1
            summary.running_requested_bytes += c.requested_bytes
        elif c.workspace_status in ("stopped", "stopping"):
            summary.stopped_count += 1
            summary.stopped_requested_bytes += c.requested_bytes
        elif c.workspace_status == "error":
            summary.errored_count += 1
            summary.errored_requested_bytes += c.requested_bytes

    # Sort: running first (biggest usage), then stopped, errored, orphan.
    status_rank = {
        "ready": 0, "starting": 1, "provisioning": 1, "pending": 1,
        "stopping": 2, "stopped": 2,
        "error": 3,
    }
    containers.sort(
        key=lambda c: (
            1 if c.orphan else 0,
            status_rank.get(c.workspace_status or "", 9),
            -(c.requested_bytes or 0),
        )
    )

    return StorageContainersResponse(summary=summary, containers=containers)


# ---------------------------------------------------------------------------
# PyPI proxy — used by the package bundle UI to look up available versions
# ---------------------------------------------------------------------------

_PRERELEASE_RE = re.compile(r"(a|b|rc|dev|alpha|beta)\d*")


@router.get("/pypi/{package_name}", response_model=PyPiLookupResponse)
async def lookup_pypi(
    package_name: str,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_compute_enabled),
):
    """Proxy pypi.org so the admin UI doesn't need to call out from the browser."""
    _require_read(user)
    # Basic guard: PyPI package names are restricted to [A-Za-z0-9._-].
    if not re.match(r"^[A-Za-z0-9._-]+$", package_name):
        raise HTTPException(status_code=400, detail="Invalid package name")
    url = f"https://pypi.org/pypi/{package_name}/json"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"PyPI unreachable: {e}") from e
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="Package not found on PyPI")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"PyPI returned {resp.status_code}")
    data = resp.json()
    latest = data["info"]["version"]
    all_versions = list(data.get("releases", {}).keys())
    stable = [v for v in all_versions if not _PRERELEASE_RE.search(v)]
    versions = stable[-20:][::-1]
    if latest not in versions:
        versions.insert(0, latest)
    return PyPiLookupResponse(
        name=data["info"]["name"],
        latest=latest,
        versions=versions,
    )


# Silence unused imports used only for re-export.
_ = ComputeRuntimeStatus
