"""Kaniko-backed runtime image builder.

Ties together:
  * :class:`K8sClient.submit_kaniko_build` — submits the Job
  * ``compute_builds`` DB table — persistent build log/history
  * ``compute_runtimes.status`` — runtime transitions
    (``building`` → ``ready`` / ``failed``)

Callers use :meth:`KanikoBuilder.build_runtime` to kick off a build and
:meth:`KanikoBuilder.refresh_build` to reconcile an in-flight build's
status from the cluster. Those two methods are the whole surface area.

Ported from CribPOC's ``start_build`` / ``get_build_status`` /
``get_build_logs`` in ``app/app.py`` lines 738-826.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional
from uuid import UUID

import httpx

from core.compute import names
from core.compute.admin_repository import ComputeAdminRepository
from core.compute.config import ComputeSettings, get_compute_settings
from core.compute.k8s_client import K8sClient
from core.compute.metrics import record_build
from models.compute import (
    ComputeBuild,
    ComputeBuildStatus,
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
)

logger = logging.getLogger(__name__)


# Map Kaniko job status strings returned by K8sClient to our DB enum.
_JOB_STATUS_TO_BUILD: dict[str, ComputeBuildStatus] = {
    "pending": ComputeBuildStatus.PENDING,
    "building": ComputeBuildStatus.BUILDING,
    "complete": ComputeBuildStatus.COMPLETE,
    "failed": ComputeBuildStatus.FAILED,
}

# Same Secret the build Job mounts at /kaniko/.docker (k8s_client job spec).
_REGISTRY_DOCKERCFG_SECRET = "forgejo-registry-dockercfg"

_MANIFEST_ACCEPT = ", ".join([
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
])


class KanikoBuilder:
    """Admin-facing service for building workspace runtime images."""

    def __init__(
        self,
        repository: ComputeAdminRepository,
        k8s: K8sClient,
        settings: Optional[ComputeSettings] = None,
    ) -> None:
        self._repo = repository
        self._k8s = k8s
        self._settings = settings or get_compute_settings()

    # ------------------------------------------------------------------
    # Build submission
    # ------------------------------------------------------------------

    async def build_runtime(
        self,
        runtime: Runtime,
        dockerfile: str,
        *,
        started_by: Optional[UUID],
        note: Optional[str] = None,
    ) -> ComputeBuild:
        """Submit a Kaniko Job to (re)build ``runtime``'s image.

        Each build gets its own unique image tag (``v{N}-{shortid}``) so that
        older versions remain pullable. The Kaniko Job pushes two tags: the
        version tag and ``latest`` (for backwards compatibility with any
        consumers still pulling by slug). On successful build completion
        ``active_version_id`` is updated to this build.
        """
        # Reserve the next version number up-front so we can bake it into the tag.
        with self._repo._get_cursor() as cursor:  # noqa: SLF001
            cursor.execute(
                """
                SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version
                FROM compute_builds
                WHERE runtime_id = %s
                """,
                (str(runtime.id),),
            )
            next_version = int(cursor.fetchone()["next_version"])

        image_tag = f"v{next_version}"
        build_destination = names.runtime_image(
            runtime.slug,
            self._settings.build_registry,
            tag=image_tag,
        )
        # Also push `latest` so existing workspace specs pinned to :latest
        # still resolve to the freshly built image.
        build_destinations = [
            build_destination,
            names.runtime_image(runtime.slug, self._settings.build_registry),
        ]

        job_name = await self._k8s.submit_kaniko_build(
            runtime_slug=runtime.slug,
            dockerfile=dockerfile,
            build_destination=build_destination,
            additional_destinations=build_destinations[1:],
        )

        build = self._repo.create_build(
            runtime_id=runtime.id,
            kaniko_job_name=job_name,
            status=ComputeBuildStatus.BUILDING,
            started_by=started_by,
            version_number=next_version,
            image_tag=image_tag,
            dockerfile=dockerfile,
            note=note,
        )
        self._repo.update_runtime(
            runtime.id, status=ComputeRuntimeStatus.BUILDING,
        )
        self._repo.log_audit(
            action="runtime.build",
            actor_id=started_by,
            runtime_id=runtime.id,
            details={
                "build_id": str(build.id),
                "job": job_name,
                "version": next_version,
                "tag": image_tag,
            },
        )
        return build

    async def build_imported_runtime(
        self,
        *,
        slug: str,
        name: str,
        description: Optional[str],
        source_image: str,
        app_port: int,
        started_by: Optional[UUID],
    ) -> tuple[Runtime, ComputeBuild]:
        """Create a runtime by wrapping an existing public image.

        Kaniko just does a `FROM <source_image>\\n` build to re-tag the image
        into our in-cluster registry. Equivalent to CribPOC's
        ``/runtimes/import`` route.
        """
        image_ref = names.runtime_image(slug, self._settings.image_registry)
        # Persist the synthesized Dockerfile on the runtime so imported
        # containers support the same edit-and-rebuild flow as
        # Dockerfile-built ones (WS spec bff58c60).
        dockerfile = f"FROM {source_image}\n"
        runtime = self._repo.create_runtime(
            slug=slug,
            name=name,
            description=description,
            image=image_ref,
            app_port=app_port,
            source_type=ComputeRuntimeSourceType.IMPORTED,
            source_image=source_image,
            dockerfile=dockerfile,
            status=ComputeRuntimeStatus.BUILDING,
            owner_id=started_by,
        )
        build = await self.build_runtime(
            runtime, dockerfile, started_by=started_by,
        )
        return runtime, build

    async def build_dockerfile_runtime(
        self,
        *,
        slug: str,
        name: str,
        description: Optional[str],
        dockerfile: str,
        app_port: int,
        started_by: Optional[UUID],
    ) -> tuple[Runtime, ComputeBuild]:
        """Create a runtime from a user-supplied Dockerfile."""
        image_ref = names.runtime_image(slug, self._settings.image_registry)
        runtime = self._repo.create_runtime(
            slug=slug,
            name=name,
            description=description,
            image=image_ref,
            app_port=app_port,
            source_type=ComputeRuntimeSourceType.DOCKERFILE,
            source_image=None,
            dockerfile=dockerfile,
            status=ComputeRuntimeStatus.BUILDING,
            owner_id=started_by,
        )
        build = await self.build_runtime(
            runtime, dockerfile, started_by=started_by,
        )
        return runtime, build

    async def fork_runtime(
        self,
        source: Runtime,
        *,
        slug: str,
        name: str,
        description: Optional[str],
        app_port: Optional[int] = None,
        started_by: Optional[UUID],
    ) -> tuple[Runtime, ComputeBuild]:
        """Create a new runtime seeded from ``source``'s Dockerfile.

        The fork copies the source's current Dockerfile (falling back to a
        ``FROM <source image>`` wrapper when none is stored — e.g. imported
        images that predate the Dockerfile backfill), its app port, and its
        supported runtime types, then builds v1 of the copy. The fork is an
        independent runtime from that point on: edits and rebuilds never
        touch the source.
        """
        dockerfile = self._repo.get_runtime_dockerfile(source.id)
        if not dockerfile:
            base = source.source_image or source.image
            if not base:
                raise ValueError(
                    "Source runtime has no Dockerfile or image to fork from"
                )
            dockerfile = f"FROM {base}\n"
        image_ref = names.runtime_image(slug, self._settings.image_registry)
        runtime = self._repo.create_runtime(
            slug=slug,
            name=name,
            description=description,
            image=image_ref,
            app_port=app_port if app_port is not None else source.app_port,
            source_type=ComputeRuntimeSourceType.DOCKERFILE,
            source_image=None,
            dockerfile=dockerfile,
            status=ComputeRuntimeStatus.BUILDING,
            owner_id=started_by,
            supported_types=source.supported_types,
        )
        build = await self.build_runtime(
            runtime, dockerfile, started_by=started_by,
            note=f"Forked from {source.name}",
        )
        return runtime, build

    # ------------------------------------------------------------------
    # Build status reconciliation
    # ------------------------------------------------------------------

    async def refresh_build(self, build_id: UUID) -> Optional[ComputeBuild]:
        """Reconcile a build's DB row with the Kaniko Job's state in-cluster.

        Fetches the latest Kaniko status; on terminal states also captures
        the last ~200 lines of pod logs and flips the runtime's status to
        ``ready`` / ``failed``.
        """
        build = self._repo.get_build(build_id)
        if build is None:
            return None

        # Short-circuit if already terminal.
        if build.status in (ComputeBuildStatus.COMPLETE, ComputeBuildStatus.FAILED):
            return build

        runtime = self._repo.get_runtime(build.runtime_id)
        if runtime is None:
            logger.warning(
                "refresh_build: runtime %s gone; marking build failed",
                build.runtime_id,
            )
            return self._repo.update_build(
                build_id, status=ComputeBuildStatus.FAILED, finished_now=True,
                logs="Runtime was deleted before build completed.",
            )

        job_state = await self._k8s.read_kaniko_build_status(runtime.slug)
        new_status = _JOB_STATUS_TO_BUILD.get(job_state)

        # "unknown": the Job is gone — usually TTL-cleaned after finishing
        # while nobody was polling. The pushed image is the ground truth, so
        # ask the registry before declaring anything. Either way the RUNTIME
        # must leave `building` too, or the Container is stuck forever.
        if new_status is None:
            pushed = False
            try:
                pushed = await self._image_tag_pushed(runtime, build)
            except Exception as e:
                logger.warning(
                    "Registry check for %s:%s failed (assuming not pushed): %s",
                    runtime.slug, build.image_tag, e,
                )
            if pushed:
                updated = self._repo.update_build(
                    build_id, status=ComputeBuildStatus.COMPLETE,
                    finished_now=True,
                    logs=("Kaniko job was cleaned up before its completion "
                          "was observed, but the built image exists in the "
                          "registry — recorded as complete."),
                )
                self._repo.update_runtime(
                    runtime.id, status=ComputeRuntimeStatus.READY,
                )
                try:
                    self._repo.set_active_version(runtime.id, build_id)
                except Exception as e:
                    logger.warning(
                        "Could not set active version after recovered build %s: %s",
                        build_id, e,
                    )
                return updated
            updated = self._repo.update_build(
                build_id, status=ComputeBuildStatus.FAILED, finished_now=True,
                logs=("Kaniko job could not be found in the cluster and its "
                      "image was never pushed to the registry."),
            )
            self._repo.update_runtime(
                runtime.id, status=ComputeRuntimeStatus.FAILED,
            )
            return updated

        if new_status == build.status:
            # Still in-flight; no DB change.
            return build

        # Terminal transition: capture logs + flip runtime status.
        if new_status in (ComputeBuildStatus.COMPLETE, ComputeBuildStatus.FAILED):
            try:
                logs = await self._k8s.read_kaniko_logs(runtime.slug, tail_lines=200)
            except Exception as e:
                logs = f"Failed to fetch build logs: {e}"
            updated = self._repo.update_build(
                build_id, status=new_status, logs=logs, finished_now=True,
            )
            self._repo.update_runtime(
                runtime.id,
                status=(
                    ComputeRuntimeStatus.READY
                    if new_status == ComputeBuildStatus.COMPLETE
                    else ComputeRuntimeStatus.FAILED
                ),
            )
            # On success, promote this build to the active version so newly
            # launched workspaces pick up the freshly built image.
            if new_status == ComputeBuildStatus.COMPLETE:
                try:
                    self._repo.set_active_version(runtime.id, build_id)
                except Exception as e:
                    logger.warning(
                        "Could not set active version after build %s: %s",
                        build_id, e,
                    )
            # Prometheus: build outcome + duration
            duration: float | None = None
            try:
                if updated and updated.finished_at and updated.started_at:
                    duration = (
                        updated.finished_at - updated.started_at
                    ).total_seconds()
            except Exception:
                duration = None
            record_build(
                status="complete" if new_status == ComputeBuildStatus.COMPLETE
                       else "failed",
                duration_seconds=duration,
            )
            return updated

        # Non-terminal status change (e.g. pending → building).
        return self._repo.update_build(build_id, status=new_status)

    async def fetch_live_logs(self, runtime_slug: str) -> str:
        """Return the Kaniko pod's current tail without mutating DB state."""
        return await self._k8s.read_kaniko_logs(runtime_slug, tail_lines=200)

    # ------------------------------------------------------------------
    # Registry ground truth
    # ------------------------------------------------------------------

    async def _image_tag_pushed(self, runtime: Runtime, build: ComputeBuild) -> bool:
        """Does the registry hold the image this build was pushing?

        Used when the Kaniko Job has vanished: Kaniko pushes as its last
        act, so a present manifest means the build finished successfully.
        Auth comes from the same dockercfg Secret the build Job mounts.
        """
        if not build.image_tag:
            return False
        ref = names.runtime_image(
            runtime.slug, self._settings.build_registry, tag=build.image_tag,
        )
        host, _, remainder = ref.partition("/")
        repo_path, _, tag = remainder.rpartition(":")
        headers = {"Accept": _MANIFEST_ACCEPT}
        try:
            data = await self._k8s.read_secret_data(
                self._settings.build_namespace, _REGISTRY_DOCKERCFG_SECRET,
            )
            cfg = data.get("config.json") or data.get(".dockerconfigjson")
            if cfg:
                auths = json.loads(cfg).get("auths", {})
                entry = auths.get(host) or next(iter(auths.values()), None)
                if entry and entry.get("auth"):
                    headers["Authorization"] = f"Basic {entry['auth']}"
        except Exception as e:
            logger.warning("Could not load registry creds: %s", e)

        async with httpx.AsyncClient(timeout=10) as client:
            for scheme in ("https", "http"):
                url = f"{scheme}://{host}/v2/{repo_path}/manifests/{tag}"
                try:
                    resp = await client.head(url, headers=headers)
                except httpx.HTTPError:
                    continue
                if resp.status_code == 200:
                    return True
                if resp.status_code in (401, 403, 404):
                    return False
        return False


# ---------------------------------------------------------------------------
# Background reconciliation — builds must resolve even when nobody polls.
# The Job TTL (900s) can erase a finished Job before any client asks; the
# sweep refreshes every in-flight build well inside that window.
# ---------------------------------------------------------------------------

_reconciler_task: Optional[asyncio.Task] = None


async def reconcile_unfinished_builds(builder: KanikoBuilder) -> int:
    """One sweep: refresh every pending/building row. Returns count swept."""
    builds = builder._repo.list_unfinished_builds()  # noqa: SLF001
    for b in builds:
        try:
            await builder.refresh_build(b.id)
        except Exception:
            logger.exception("Build reconcile failed for %s", b.id)
    return len(builds)


def start_build_reconciler(
    builder: KanikoBuilder, interval_seconds: float = 60.0,
) -> None:
    """Start the periodic build sweep (idempotent per process)."""
    global _reconciler_task
    if _reconciler_task is not None and not _reconciler_task.done():
        return

    async def _loop() -> None:
        while True:
            try:
                await reconcile_unfinished_builds(builder)
            except Exception:
                logger.exception("Build reconcile sweep failed")
            await asyncio.sleep(interval_seconds)

    _reconciler_task = asyncio.get_event_loop().create_task(_loop())


__all__ = [
    "KanikoBuilder",
    "reconcile_unfinished_builds",
    "start_build_reconciler",
]
