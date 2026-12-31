"""An application reads an existing Secret by name (CAT-327)."""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from core.compute import names
from core.compute.config import get_compute_settings
from core.compute.k8s_client import ContainerResources, WorkspacePodSpec, build_env_sources
from core.compute.provisioner import WorkspaceProvisioner
from core.compute.secret_refs import SecretNameError, check_secret_names, check_secret_type
from models.compute import WorkspaceCreate
from services.compute.runtime_settings import RuntimeSettingsUpdate, _guard
from models.compute import RuntimeType, WorkspaceStatus

ROOT = Path(__file__).resolve().parents[2]


def platform_secrets() -> list[str]:
    s = get_compute_settings()
    return [s.tls_secret_name, s.apps_tls_secret_name, s.registry_pull_secret,
            names.workspace_token_secret_name("abc"), names.workspace_envvars_secret_name("abc")]


@pytest.mark.parametrize("name", platform_secrets())
def test_a_platform_secret_cannot_be_referenced(name):
    with pytest.raises(SecretNameError, match="belongs to the platform"):
        check_secret_names([name])
    with pytest.raises(ValidationError):
        WorkspaceCreate(name="a", type="application", secret_names=[name])
    with pytest.raises(ValidationError):
        RuntimeSettingsUpdate(secret_names=[name])


@pytest.mark.parametrize("bad", ["", "Upper", "a/b", "-a", "a..b", "a\n", "x" * 254, "postgresql://u:p@h/d"])
def test_a_value_that_is_not_a_name_is_refused_and_not_repeated(bad):
    with pytest.raises(SecretNameError) as e:
        check_secret_names([bad])
    assert len(bad) < 3 or bad not in str(e.value)


def test_names_are_kept_in_order_without_duplicates_and_bounded():
    assert check_secret_names(["notes-db", "mail.smtp"]) == ["notes-db", "mail.smtp"]
    with pytest.raises(SecretNameError, match="twice"):
        check_secret_names(["a", "a"])
    with pytest.raises(SecretNameError, match="at most 10"):
        check_secret_names([f"s{i}" for i in range(11)])


@pytest.mark.parametrize("secret_type,ok", [
    (None, True), ("Opaque", True), ("servicebinding.io/postgresql", True),
    ("kubernetes.io/tls", False), ("kubernetes.io/dockerconfigjson", False),
    ("kubernetes.io/service-account-token", False), ("helm.sh/release.v1", False)])
def test_the_type_decides_too(secret_type, ok):
    if ok:
        check_secret_type("s", secret_type)
    else:
        with pytest.raises(SecretNameError):
            check_secret_type("s", secret_type)


async def test_a_missing_secret_is_waited_for_and_a_certificate_is_refused():
    k8s = SimpleNamespace(read_secret_type=AsyncMock(side_effect=[None, "kubernetes.io/tls"]))
    p = WorkspaceProvisioner(repository=object(), k8s=k8s, settings=get_compute_settings())
    await p._check_referenced_secrets("ns", ["later"])
    with pytest.raises(SecretNameError):
        await p._check_referenced_secrets("ns", ["cert"])


def test_the_pod_waits_for_the_secret_and_it_wins_over_project_variables():
    spec = WorkspacePodSpec(
        slug="s", runtime_image="i", runtime_app_port=80, resources=ContainerResources(1.0, 512),
        env_vars={"CATALYST_API_KEY": "k"}, init_containers=[], extra_volumes=[],
        env_from_configmaps=["envvars-s"], env_from_secrets=["envvars-s", "notes-db"])
    _, sources = build_env_sources(spec)
    assert [s.secret_ref.name for s in sources if s.secret_ref] == ["envvars-s", "notes-db"]
    assert not sources[-1].secret_ref.optional      # Kubernetes holds the container back


def test_create_and_start_both_check_and_mount_the_references():
    for fn in (WorkspaceProvisioner.create_workspace, WorkspaceProvisioner.start_workspace):
        src = inspect.getsource(fn)
        assert "env_from_secrets=[*secret_names, *cfg.secret_names]" in src
        assert src.index("_check_referenced_secrets") < src.index("create_workspace_workload(")
        assert "labels=names.namespace_labels(labels, " in src


def test_only_an_application_namespace_accepts_credentials():
    key = "isotope.splittingatom.io/accept-credentials"
    base = names.runtime_labels("s", runtime_id="1")
    assert names.namespace_labels(base, "application") == {**base, key: "true"}
    for other in ("development", "model"):
        assert key not in names.namespace_labels(base, other)
    assert key not in base


def _ws(rtype):
    return SimpleNamespace(type=rtype, status=WorkspaceStatus.READY, locked=False, id=uuid4())


def test_settings_clear_the_list_and_refuse_other_types():
    body = RuntimeSettingsUpdate(secret_names=[])
    assert body.changes() == {"secret_names": []}
    _guard(_ws(RuntimeType.APPLICATION), body)
    with pytest.raises(HTTPException) as e:
        _guard(_ws(RuntimeType.DEVELOPMENT), body)
    assert e.value.status_code == 409


def test_fresh_install_and_migration_add_the_same_column():
    for path in ("init/18-compute-schema.sql", "migrations/add_app_secret_names.sql"):
        sql = (ROOT / "docker/supabase" / path).read_text()
        assert re.search(r"secret_names TEXT\[\] NOT NULL DEFAULT '\{\}'", sql), path
