"""Run-from-repo apps: panel process config through resolve_config.

The New Workload dialog's "Run from repo" source forwards app_command /
app_port / app_health_path (config_source='panel'). Precedence is
foundry.yaml → panel → container default.
"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

import core.compute.provisioner as provisioner_mod
from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner
from models.compute import (
    ComputeRuntimeSourceType,
    ComputeRuntimeStatus,
    Runtime,
    RuntimeType,
    WorkspaceCreate,
)

PANEL_COMMAND = (
    "foundry-app-run --ensure streamlit -- "
    "streamlit run app.py --server.port 8501 --server.address 0.0.0.0 --server.headless true"
)


def _runtime(supported, app_port=8501):
    now = datetime.now(timezone.utc)
    return Runtime(
        id=uuid4(),
        slug="python-app",
        name="Python App",
        description=None,
        image="registry/workspace-python-app:latest",
        app_port=app_port,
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


def _provisioner(app_port=8501):
    return WorkspaceProvisioner(
        repository=_FakeRepo(
            _runtime([RuntimeType.DEVELOPMENT, RuntimeType.APPLICATION], app_port)
        ),
        k8s=object(),
        settings=get_compute_settings(),
    )


def _resolve(p, **kwargs):
    return p.resolve_config(
        name="test",
        description=None,
        template_id=None,
        runtime_id=uuid4(),
        runtime_type="application",
        package_id=None,
        cpus=None,
        memory_mb=None,
        storage_gb=None,
        requested_slug="ws-test",
        subdomain="myapp",
        **kwargs,
    )


def test_panel_command_and_port_win_without_foundry_yaml(monkeypatch):
    monkeypatch.setattr(provisioner_mod, "_fetch_foundry_yaml", lambda *_a, **_k: {})
    cfg = _resolve(
        _provisioner(app_port=8501),
        app_command=PANEL_COMMAND,
        app_port=8600,
        app_health_path="/_stcore/health",
    )
    assert cfg.config_source == "panel"
    assert cfg.app_command == PANEL_COMMAND
    assert cfg.app_health_path == "/_stcore/health"
    assert cfg.runtime_app_port == 8600


def test_foundry_yaml_overrides_panel(monkeypatch):
    monkeypatch.setattr(
        provisioner_mod,
        "_fetch_foundry_yaml",
        lambda *_a, **_k: {"command": "python serve.py", "port": 9000},
    )
    cfg = _resolve(_provisioner(), app_command=PANEL_COMMAND, app_port=8600)
    assert cfg.config_source == "foundry_yaml"
    assert cfg.app_command == "python serve.py"
    assert cfg.runtime_app_port == 9000


def test_no_panel_no_yaml_falls_back_to_container(monkeypatch):
    monkeypatch.setattr(provisioner_mod, "_fetch_foundry_yaml", lambda *_a, **_k: {})
    cfg = _resolve(_provisioner(app_port=8501))
    assert cfg.config_source == "container"
    assert cfg.app_command is None
    assert cfg.runtime_app_port == 8501


def test_panel_port_only_still_counts_as_panel(monkeypatch):
    monkeypatch.setattr(provisioner_mod, "_fetch_foundry_yaml", lambda *_a, **_k: {})
    cfg = _resolve(_provisioner(), app_port=8600)
    assert cfg.config_source == "panel"
    assert cfg.runtime_app_port == 8600


@pytest.mark.parametrize("bad_port", [0, -1, 65536])
def test_workspace_create_rejects_out_of_range_port(bad_port):
    with pytest.raises(ValidationError):
        WorkspaceCreate(name="x", app_port=bad_port)
