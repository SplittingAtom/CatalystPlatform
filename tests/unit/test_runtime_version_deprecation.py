"""Foundry Containers T1 (WS fa873756): per-version deprecate/restore guards.

Covers spec bff58c60 ac-3/ac-4/ac-5: the active version cannot be deprecated,
a deprecated version cannot be activated, and the provisioner refuses new
pins to deprecated versions.
"""

from datetime import datetime, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from api.routes.compute_admin import (
    activate_runtime_version,
    deprecate_runtime_version,
    restore_runtime_version,
)
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.auth import CurrentUser, PermissionMatrix
from models.compute import (
    ComputeBuild,
    ComputeBuildStatus,
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
)

NOW = datetime.now(timezone.utc)


def _admin() -> CurrentUser:
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="admin@example.com",
        display_name="Admin",
        role=None,
        groups=[],
        is_super_admin=True,
        effective_permissions=PermissionMatrix(),
        is_service_account=False,
    )


def _runtime(active_version_id=None) -> Runtime:
    return Runtime(
        id=uuid4(),
        slug="jupyterlab",
        name="JupyterLab",
        description=None,
        image="registry/workspace-jupyterlab:v3",
        app_port=8888,
        supported_types=[RuntimeType.DEVELOPMENT],
        source_type=ComputeRuntimeSourceType.DOCKERFILE,
        source_image=None,
        status=ComputeRuntimeStatus.READY,
        owner_id=None,
        active_version_id=active_version_id,
        created_at=NOW,
        updated_at=NOW,
    )


def _build(runtime_id, *, version=2, status=ComputeBuildStatus.COMPLETE,
           deprecated_at=None) -> ComputeBuild:
    return ComputeBuild(
        id=uuid4(),
        runtime_id=runtime_id,
        kaniko_job_name="build-jupyterlab",
        status=status,
        logs=None,
        started_by=None,
        started_at=NOW,
        finished_at=NOW,
        version_number=version,
        image_tag=f"v{version}",
        deprecated_at=deprecated_at,
    )


class _FakeAdminRepo:
    def __init__(self, runtime, build):
        self.runtime = runtime
        self.build = build
        self.deprecation_calls: list[tuple[UUID, bool]] = []
        self.activated: list[UUID] = []
        self.audits: list[str] = []

    def get_runtime(self, _id):
        return self.runtime

    def get_build(self, _id):
        return self.build

    def set_version_deprecation(self, build_id, *, deprecated, actor_id=None):
        self.deprecation_calls.append((build_id, deprecated))
        return self.build.model_copy(
            update={"deprecated_at": NOW if deprecated else None}
        )

    def set_active_version(self, runtime_id, build_id):
        self.activated.append(build_id)
        return self.runtime

    def log_audit(self, **kwargs):
        self.audits.append(kwargs["action"])


def _patched(repo):
    return patch("api.routes.compute_admin.get_repository", return_value=repo)


# ===========================================================================
# Endpoint guards
# ===========================================================================


def test_deprecate_active_version_rejected():
    runtime = _runtime()
    build = _build(runtime.id)
    runtime = runtime.model_copy(update={"active_version_id": build.id})
    repo = _FakeAdminRepo(runtime, build)
    with _patched(repo):
        with pytest.raises(HTTPException) as exc:
            deprecate_runtime_version(runtime.id, build.id, user=_admin(), _=None)
    assert exc.value.status_code == 400
    assert "active" in exc.value.detail.lower()
    assert repo.deprecation_calls == []


def test_deprecate_inactive_version_succeeds_and_audits():
    runtime = _runtime(active_version_id=uuid4())
    build = _build(runtime.id)
    repo = _FakeAdminRepo(runtime, build)
    with _patched(repo):
        result = deprecate_runtime_version(runtime.id, build.id, user=_admin(), _=None)
    assert result.deprecated_at is not None
    assert repo.deprecation_calls == [(build.id, True)]
    assert repo.audits == ["runtime.deprecate_version"]


def test_restore_clears_deprecation_and_audits():
    runtime = _runtime(active_version_id=uuid4())
    build = _build(runtime.id, deprecated_at=NOW)
    repo = _FakeAdminRepo(runtime, build)
    with _patched(repo):
        result = restore_runtime_version(runtime.id, build.id, user=_admin(), _=None)
    assert result.deprecated_at is None
    assert repo.deprecation_calls == [(build.id, False)]
    assert repo.audits == ["runtime.restore_version"]


def test_activate_deprecated_version_rejected():
    runtime = _runtime(active_version_id=uuid4())
    build = _build(runtime.id, deprecated_at=NOW)
    repo = _FakeAdminRepo(runtime, build)
    with _patched(repo):
        with pytest.raises(HTTPException) as exc:
            activate_runtime_version(runtime.id, build.id, user=_admin(), _=None)
    assert exc.value.status_code == 400
    assert "deprecated" in exc.value.detail.lower()
    assert repo.activated == []


def test_activate_restored_version_succeeds():
    runtime = _runtime(active_version_id=uuid4())
    build = _build(runtime.id, deprecated_at=None)
    repo = _FakeAdminRepo(runtime, build)
    with _patched(repo):
        activate_runtime_version(runtime.id, build.id, user=_admin(), _=None)
    assert repo.activated == [build.id]


def test_deprecate_wrong_runtime_404():
    runtime = _runtime(active_version_id=uuid4())
    foreign_build = _build(uuid4())  # belongs to another runtime
    repo = _FakeAdminRepo(runtime, foreign_build)
    with _patched(repo):
        with pytest.raises(HTTPException) as exc:
            deprecate_runtime_version(runtime.id, foreign_build.id, user=_admin(), _=None)
    assert exc.value.status_code == 404


# ===========================================================================
# Provisioner: deprecated pins refused
# ===========================================================================


class _FakeProvisionerRepo:
    def __init__(self, runtime, build):
        self._runtime = runtime
        self._build = build

    def get_runtime(self, _id):
        return self._runtime

    def get_build(self, _id):
        return self._build

    def get_workspace_by_slug(self, _slug):
        return None


def _resolve_with_pin(build):
    runtime = _runtime()
    provisioner = WorkspaceProvisioner(
        repository=_FakeProvisionerRepo(runtime, build),
        k8s=object(),
        settings=get_compute_settings(),
    )
    return provisioner.resolve_config(
        name="test",
        description=None,
        template_id=None,
        runtime_id=runtime.id,
        runtime_type="development",
        package_id=None,
        cpus=None,
        memory_mb=None,
        storage_gb=None,
        requested_slug="ws-test",
        runtime_version_id=build.id,
    )


def test_provisioner_refuses_deprecated_pin():
    build = _build(uuid4(), deprecated_at=NOW)

    # The fake repo returns this build regardless of runtime; align ids so the
    # ownership check passes and the deprecation guard is what fires.
    def run():
        runtime = _runtime()
        build_owned = build.model_copy(update={"runtime_id": runtime.id})
        provisioner = WorkspaceProvisioner(
            repository=_FakeProvisionerRepo(runtime, build_owned),
            k8s=object(),
            settings=get_compute_settings(),
        )
        return provisioner.resolve_config(
            name="test", description=None, template_id=None,
            runtime_id=runtime.id, runtime_type="development",
            package_id=None, cpus=None, memory_mb=None, storage_gb=None,
            requested_slug="ws-test", runtime_version_id=build_owned.id,
        )

    with pytest.raises(ValueError) as exc:
        run()
    assert "deprecated" in str(exc.value).lower()


def test_provisioner_accepts_non_deprecated_pin():
    runtime = _runtime()
    build = _build(runtime.id)
    provisioner = WorkspaceProvisioner(
        repository=_FakeProvisionerRepo(runtime, build),
        k8s=object(),
        settings=get_compute_settings(),
    )
    cfg = provisioner.resolve_config(
        name="test", description=None, template_id=None,
        runtime_id=runtime.id, runtime_type="development",
        package_id=None, cpus=None, memory_mb=None, storage_gb=None,
        requested_slug="ws-test", runtime_version_id=build.id,
    )
    assert cfg.runtime_version_id == build.id
    assert cfg.runtime_image.endswith(f":{build.image_tag}")
