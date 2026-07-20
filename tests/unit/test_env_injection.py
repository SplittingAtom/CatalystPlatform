"""Spin-up/resume env-var injection assembly (WS spec 2e20b90c, tickets
9c3a49a4 + 6c04ca03): per-instance ConfigMap/Secret + system-vars-as-env,
the total-size guard, and rotation/teardown behavior."""

import dataclasses

import pytest

from core.compute import names
from core.compute.config import get_compute_settings
from core.compute.env_errors import EnvInjectionError, SecretStorageDisabledError
from core.compute.env_service import build_injected_view, env_block_size
from core.compute.k8s_client import WorkspacePodSpec, ContainerResources, build_env_sources
from core.compute.provisioner import WorkspaceProvisioner, _project_scope


# ---- scope derivation + naming --------------------------------------------


def test_project_scope_from_clone_url():
    assert _project_scope("https://git.atom/acme/web.git") == ("acme", "acme/web")
    assert _project_scope("https://git.atom/acme/web") == ("acme", "acme/web")
    assert _project_scope(None) == (None, None)
    assert _project_scope("not-a-url") == (None, None)


def test_envvars_object_names_are_per_instance():
    assert names.workspace_envvars_cm_name("abc123") == "envvars-abc123"
    assert names.workspace_envvars_secret_name("abc123") == "envvars-abc123"


def test_env_block_size_counts_keys_and_values():
    assert env_block_size({"AB": "cde"}, {"X": ""}) == (2 + 3) + (1 + 0)


# ---- per-instance injected view (what a running instance received) ---------


def test_injected_view_categorizes_and_masks():
    view = build_injected_view(
        "inst-1",
        {"PLAIN_B": "vb", "PLAIN_A": "va"},          # plain admin (from ConfigMap)
        ["SECRET_TOK"],                                # secret admin (from Secret)
        ["WORKSPACE_SLUG", "CATALYST_API_KEY", "WORKSPACE_SLUG"],  # system (pod env)
    )
    assert view.instance_id == "inst-1" and view.injected is True
    by_type = {}
    for e in view.entries:
        by_type.setdefault(e.type, []).append(e)
    # plain vars keep values, sorted
    assert [(e.key, e.value) for e in by_type["plain"]] == [("PLAIN_A", "va"), ("PLAIN_B", "vb")]
    # secret + system are masked (value None) — never leak plaintext/creds
    assert all(e.value is None for e in by_type["secret"])
    assert all(e.value is None for e in by_type["system"])
    # system deduped + sorted; CATALYST_API_KEY name shown but NO value
    sys_keys = [e.key for e in by_type["system"]]
    assert sys_keys == ["CATALYST_API_KEY", "WORKSPACE_SLUG"]


def test_injected_view_empty_when_nothing_found():
    view = build_injected_view("inst-1", None, None, None)
    assert view.injected is False and view.entries == []


def test_injected_view_never_returns_secret_value():
    view = build_injected_view("i", {"P": "plainval"}, ["S"], ["CATALYST_API_KEY"])
    dumped = view.model_dump_json()
    # only the plain value is present; no masked entry carries a value
    assert "plainval" in dumped
    assert sum(1 for e in view.entries if e.value is not None) == 1


# ---- structural precedence (system wins) ----------------------------------


def _spec(**over):
    base = dict(
        slug="s",
        runtime_image="img",
        runtime_app_port=8888,
        resources=ContainerResources(cpus=1.0, memory_mb=512),
        env_vars={},
        init_containers=[],
        extra_volumes=[],
        env_from_configmaps=[],
        env_from_secrets=[],
    )
    base.update(over)
    return WorkspacePodSpec(**base)


def test_system_vars_in_explicit_env_admin_in_envfrom():
    # A reserved/system key sits in explicit env; admin tiers come via envFrom.
    spec = _spec(
        env_vars={"OPENAI_API_KEY": "sk-system"},
        env_from_configmaps=["envvars-s"],
        env_from_secrets=["envvars-s"],
    )
    env, env_from = build_env_sources(spec)
    # system var is an explicit env entry (k8s: env beats envFrom => it wins)
    assert [e.name for e in env] == ["OPENAI_API_KEY"]
    assert env[0].value == "sk-system"
    # envFrom layers configmap (plain) THEN secret — never the system var
    assert env_from[0].config_map_ref.name == "envvars-s"
    assert env_from[1].secret_ref.name == "envvars-s"


def test_no_envfrom_when_no_admin_vars():
    env, env_from = build_env_sources(_spec(env_vars={"WORKSPACE_SLUG": "s"}))
    assert env_from == []


# ---- _apply_env_injection: CM/Secret assembly + guards --------------------


class FakeK8s:
    def __init__(self):
        self.configmaps = {}
        self.secrets = {}
        self.deleted_cm = []
        self.deleted_secret = []

    async def apply_configmap(self, *, namespace, name, data, labels=None):
        self.configmaps[name] = data

    async def apply_secret(self, *, namespace, name, string_data, labels=None):
        self.secrets[name] = string_data

    async def delete_configmap(self, namespace, name):
        self.deleted_cm.append(name)

    async def delete_secret(self, namespace, name):
        self.deleted_secret.append(name)


class FakeEnvService:
    def __init__(self, plain=None, secret=None, exc=None):
        self._plain = plain or {}
        self._secret = secret or {}
        self._exc = exc

    def resolve_for_injection(self, workspace, project_ref):
        if self._exc:
            raise self._exc
        return dict(self._plain), dict(self._secret)


def _provisioner(k8s, env_service, **settings_over):
    settings = dataclasses.replace(get_compute_settings(), **settings_over)
    p = WorkspaceProvisioner(repository=object(), k8s=k8s, settings=settings)
    p._env_svc = env_service  # inject the lazy service
    return p


async def _apply(p, k8s):
    return await p._apply_env_injection(
        namespace="ns", slug="s", workspace="acme", project_ref="acme/web",
        labels={}, system_env={"WORKSPACE_SLUG": "s"},
    )


@pytest.mark.asyncio
async def test_apply_writes_configmap_for_plain():
    k8s = FakeK8s()
    p = _provisioner(k8s, FakeEnvService(plain={"K": "v"}))
    cm, sec, injected = await _apply(p, k8s)
    assert cm == ["envvars-s"] and sec == []
    assert k8s.configmaps["envvars-s"] == {"K": "v"}
    assert k8s.deleted_secret == ["envvars-s"]  # stale secret cleared
    assert injected == ["K"]


@pytest.mark.asyncio
async def test_apply_writes_secret_for_secret():
    k8s = FakeK8s()
    p = _provisioner(k8s, FakeEnvService(secret={"TOKEN": "s3cr3t"}))
    cm, sec, injected = await _apply(p, k8s)
    assert sec == ["envvars-s"] and cm == []
    assert k8s.secrets["envvars-s"] == {"TOKEN": "s3cr3t"}
    assert k8s.deleted_cm == ["envvars-s"]  # rotation clears stale plain CM


@pytest.mark.asyncio
async def test_apply_empty_deletes_both():
    k8s = FakeK8s()
    p = _provisioner(k8s, FakeEnvService())
    cm, sec, injected = await _apply(p, k8s)
    assert cm == [] and sec == [] and injected == []
    assert k8s.deleted_cm == ["envvars-s"] and k8s.deleted_secret == ["envvars-s"]


@pytest.mark.asyncio
async def test_size_guard_raises():
    k8s = FakeK8s()
    p = _provisioner(k8s, FakeEnvService(plain={"BIG": "x" * 100}), env_total_max_bytes=10)
    with pytest.raises(EnvInjectionError):
        await _apply(p, k8s)


@pytest.mark.asyncio
async def test_resolution_db_error_fails_soft():
    k8s = FakeK8s()
    p = _provisioner(k8s, FakeEnvService(exc=RuntimeError("db down")))
    cm, sec, injected = await _apply(p, k8s)
    assert (cm, sec, injected) == ([], [], [])  # boots with system env only


@pytest.mark.asyncio
async def test_config_error_propagates():
    k8s = FakeK8s()
    p = _provisioner(k8s, FakeEnvService(exc=SecretStorageDisabledError("no key")))
    with pytest.raises(SecretStorageDisabledError):
        await _apply(p, k8s)
