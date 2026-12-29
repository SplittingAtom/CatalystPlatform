"""CAT-98: GET /tables/{ns}/{table}/schema returns the table's columns."""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyiceberg.exceptions import NoSuchTableError
from pyiceberg.schema import Schema
from pyiceberg.types import LongType, NestedField, StringType

import api.routes.tables as tables_routes
from core.catalog import Catalog

# Columns as ingestion stores them: "2B" -> c_2_b, "3B" -> c_3_b.
ICEBERG_SCHEMA = Schema(
    NestedField(1, "player_id", StringType(), required=False),
    NestedField(2, "year_id", LongType(), required=False),
    NestedField(3, "c_2_b", LongType(), required=False),
    NestedField(4, "c_3_b", LongType(), required=True),
)


@pytest.fixture
def client(monkeypatch):
    catalog = Catalog.__new__(Catalog)  # real get_table_schema, no connections

    def get_table(identifier, use_cache=False):
        if identifier.endswith("missing"):
            raise NoSuchTableError(identifier)
        if identifier.endswith("broken"):
            raise OSError("s3://AKIA:secret@bucket/metadata.json")
        table = MagicMock()
        table.schema.return_value = ICEBERG_SCHEMA
        return table

    catalog.get_table = get_table
    monkeypatch.setattr(tables_routes, "get_catalog", lambda: catalog)
    app = FastAPI()
    app.include_router(tables_routes.router)
    return TestClient(app)


def test_schema_lists_columns_with_names_and_types(catalog_reader, client):
    resp = client.get("/tables/mlb.lahman/batting/schema")
    assert resp.status_code == 200
    body = resp.json()
    assert body["table"] == "mlb.lahman.batting"
    assert [c["name"] for c in body["schema"]] == ["player_id", "year_id", "c_2_b", "c_3_b"]
    assert body["schema"][2] == {"name": "c_2_b", "type": "long", "nullable": True, "field_id": 3}
    assert body["columns"] == [
        {"name": "player_id", "type": "string"},
        {"name": "year_id", "type": "long"},
        {"name": "c_2_b", "type": "long"},
        {"name": "c_3_b", "type": "long"},
    ]


def test_missing_table_is_404(catalog_reader, client):
    resp = client.get("/tables/mlb.lahman/missing/schema")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Table not found: mlb.lahman.missing"


def test_storage_error_is_not_reported_as_missing_and_does_not_leak(catalog_reader, client):
    resp = client.get("/tables/mlb.lahman/broken/schema")
    assert resp.status_code == 500
    assert "secret" not in resp.text
