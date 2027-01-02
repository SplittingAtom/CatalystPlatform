"""A model's namespace admits its router and the two Prometheus servers only."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from core.compute.k8s_client import K8sClient


def test_model_policy_admits_router_and_both_prometheus():
    client = K8sClient.__new__(K8sClient)
    client._settings = SimpleNamespace(
        dry_run=False, system_namespace="catalyst", monitoring_namespace="monitoring")
    client.load = AsyncMock()
    api = SimpleNamespace(create_namespaced_network_policy=AsyncMock())
    client._net = lambda: api

    asyncio.run(client.apply_model_network_policy("catalyst-ws-x"))

    namespace, body = api.create_namespaced_network_policy.await_args.args
    assert namespace == "catalyst-ws-x"
    [rule] = body.spec.ingress
    peers = {
        (p.namespace_selector.match_labels["kubernetes.io/metadata.name"],
         p.pod_selector.match_labels["app.kubernetes.io/name"])
        for p in rule._from
    }
    assert peers == {
        ("catalyst", "catalyst-serving-router"),
        ("catalyst", "prometheus"),
        ("monitoring", "prometheus"),
    }
