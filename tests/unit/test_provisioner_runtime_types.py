"""Foundry Runtimes T1: (type, Container) validation in resolve_config.

Covers spec 1f94d8b3 acceptance criteria ac-1 (undeclared type → 4xx naming
the mismatch) and ac-3 (application/agent → clear "not yet available", not 500).
"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
)


def _runtime(supported):
    now = datetime.now(timezone.utc)
    return Runtime(
        id=uuid4(),
        slug="jupyterlab",
        name="JupyterLab",
        description=None,
        image="registry/workspace-jupyterlab:latest",
        app_port=8888,
        supported_types=supported,
        source_type=ComputeRuntimeSourceType.BUILTIN,
        source_image=None,
        status=ComputeRuntimeStatus.READY,
        owner_id=None,
        created_at=now,
        updated_at=now,
    )


class _FakeRepo:
    def __init__(self, runtime):
        self._runtime = runtime

    def get_runtime(self, _id):
        return self._runtime

    def get_workspace_by_slug(self, _slug):
        return None


def _provisioner(supported):
    return WorkspaceProvisioner(
        repository=_FakeRepo(_runtime(supported)),
        k8s=object(),
        settings=get_compute_settings(),
    )


def _resolve(p, runtime_type, subdomain=None):
    return p.resolve_config(
        name="test",
        description=None,
        template_id=None,
        runtime_id=uuid4(),
        runtime_type=runtime_type,
        package_id=None,
        cpus=None,
        memory_mb=None,
        storage_gb=None,
        requested_slug="ws-test",
        subdomain=subdomain,
    )


def test_development_on_dev_container_ok():
    cfg = _resolve(_provisioner([RuntimeType.DEVELOPMENT]), "development")
    assert cfg.runtime_type == "development"


def test_undeclared_type_names_the_mismatch():
    # ac-1: requesting application on a development-only Container.
    p = _provisioner([RuntimeType.DEVELOPMENT])
    with pytest.raises(ValueError) as exc:
        _resolve(p, "application")
    msg = str(exc.value).lower()
    assert "does not support" in msg and "application" in msg


def test_application_only_container_rejects_development():
    # Run-from-repo runners (python-app/node-app) declare application ONLY —
    # they must not be provisionable as development Workloads.
    p = _provisioner([RuntimeType.APPLICATION])
    with pytest.raises(ValueError) as exc:
        _resolve(p, "development")
    msg = str(exc.value).lower()
    assert "does not support" in msg and "development" in msg


def test_application_on_app_container_ok():
    # v1.3: application is now live; a Container declaring it provisions (with a
    # valid subdomain). Third-party app -> config_source=container.
    p = _provisioner([RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION])
    cfg = _resolve(p, "application", subdomain="myapp")
    assert cfg.runtime_type == "application"
    assert cfg.subdomain == "myapp"
    assert cfg.config_source == "container"


def test_application_requires_subdomain():
    p = _provisioner([RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION])
    with pytest.raises(ValueError) as exc:
        _resolve(p, "application", subdomain=None)
    assert "subdomain" in str(exc.value).lower()


def test_application_rejects_reserved_subdomain():
    p = _provisioner([RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION])
    with pytest.raises(ValueError) as exc:
        _resolve(p, "application", subdomain="grafana")
    assert "reserved" in str(exc.value).lower()


def test_agent_type_resolves_on_agent_container():
    # v1.4 + spec 0caa3c5e P1: agent is live. Resolving it on an agent-capable
    # Container succeeds (no "not yet available"); without a prompt it is the
    # v1.4 persistent-protocol agent (not a batch run).
    p = _provisioner([RuntimeType.DEVELOPMENT, RuntimeType.AGENT])
    cfg = _resolve(p, "agent")
    assert cfg.runtime_type == "agent"
    assert cfg.is_batch_agent is False
