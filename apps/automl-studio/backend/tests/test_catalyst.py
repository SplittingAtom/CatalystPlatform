"""Tests for the Catalyst Foundry integration adapters."""

import json
import subprocess

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.catalyst import lake
from app.catalyst.context import CatalystContext, _parse_remote, detect_context
from app.catalyst.schemas import FeatureSource
from app.catalyst.signature import build_signature, deployable_reason
from app.config import Settings
from app.main import create_app
from app.training.preprocessing import FeatureColumn, FeatureSpec, TargetSpec


# ---------------------------------------------------------------- context ---


def test_parse_remote_variants():
    assert _parse_remote("https://git.example.com/acme/demo.git") == ("acme", "demo")
    assert _parse_remote("https://oauth2:tok@git.example.com/acme/demo.git") == (
        "acme",
        "demo",
    )
    assert _parse_remote("https://git.example.com/acme/demo") == ("acme", "demo")
    assert _parse_remote("not a url") is None


def test_detect_context_without_repo_or_env(tmp_path, monkeypatch):
    monkeypatch.delenv("CATALYST_API_URL", raising=False)
    monkeypatch.delenv("CATALYST_API_KEY", raising=False)
    ctx = detect_context(tmp_path)
    assert not ctx.lake_available
    assert not ctx.repo_available
    assert not ctx.deploy_available


def test_detect_context_with_repo_and_env(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "remote",
            "add",
            "origin",
            "https://oauth2:secret@git.example.com/showcase/diabetes.git",
        ],
        check=True,
    )
    monkeypatch.setenv("CATALYST_API_URL", "http://api.example.com/")
    monkeypatch.setenv("CATALYST_API_KEY", "pk_live_test")
    ctx = detect_context(tmp_path)
    assert ctx.owner == "showcase"
    assert ctx.repo == "diabetes"
    assert ctx.api_url == "http://api.example.com"
    assert ctx.deploy_available


# -------------------------------------------------------------- signature ---


def _spec(kinds: list[str]) -> FeatureSpec:
    features = tuple(
        FeatureColumn(
            name=f"col{i}",
            kind=kind,
            categories=("a", "b") if kind == "categorical" else None,
        )
        for i, kind in enumerate(kinds)
    )
    return FeatureSpec(
        features=features,
        target=TargetSpec(name="y", task="classification", classes=("0", "1")),
        excluded=(),
    )


def test_signature_numeric_only():
    spec = _spec(["numeric", "numeric"])
    assert deployable_reason(spec) is None
    signature = build_signature(spec)
    assert signature["inputs"] == [
        {"name": "col0", "type": "double"},
        {"name": "col1", "type": "double"},
    ]
    assert signature["outputs"] == [{"type": "double"}]


def test_signature_rejects_categorical():
    reason = deployable_reason(_spec(["numeric", "categorical"]))
    assert reason is not None
    assert "col1" in reason


# ------------------------------------------------------------------- lake ---


def test_fetch_source_rejects_bad_identifiers(monkeypatch):
    ctx = CatalystContext(api_url="http://api", api_key="k")
    source = FeatureSource(
        id="view:x",
        kind="feature_view",
        name="x",
        table="bad.table",  # two parts, not three
        columns=("a",),
    )
    monkeypatch.setattr(lake, "_find_source", lambda *_: source)
    with pytest.raises(Exception) as exc_info:
        lake.fetch_source_dataframe(ctx, "view:x")
    assert "FEATURE_SOURCE_INVALID" in str(exc_info.value.code)


# -------------------------------------------------------------------- api ---


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("CATALYST_API_URL", raising=False)
    monkeypatch.delenv("CATALYST_API_KEY", raising=False)
    monkeypatch.setenv("AUTOML_REPO_ROOT", str(tmp_path / "norepo"))
    settings = Settings(data_dir=tmp_path / "data")
    return TestClient(create_app(settings))


def test_status_standalone(client):
    body = client.get("/api/catalyst/status").json()
    assert body["success"]
    assert body["data"] == {
        "lake_available": False,
        "repo_available": False,
        "deploy_available": False,
        "owner": None,
        "repo": None,
    }


def test_feature_sources_unavailable_standalone(client):
    response = client.get("/api/catalyst/feature-sources")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "FEATURE_STORE_UNAVAILABLE"


def test_import_maps_source_kind(client, monkeypatch):
    source = FeatureSource(
        id="view:pima",
        kind="feature_view",
        name="pima_diabetes_features",
        table="kaggle.datasets.pima_diabetes",
        columns=("glucose", "bmi", "outcome"),
    )
    df = pd.DataFrame(
        {"glucose": [1.0, 2.0, 3.0], "bmi": [20.0, 30.0, 25.0], "outcome": [0, 1, 0]}
    )
    monkeypatch.setattr(lake, "fetch_source_dataframe", lambda *_: (source, df))
    body = client.post("/api/catalyst/import", json={"source_id": "view:pima"}).json()
    assert body["success"]
    assert body["data"]["source"] == "featurestore"
    assert body["data"]["name"] == "pima_diabetes_features"
    assert body["data"]["row_count"] == 3


def test_deployment_status_empty(client, tmp_path):
    # A finished model with no deployment yet reports data: null.
    # (Requires a trained model; use the sample dataset for a quick train.)
    datasets = client.get("/api/datasets").json()["data"]
    sample = next(d for d in datasets if d["source"] == "sample")
    target = "survived" if any(
        c["name"] == "survived" for c in sample["columns"]
    ) else sample["columns"][-1]["name"]
    model = client.post(
        "/api/models",
        json={"dataset_id": sample["id"], "target_column": target},
    ).json()["data"]
    body = client.get(f"/api/catalyst/models/{model['id']}/deployment").json()
    assert body["success"]
    assert body["data"] is None
