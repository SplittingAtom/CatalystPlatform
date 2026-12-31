"""No running service may sign in to the catalog database as its superuser (CAT-373)."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ["api", "compute", "duckdb-query", "scheduler-worker"]


def _env(kind_doc: dict) -> dict:
    out = {}
    for c in kind_doc["spec"]["template"]["spec"]["containers"]:
        for e in c.get("env", []):
            ref = (e.get("valueFrom") or {}).get("secretKeyRef") or {}
            out[e["name"]] = e.get("value") or ref.get("key")
    return out


def _deployments(path: str) -> dict:
    docs = yaml.safe_load_all((ROOT / path).read_text())
    return {d["metadata"]["name"]: d for d in docs if d and d["kind"] == "Deployment"}


@pytest.mark.parametrize("name", SERVICES)
def test_service_uses_the_catalog_login_and_its_password(name):
    env = _env(_deployments(f"k8s/system/{name}.yaml")[name])
    assert (env["CATALOG_PG_USER"], env["CATALOG_PG_PASSWORD"]) == ("catalog_app", "CATALOG_APP_PASSWORD")


def test_serving_chart_uses_the_catalog_login_and_its_password():
    lines = [x.strip() for x in
             (ROOT / "deploy/catalyst/templates/serving/deployment.yaml").read_text().splitlines()]
    assert lines[lines.index("- name: CATALOG_PG_USER") + 1] == "value: catalog_app"
    assert lines[lines.index("- name: CATALOG_PG_PASSWORD") + 4] == "key: CATALOG_APP_PASSWORD"


def test_exporter_uses_the_monitoring_login():
    env = _env(_deployments("k8s/observability/postgres-exporters.yaml")["postgres-exporter-catalog"])
    assert env["DATA_SOURCE_NAME"].startswith("postgresql://catalog_monitor:$(MONITOR_PASSWORD)@")
    assert env["MONITOR_PASSWORD"] == "CATALOG_MONITOR_PASSWORD"
