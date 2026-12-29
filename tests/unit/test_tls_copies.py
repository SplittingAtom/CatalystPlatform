"""Runtimes' certificate copies follow the renewed original (CAT-407)."""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID
from kubernetes_asyncio.client.exceptions import ApiException

import core.compute.reconciler as rec
from core.compute.k8s_client import K8sClient
from core.compute.metrics import TLS_COPY_EXPIRY, observe_tls_copies

NS = "catalyst"
SITE, APPS = "wildcard-atom-tls", "app-foundry-wildcard-tls"


def cert(days: int) -> tuple[dict, float]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "*.example.com")])
    end = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=days)
    pem = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
           .serial_number(x509.random_serial_number()).not_valid_before(end - timedelta(days=90))
           .not_valid_after(end).sign(key, hashes.SHA256()).public_bytes(Encoding.PEM))
    return {"tls.crt": base64.b64encode(pem).decode(), "tls.key": "a2V5"}, end.timestamp()


OLD, OLD_END = cert(-10)
NEW, NEW_END = cert(60)


def secret(ns, name, data):
    return SimpleNamespace(metadata=SimpleNamespace(namespace=ns, name=name, resource_version="7"), data=dict(data))


class Cluster:
    """The three Secret calls the real K8sClient makes."""

    def __init__(self, copies, originals=None):
        self.copies = copies
        self.originals = originals if originals is not None else {SITE: NEW, APPS: NEW}
        self.written, self.fail = [], {}

    async def list_secret_for_all_namespaces(self, *, label_selector, field_selector):
        assert (label_selector, field_selector) == (f"catalyst.io/tls-source={NS}", "type=kubernetes.io/tls")
        return SimpleNamespace(items=[secret(c.metadata.namespace, c.metadata.name, c.data) for c in self.copies])

    async def read_namespaced_secret(self, *, name, namespace):
        assert namespace == NS
        if name not in self.originals:
            raise ApiException(status=404)
        return SimpleNamespace(data=self.originals[name])

    async def replace_namespaced_secret(self, *, name, namespace, body):
        if namespace in self.fail:
            raise ApiException(status=self.fail[namespace], reason="tls.key=SECRET")
        assert body.metadata.resource_version == "7"  # a concurrent start wins
        self.written.append((namespace, name))
        next(c for c in self.copies if (c.metadata.namespace, c.metadata.name) == (namespace, name)).data = body.data


@pytest.fixture
def client():
    def make(cluster):
        from core.compute.config import get_compute_settings
        k8s = K8sClient(get_compute_settings())
        k8s.load, k8s._core = AsyncMock(), lambda: cluster
        k8s.cluster_metrics = AsyncMock(return_value={})
        return k8s
    return make


def sweep(k8s):
    repo = MagicMock()
    repo.list_workspaces_for_user.return_value = []
    repo.get_reaper_config.return_value = {"orphan_retention_hours": 0}
    repo.renew_lake_keys.return_value = 0
    stats = asyncio.run(rec.reconcile_once(repo, k8s, orphan_cleanup=False))
    repo.list_workspaces_for_user.assert_called()  # the sweep went on
    return stats


def test_a_renewed_certificate_reaches_every_copy_once(client):
    c = Cluster([secret("a", SITE, OLD), secret("a", APPS, OLD), secret("b", SITE, NEW)])
    k8s = client(c)
    assert sweep(k8s)["tls_copies_updated"] == 2
    assert c.written == [("a", SITE), ("a", APPS)]
    assert all(x.data == NEW for x in c.copies)
    assert sweep(k8s)["tls_copies_updated"] == 0  # nothing is written when current
    assert len(c.written) == 2


def test_one_failure_does_not_stop_the_others_or_leak_the_key(client, caplog):
    c = Cluster([secret("a", SITE, OLD), secret("b", SITE, OLD)])
    c.fail["a"] = 500
    stats = sweep(client(c))
    assert (stats["tls_copies_updated"], stats["errors"]) == (1, 1)
    assert c.written == [("b", SITE)]
    assert "a/" + SITE in caplog.text and "SECRET" not in caplog.text


@pytest.mark.parametrize("status", [404, 409])
def test_a_copy_deleted_or_changed_meanwhile_is_not_an_error(client, status):
    c = Cluster([secret("a", SITE, OLD)])
    c.fail["a"] = status
    stats = sweep(client(c))
    assert (stats["tls_copies_updated"], stats["errors"]) == (0, 0)


@pytest.mark.parametrize("original", [None, {}, {"tls.crt": "", "tls.key": ""}])
def test_an_unusable_original_never_overwrites_a_copy(client, original):
    originals = {APPS: NEW} if original is None else {APPS: NEW, SITE: original}
    c = Cluster([secret("a", SITE, OLD), secret("a", APPS, OLD)], originals)
    assert sweep(client(c))["errors"] == 1
    assert c.written == [("a", APPS)]


def test_other_labelled_certificates_are_left_alone(client):
    c = Cluster([secret("a", "someone-elses-tls", OLD)])
    sweep(client(c))
    assert c.written == []


def test_a_failed_list_does_not_stop_the_sweep(client):
    c = Cluster([])
    c.list_secret_for_all_namespaces = AsyncMock(side_effect=ApiException(status=403))
    assert sweep(client(c))["errors"] == 1


def gauge(name):
    return TLS_COPY_EXPIRY.labels(secret=name)._value.get()


def test_gauge_reports_the_first_copy_to_expire(client):
    c = Cluster([secret("a", SITE, NEW), secret("b", SITE, OLD)])
    k8s = client(c)
    asyncio.run(observe_tls_copies(k8s))
    assert gauge(SITE) == OLD_END
    assert gauge(APPS) == float("inf")  # no copies: no alert
    sweep(k8s)
    asyncio.run(observe_tls_copies(k8s))
    assert gauge(SITE) == NEW_END


def test_gauge_shows_an_unreadable_copy_and_survives_an_api_error(client):
    c = Cluster([secret("a", SITE, {"tls.crt": "bm90IGEgY2VydA==", "tls.key": "x"})])
    k8s = client(c)
    asyncio.run(observe_tls_copies(k8s))
    assert gauge(SITE) == 0
    c.list_secret_for_all_namespaces = AsyncMock(side_effect=ApiException(status=500))
    asyncio.run(observe_tls_copies(k8s))
    assert gauge(SITE) == 0
