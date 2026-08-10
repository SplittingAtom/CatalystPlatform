"""The Kaniko executor image must come from settings, never a hardcode.

Upstream gcr.io/kaniko-project is archived; deployments pin a maintained
fork build via COMPUTE_KANIKO_IMAGE (see docs/workspaces/container-builds.md).
A hardcoded reference would silently reintroduce the unmaintained image.
"""

import dataclasses

import pytest

from core.compute.config import get_compute_settings
from core.compute.k8s_client import K8sClient

PINNED = "registry.example.com/mirror/kaniko@sha256:" + "a" * 64


class _FakeBatch:
    def __init__(self, captured):
        self._captured = captured

    async def delete_namespaced_job(self, name, namespace, propagation_policy):
        return None

    async def create_namespaced_job(self, namespace, body):
        self._captured["job"] = body


@pytest.mark.asyncio
async def test_kaniko_job_uses_configured_image(monkeypatch):
    settings = dataclasses.replace(
        get_compute_settings(), dry_run=False, kaniko_image=PINNED)
    client = K8sClient(settings=settings)
    captured = {}

    async def _noop_load():
        return None

    async def _noop_ns(namespace, labels=None):
        return None

    async def _noop_cm(namespace, name, data):
        return None

    monkeypatch.setattr(client, "load", _noop_load)
    monkeypatch.setattr(client, "ensure_namespace", _noop_ns)
    monkeypatch.setattr(client, "apply_configmap", _noop_cm)
    monkeypatch.setattr(client, "_batch", lambda: _FakeBatch(captured))

    await client.submit_kaniko_build(
        runtime_slug="cfg-test",
        dockerfile="FROM scratch\n",
        build_destination="reg/workspace-cfg-test:v1",
    )

    container = captured["job"].spec.template.spec.containers[0]
    assert container.image == PINNED


def test_default_kaniko_image_is_not_archived_upstream():
    image = get_compute_settings().kaniko_image
    assert "gcr.io/kaniko-project" not in image
    assert image  # non-empty


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,expect", [
    (True, ["--cache=true", "--cache-repo=reg.example.com/org/kaniko-cache"]),
    (False, ["--cache=false"]),
])
async def test_kaniko_cache_args_follow_settings(monkeypatch, enabled, expect):
    settings = dataclasses.replace(
        get_compute_settings(), dry_run=False, kaniko_image=PINNED,
        kaniko_cache_enabled=enabled,
        kaniko_cache_repo="reg.example.com/org/kaniko-cache")
    client = K8sClient(settings=settings)
    captured = {}

    async def _noop_load():
        return None

    async def _noop_ns(namespace, labels=None):
        return None

    async def _noop_cm(namespace, name, data):
        return None

    monkeypatch.setattr(client, "load", _noop_load)
    monkeypatch.setattr(client, "ensure_namespace", _noop_ns)
    monkeypatch.setattr(client, "apply_configmap", _noop_cm)
    monkeypatch.setattr(client, "_batch", lambda: _FakeBatch(captured))

    await client.submit_kaniko_build(
        runtime_slug="cache-test",
        dockerfile="FROM scratch\n",
        build_destination="reg/workspace-cache-test:v1",
    )

    args = captured["job"].spec.template.spec.containers[0].args
    for a in expect:
        assert a in args
    if enabled:
        assert "--cache=false" not in args
