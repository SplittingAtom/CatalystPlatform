"""Admin-surface DB operations for the Compute module.

Extends :class:`ComputeRepository` with CRUD for the *shared* resources —
runtimes, package bundles, git repos, templates, and Kaniko builds.
Workspace-scoped operations (create/start/stop/delete a workspace,
per-workspace GBAC grants) remain in :mod:`core.compute.repository`.

The split keeps the workspace-facing user flow (main-nav Workspaces tab)
decoupled from the admin-only surface (Compute page in the user dropdown)
and keeps both files comfortably under the 800-line guideline.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional
from uuid import UUID

from core.compute.repository import (
    ComputeRepository,
    _row_to_build,
    _row_to_git_repo,
    _row_to_package,
    _row_to_template,
)
from models.compute import (
    ComputeBuild,
    ComputeBuildStatus,
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    GitRepo,
    PackageBundle,
    PackageRequirement,
    Runtime,
    Template,
)

logger = logging.getLogger(__name__)


class ComputeAdminRepository(ComputeRepository):
    """Admin CRUD for the shared compute catalogs (runtimes/packages/...).

    Inherits all workspace + read-only methods from ``ComputeRepository``
    so a single instance is enough for admin-side routes. The inheritance
    relationship is intentional: admins also need the read accessors
    (``get_runtime``, ``list_runtimes``, etc.) that live in the parent.
    """

    # =====================================================================
    # Runtimes
    # =====================================================================

    def create_runtime(
        self,
        *,
        slug: str,
        name: str,
        description: Optional[str],
        image: str,
        app_port: int,
        source_type: ComputeRuntimeSourceType,
        source_image: Optional[str],
        dockerfile: Optional[str],
        status: ComputeRuntimeStatus,
        owner_id: Optional[UUID],
    ) -> Runtime:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compute_runtimes
                    (slug, name, description, image, app_port,
                     source_type, source_image, dockerfile, status, owner_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    slug, name, description, image, app_port,
                    source_type.value,
                    source_image, dockerfile, status.value,
                    str(owner_id) if owner_id else None,
                ),
            )
            runtime_id = cursor.fetchone()["id"]
        runtime = self.get_runtime(runtime_id)
        assert runtime is not None
        return runtime

    def update_runtime(
        self,
        runtime_id: UUID,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        app_port: Optional[int] = None,
        status: Optional[ComputeRuntimeStatus] = None,
        image: Optional[str] = None,
    ) -> Optional[Runtime]:
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = %s"); params.append(name)
        if description is not None:
            sets.append("description = %s"); params.append(description)
        if app_port is not None:
            sets.append("app_port = %s"); params.append(app_port)
        if status is not None:
            sets.append("status = %s"); params.append(status.value)
        if image is not None:
            sets.append("image = %s"); params.append(image)
        if not sets:
            return self.get_runtime(runtime_id)
        params.append(str(runtime_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_runtimes SET {', '.join(sets)} WHERE id = %s",
                params,
            )
        return self.get_runtime(runtime_id)

    def delete_runtime(self, runtime_id: UUID) -> bool:
        """Delete a runtime. Returns True if a row was deleted.

        Fails with a FK error if any workspace or template still references
        the runtime — callers should surface that as a 409.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_runtimes WHERE id = %s",
                (str(runtime_id),),
            )
            return cursor.rowcount > 0

    # =====================================================================
    # Package bundles
    # =====================================================================

    def list_packages(self) -> list[PackageBundle]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT p.*, u.display_name AS owner_name
                FROM compute_packages p
                LEFT JOIN public.users u ON u.id = p.owner_id
                ORDER BY p.name
                """
            )
            return [_row_to_package(r) for r in cursor.fetchall()]

    def create_package(
        self,
        *,
        name: str,
        description: Optional[str],
        requirements: list[PackageRequirement],
        owner_id: Optional[UUID],
    ) -> PackageBundle:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compute_packages (name, description, requirements, owner_id)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (
                    name, description,
                    json.dumps([r.model_dump(exclude_none=True) for r in requirements]),
                    str(owner_id) if owner_id else None,
                ),
            )
            package_id = cursor.fetchone()["id"]
        pkg = self.get_package(package_id)
        assert pkg is not None
        return pkg

    def update_package(
        self,
        package_id: UUID,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        requirements: Optional[list[PackageRequirement]] = None,
    ) -> Optional[PackageBundle]:
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = %s"); params.append(name)
        if description is not None:
            sets.append("description = %s"); params.append(description)
        if requirements is not None:
            sets.append("requirements = %s")
            params.append(
                json.dumps([r.model_dump(exclude_none=True) for r in requirements])
            )
        if not sets:
            return self.get_package(package_id)
        params.append(str(package_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_packages SET {', '.join(sets)} WHERE id = %s",
                params,
            )
        return self.get_package(package_id)

    def duplicate_package(
        self, package_id: UUID, owner_id: Optional[UUID]
    ) -> Optional[PackageBundle]:
        source = self.get_package(package_id)
        if source is None:
            return None
        return self.create_package(
            name=f"{source.name} (copy)",
            description=source.description,
            requirements=source.requirements,
            owner_id=owner_id,
        )

    def delete_package(self, package_id: UUID) -> bool:
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_packages WHERE id = %s",
                (str(package_id),),
            )
            return cursor.rowcount > 0

    # =====================================================================
    # Git repos
    # =====================================================================

    def list_git_repos(self) -> list[GitRepo]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT g.*, u.display_name AS owner_name
                FROM compute_git_repos g
                LEFT JOIN public.users u ON u.id = g.owner_id
                ORDER BY g.name
                """
            )
            return [_row_to_git_repo(r) for r in cursor.fetchall()]

    def create_git_repo(
        self,
        *,
        name: str,
        url: str,
        branch: str,
        credentials_secret_ref: Optional[str],
        owner_id: Optional[UUID],
    ) -> GitRepo:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compute_git_repos
                    (name, url, branch, credentials_secret_ref, owner_id)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    name, url, branch, credentials_secret_ref,
                    str(owner_id) if owner_id else None,
                ),
            )
            repo_id = cursor.fetchone()["id"]
        repo = self.get_git_repo(repo_id)
        assert repo is not None
        return repo

    def update_git_repo(
        self,
        repo_id: UUID,
        *,
        name: Optional[str] = None,
        url: Optional[str] = None,
        branch: Optional[str] = None,
        credentials_secret_ref: Optional[str] = None,
    ) -> Optional[GitRepo]:
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = %s"); params.append(name)
        if url is not None:
            sets.append("url = %s"); params.append(url)
        if branch is not None:
            sets.append("branch = %s"); params.append(branch)
        if credentials_secret_ref is not None:
            sets.append("credentials_secret_ref = %s")
            params.append(credentials_secret_ref)
        if not sets:
            return self.get_git_repo(repo_id)
        params.append(str(repo_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_git_repos SET {', '.join(sets)} WHERE id = %s",
                params,
            )
        return self.get_git_repo(repo_id)

    def delete_git_repo(self, repo_id: UUID) -> bool:
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_git_repos WHERE id = %s",
                (str(repo_id),),
            )
            return cursor.rowcount > 0

    # =====================================================================
    # Templates
    # =====================================================================

    def list_templates(self) -> list[Template]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT t.*,
                       r.name AS runtime_name,
                       p.name AS package_name,
                       g.name AS git_repo_name,
                       u.display_name AS owner_name
                FROM compute_templates t
                LEFT JOIN compute_runtimes r   ON r.id = t.runtime_id
                LEFT JOIN compute_packages p   ON p.id = t.package_id
                LEFT JOIN compute_git_repos g  ON g.id = t.git_repo_id
                LEFT JOIN public.users u       ON u.id = t.owner_id
                ORDER BY t.name
                """
            )
            return [_row_to_template(r) for r in cursor.fetchall()]

    def create_template(
        self,
        *,
        name: str,
        description: Optional[str],
        runtime_id: UUID,
        package_id: Optional[UUID],
        git_repo_id: Optional[UUID],
        cpus: float,
        memory_mb: int,
        storage_gb: int,
        owner_id: Optional[UUID],
    ) -> Template:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO compute_templates
                    (name, description, runtime_id, package_id, git_repo_id,
                     cpus, memory_mb, storage_gb, owner_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    name, description,
                    str(runtime_id),
                    str(package_id) if package_id else None,
                    str(git_repo_id) if git_repo_id else None,
                    cpus, memory_mb, storage_gb,
                    str(owner_id) if owner_id else None,
                ),
            )
            template_id = cursor.fetchone()["id"]
        tmpl = self.get_template(template_id)
        assert tmpl is not None
        return tmpl

    def update_template(
        self,
        template_id: UUID,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        runtime_id: Optional[UUID] = None,
        package_id: Optional[UUID] = None,
        git_repo_id: Optional[UUID] = None,
        cpus: Optional[float] = None,
        memory_mb: Optional[int] = None,
        storage_gb: Optional[int] = None,
    ) -> Optional[Template]:
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = %s"); params.append(name)
        if description is not None:
            sets.append("description = %s"); params.append(description)
        if runtime_id is not None:
            sets.append("runtime_id = %s"); params.append(str(runtime_id))
        if package_id is not None:
            sets.append("package_id = %s"); params.append(str(package_id))
        if git_repo_id is not None:
            sets.append("git_repo_id = %s"); params.append(str(git_repo_id))
        if cpus is not None:
            sets.append("cpus = %s"); params.append(cpus)
        if memory_mb is not None:
            sets.append("memory_mb = %s"); params.append(memory_mb)
        if storage_gb is not None:
            sets.append("storage_gb = %s"); params.append(storage_gb)
        if not sets:
            return self.get_template(template_id)
        params.append(str(template_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_templates SET {', '.join(sets)} WHERE id = %s",
                params,
            )
        return self.get_template(template_id)

    def delete_template(self, template_id: UUID) -> bool:
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM compute_templates WHERE id = %s",
                (str(template_id),),
            )
            return cursor.rowcount > 0

    # =====================================================================
    # Builds (Kaniko job tracking)
    # =====================================================================

    def create_build(
        self,
        *,
        runtime_id: UUID,
        kaniko_job_name: str,
        status: ComputeBuildStatus,
        started_by: Optional[UUID],
        version_number: Optional[int] = None,
        image_tag: Optional[str] = None,
        dockerfile: Optional[str] = None,
        note: Optional[str] = None,
    ) -> ComputeBuild:
        with self._get_cursor() as cursor:
            # If the caller didn't specify a version number, compute one
            # atomically as ``max(existing) + 1`` for this runtime.
            if version_number is None:
                cursor.execute(
                    """
                    SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version
                    FROM compute_builds
                    WHERE runtime_id = %s
                    """,
                    (str(runtime_id),),
                )
                version_number = int(cursor.fetchone()["next_version"])

            cursor.execute(
                """
                INSERT INTO compute_builds
                    (runtime_id, kaniko_job_name, status, started_by,
                     version_number, image_tag, dockerfile, note)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    str(runtime_id), kaniko_job_name, status.value,
                    str(started_by) if started_by else None,
                    version_number, image_tag, dockerfile, note,
                ),
            )
            return _row_to_build(cursor.fetchone())

    def set_active_version(
        self, runtime_id: UUID, build_id: Optional[UUID]
    ) -> Optional[Runtime]:
        """Point ``runtime.active_version_id`` at ``build_id`` and sync
        ``runtime.image`` to that build's tagged image.

        Pass ``build_id=None`` to unset (runtime falls back to whatever
        ``image`` column currently holds).
        """
        with self._get_cursor() as cursor:
            if build_id is None:
                cursor.execute(
                    """
                    UPDATE compute_runtimes
                    SET active_version_id = NULL
                    WHERE id = %s
                    """,
                    (str(runtime_id),),
                )
                return self.get_runtime(runtime_id)

            # Compose the new runtime.image from the build's tag so that
            # newly-launched workspaces pull the pinned version.
            cursor.execute(
                """
                UPDATE compute_runtimes r
                SET active_version_id = b.id,
                    image = regexp_replace(r.image, ':[^:/]+$', '') || ':' || b.image_tag
                FROM compute_builds b
                WHERE r.id = %s AND b.id = %s AND b.runtime_id = r.id
                """,
                (str(runtime_id), str(build_id)),
            )
        return self.get_runtime(runtime_id)

    def update_runtime_dockerfile(
        self, runtime_id: UUID, dockerfile: str
    ) -> Optional[Runtime]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "UPDATE compute_runtimes SET dockerfile = %s WHERE id = %s",
                (dockerfile, str(runtime_id)),
            )
        return self.get_runtime(runtime_id)

    def list_versions_for_runtime(
        self, runtime_id: UUID, limit: int = 50
    ) -> list[ComputeBuild]:
        """Return builds for a runtime enriched with ``is_active`` flag."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT b.*, (b.id = r.active_version_id) AS is_active
                FROM compute_builds b
                JOIN compute_runtimes r ON r.id = b.runtime_id
                WHERE b.runtime_id = %s
                ORDER BY b.version_number DESC NULLS LAST, b.started_at DESC
                LIMIT %s
                """,
                (str(runtime_id), limit),
            )
            return [_row_to_build(row) for row in cursor.fetchall()]

    def get_runtime_dockerfile(self, runtime_id: UUID) -> Optional[str]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT dockerfile FROM compute_runtimes WHERE id = %s",
                (str(runtime_id),),
            )
            row = cursor.fetchone()
            return row["dockerfile"] if row else None

    def update_build(
        self,
        build_id: UUID,
        *,
        status: Optional[ComputeBuildStatus] = None,
        logs: Optional[str] = None,
        finished_now: bool = False,
    ) -> Optional[ComputeBuild]:
        sets: list[str] = []
        params: list[Any] = []
        if status is not None:
            sets.append("status = %s"); params.append(status.value)
        if logs is not None:
            sets.append("logs = %s"); params.append(logs)
        if finished_now:
            sets.append("finished_at = NOW()")
        if not sets:
            return self.get_build(build_id)
        params.append(str(build_id))
        with self._get_cursor() as cursor:
            cursor.execute(
                f"UPDATE compute_builds SET {', '.join(sets)} WHERE id = %s RETURNING *",
                params,
            )
            row = cursor.fetchone()
            return _row_to_build(row) if row else None

    def get_build(self, build_id: UUID) -> Optional[ComputeBuild]:
        with self._get_cursor() as cursor:
            cursor.execute(
                "SELECT * FROM compute_builds WHERE id = %s",
                (str(build_id),),
            )
            row = cursor.fetchone()
            return _row_to_build(row) if row else None

    def list_builds_for_runtime(
        self, runtime_id: UUID, limit: int = 20
    ) -> list[ComputeBuild]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM compute_builds
                WHERE runtime_id = %s
                ORDER BY started_at DESC
                LIMIT %s
                """,
                (str(runtime_id), limit),
            )
            return [_row_to_build(r) for r in cursor.fetchall()]

    def get_latest_build_for_runtime(
        self, runtime_id: UUID
    ) -> Optional[ComputeBuild]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT * FROM compute_builds
                WHERE runtime_id = %s
                ORDER BY started_at DESC
                LIMIT 1
                """,
                (str(runtime_id),),
            )
            row = cursor.fetchone()
            return _row_to_build(row) if row else None


__all__ = ["ComputeAdminRepository"]
