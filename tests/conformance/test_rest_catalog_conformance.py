"""Iceberg REST catalog conformance: real RestCatalog round-trips (CAT-71).

A real PyIceberg RestCatalog client — the same client Trino/Spark-adjacent
tooling embeds — connects to the app over HTTP and drives the full table
lifecycle. Raw httpx assertions pin the wire shapes where the client is
lenient: the error envelope (guarding the Phase 1.1 exception handlers),
sort-orders, and snapshot-log (guarding the Phase 1.3 serializer).
"""

import httpx
import pyarrow as pa
import pytest
from pyiceberg.schema import Schema
from pyiceberg.table.sorting import SortField, SortOrder
from pyiceberg.transforms import IdentityTransform
from pyiceberg.types import (
    DecimalType,
    DoubleType,
    ListType,
    LongType,
    MapType,
    NestedField,
    StringType,
    StructType,
)

# Catalyst namespaces are two-level: catalog.namespace
NS = ("conformance", "cat71")
NS_PATH = ".".join(NS)

COMPLEX_SCHEMA = Schema(
    NestedField(1, "id", LongType(), required=True),
    NestedField(2, "price", DecimalType(10, 2), required=False),
    NestedField(
        3,
        "tags",
        ListType(element_id=4, element_type=StringType(), element_required=False),
        required=False,
    ),
    NestedField(
        5,
        "attrs",
        MapType(
            key_id=6,
            key_type=StringType(),
            value_id=7,
            value_type=DoubleType(),
            value_required=False,
        ),
        required=False,
    ),
    NestedField(
        8,
        "point",
        StructType(
            NestedField(9, "x", DoubleType(), required=True),
            NestedField(10, "y", DoubleType(), required=True),
        ),
        required=False,
    ),
)


def _assert_spec_error(response: httpx.Response, code: int, error_type: str):
    """The spec error envelope: top-level error object, no FastAPI wrapping."""
    assert response.status_code == code
    body = response.json()
    assert "detail" not in body, (
        f"error regressed to FastAPI detail-wrapping: {body}"
    )
    assert set(body.keys()) == {"error"}
    assert body["error"]["code"] == code
    assert body["error"]["type"] == error_type
    assert isinstance(body["error"]["message"], str)


# =============================================================================
# Discovery
# =============================================================================


class TestDiscovery:
    def test_config_advertises_prefix_and_endpoints(self, server_url):
        resp = httpx.get(f"{server_url}/v1/config")
        assert resp.status_code == 200
        body = resp.json()
        assert body["overrides"]["prefix"] == "catalyst"
        assert "GET /v1/{prefix}/namespaces/{namespace}/tables/{table}" in body[
            "endpoints"
        ]

    def test_client_connects_via_discovery(self, client_catalog):
        # load_catalog succeeded means /v1/config parsed and prefix resolved
        assert client_catalog.properties["prefix"] == "catalyst"


# =============================================================================
# Lifecycle: namespace -> create (complex types + sort order) -> load ->
#            append/commit -> rename -> register -> drop
# =============================================================================


class TestLifecycle:
    def test_namespace_create_and_list(self, client_catalog):
        client_catalog.create_namespace(NS)
        assert NS in client_catalog.list_namespaces()

    def test_create_table_with_complex_types_and_sort_order(self, client_catalog):
        table = client_catalog.create_table(
            (*NS, "lifecycle_tbl"),
            schema=COMPLEX_SCHEMA,
            sort_order=SortOrder(
                SortField(source_id=1, transform=IdentityTransform())
            ),
        )
        assert table.name() == (*NS, "lifecycle_tbl")

    def test_load_round_trips_complex_types(self, client_catalog):
        table = client_catalog.load_table((*NS, "lifecycle_tbl"))
        by_name = {f.name: f for f in table.schema().fields}

        assert str(by_name["price"].field_type) == "decimal(10, 2)"
        assert isinstance(by_name["tags"].field_type, ListType)
        assert isinstance(by_name["attrs"].field_type, MapType)
        assert isinstance(by_name["point"].field_type, StructType)
        assert by_name["id"].required is True

    def test_append_and_scan_back(self, client_catalog):
        table = client_catalog.load_table((*NS, "lifecycle_tbl"))
        arrow_schema = table.schema().as_arrow()
        data = pa.Table.from_pylist(
            [
                {
                    "id": 1,
                    "price": None,
                    "tags": ["a", "b"],
                    "attrs": [("k", 1.5)],
                    "point": {"x": 1.0, "y": 2.0},
                },
                {
                    "id": 2,
                    "price": None,
                    "tags": [],
                    "attrs": [],
                    "point": None,
                },
            ],
            schema=arrow_schema,
        )

        table.append(data)  # client-side write + REST commit

        refreshed = client_catalog.load_table((*NS, "lifecycle_tbl"))
        assert refreshed.current_snapshot() is not None
        scanned = refreshed.scan().to_arrow()
        assert scanned.num_rows == 2
        assert sorted(scanned.column("id").to_pylist()) == [1, 2]

    def test_rename_table(self, client_catalog):
        client_catalog.create_table(
            (*NS, "rename_src"),
            schema=Schema(NestedField(1, "id", LongType(), required=True)),
        )
        client_catalog.rename_table((*NS, "rename_src"), (*NS, "rename_dst"))

        assert client_catalog.table_exists((*NS, "rename_dst"))
        assert not client_catalog.table_exists((*NS, "rename_src"))

    def test_register_table(self, client_catalog):
        """registerTable adopts an existing metadata file (CAT-74).

        The file belongs to a dropped (not purged) table: adopting a LIVE
        table's metadata would give two tables one directory (CAT-287 H1).
        """
        table = client_catalog.create_table(
            (*NS, "register_src"),
            schema=Schema(NestedField(1, "id", LongType(), required=True)),
        )
        client_catalog.drop_table((*NS, "register_src"))
        registered = client_catalog.register_table(
            (*NS, "registered_tbl"), table.metadata_location
        )
        assert registered.metadata_location == table.metadata_location

        loaded = client_catalog.load_table((*NS, "registered_tbl"))
        assert {f.name for f in loaded.schema().fields} == {
            f.name for f in table.schema().fields
        }

    def test_register_live_tables_metadata_is_400(self, client_catalog, server_url):
        """CAT-287 H1: a second table on a live table's directory is refused."""
        table = client_catalog.load_table((*NS, "lifecycle_tbl"))
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/register",
            json={"name": "hijack_tbl", "metadata-location": table.metadata_location},
        )
        _assert_spec_error(resp, 400, "BadRequestException")

    def test_create_inside_live_table_is_400(self, client_catalog, server_url):
        table = client_catalog.load_table((*NS, "lifecycle_tbl"))
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables",
            json={
                "name": "nested_tbl",
                "location": f"{table.location()}/nested",
                "schema": {"type": "struct", "schema-id": 0, "fields": [
                    {"id": 1, "name": "id", "required": True, "type": "long"}]},
            },
        )
        _assert_spec_error(resp, 400, "BadRequestException")

    def test_set_location_commit_is_400(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/lifecycle_tbl",
            json={"requirements": [], "updates": [
                {"action": "set-location", "location": "file:///tmp/elsewhere"}]},
        )
        _assert_spec_error(resp, 400, "BadRequestException")

    def test_register_metadata_outside_tier_bucket_is_400(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/register",
            json={
                "name": "smuggled_tbl",
                "metadata-location": "s3://not-our-bucket/warehouse/t/metadata/v1.metadata.json",
            },
        )
        _assert_spec_error(resp, 400, "BadRequestException")

    def test_drop_table(self, client_catalog):
        client_catalog.drop_table((*NS, "rename_dst"))
        assert not client_catalog.table_exists((*NS, "rename_dst"))


class TestCreateInputsHonored:
    """CAT-73: purgeRequested, write-order, and location are honored."""

    def test_write_order_round_trips(self, client_catalog):
        """Sort order supplied at create comes back from loadTable."""
        table = client_catalog.create_table(
            (*NS, "sorted_by_client"),
            schema=Schema(NestedField(1, "id", LongType(), required=True)),
            sort_order=SortOrder(
                SortField(source_id=1, transform=IdentityTransform())
            ),
        )

        loaded = client_catalog.load_table((*NS, "sorted_by_client"))
        order = loaded.sort_order()
        assert order.fields, "write-order was dropped at create"
        assert order.fields[0].source_id == 1

    def test_drop_with_purge_deletes_data_files(self, client_catalog):
        """DROP TABLE PURGE leaves zero orphaned files (verified on disk)."""
        from pathlib import Path
        from urllib.parse import urlparse

        table = client_catalog.create_table(
            (*NS, "purge_me"),
            schema=Schema(NestedField(1, "id", LongType(), required=True)),
        )
        table.append(pa.Table.from_pylist([{"id": 1}, {"id": 2}], schema=table.schema().as_arrow()))

        table_dir = Path(urlparse(table.location()).path)
        assert any(table_dir.rglob("*.parquet")), "append produced no data files"

        client_catalog.purge_table((*NS, "purge_me"))

        assert not client_catalog.table_exists((*NS, "purge_me"))
        leftover = list(table_dir.rglob("*.parquet")) if table_dir.exists() else []
        assert leftover == [], f"purge left orphaned data files: {leftover}"

    def test_location_outside_tier_bucket_is_400(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables",
            json={
                "name": "misplaced_tbl",
                "schema": {
                    "type": "struct",
                    "schema-id": 0,
                    "fields": [
                        {"id": 1, "name": "id", "required": True, "type": "long"}
                    ],
                },
                "location": "s3://definitely-not-the-tier-bucket/warehouse/t",
            },
        )
        _assert_spec_error(resp, 400, "BadRequestException")
        assert "outside the namespace's" in resp.json()["error"]["message"]


class TestMultiTableTransaction:
    """CAT-75: POST /v1/{prefix}/transactions/commit — atomic multi-table."""

    @staticmethod
    def _ensure_tables(client_catalog):
        for name in ("txn_a", "txn_b"):
            if not client_catalog.table_exists((*NS, name)):
                client_catalog.create_table(
                    (*NS, name),
                    schema=Schema(NestedField(1, "id", LongType(), required=True)),
                )

    @staticmethod
    def _change(table, props: dict) -> dict:
        return {
            "identifier": {"namespace": list(NS), "name": table.name()[-1]},
            "requirements": [
                {"type": "assert-table-uuid", "uuid": str(table.metadata.table_uuid)}
            ],
            "updates": [{"action": "set-properties", "updates": props}],
        }

    def test_two_table_commit_applies_atomically(self, client_catalog, server_url):
        self._ensure_tables(client_catalog)
        table_a = client_catalog.load_table((*NS, "txn_a"))
        table_b = client_catalog.load_table((*NS, "txn_b"))

        resp = httpx.post(
            f"{server_url}/v1/catalyst/transactions/commit",
            json={
                "table-changes": [
                    self._change(table_a, {"txn": "one"}),
                    self._change(table_b, {"txn": "one"}),
                ]
            },
        )
        assert resp.status_code == 204, resp.text

        assert client_catalog.load_table((*NS, "txn_a")).properties["txn"] == "one"
        assert client_catalog.load_table((*NS, "txn_b")).properties["txn"] == "one"

    def test_conflict_on_second_table_applies_nothing(
        self, client_catalog, server_url
    ):
        self._ensure_tables(client_catalog)
        table_a = client_catalog.load_table((*NS, "txn_a"))
        before_a = dict(table_a.properties)

        bad_change_b = {
            "identifier": {"namespace": list(NS), "name": "txn_b"},
            "requirements": [
                {
                    "type": "assert-table-uuid",
                    "uuid": "00000000-0000-0000-0000-000000000000",
                }
            ],
            "updates": [{"action": "set-properties", "updates": {"txn": "two"}}],
        }
        resp = httpx.post(
            f"{server_url}/v1/catalyst/transactions/commit",
            json={
                "table-changes": [
                    self._change(table_a, {"txn": "two"}),
                    bad_change_b,
                ]
            },
        )
        _assert_spec_error(resp, 409, "CommitFailedException")
        assert "txn_b" in resp.json()["error"]["message"]

        # table_a must be untouched — nothing partially applied
        after_a = dict(client_catalog.load_table((*NS, "txn_a")).properties)
        assert after_a == before_a

    def test_missing_table_is_404(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/transactions/commit",
            json={
                "table-changes": [
                    {
                        "identifier": {
                            "namespace": list(NS),
                            "name": "txn_ghost",
                        },
                        "requirements": [],
                        "updates": [
                            {"action": "set-properties", "updates": {"a": "b"}}
                        ],
                    }
                ]
            },
        )
        _assert_spec_error(resp, 404, "NoSuchTableException")

    def test_empty_changes_is_400(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/transactions/commit",
            json={"table-changes": []},
        )
        _assert_spec_error(resp, 400, "BadRequestException")


class TestMixedCaseIdentifiers:
    """Spec identifiers (CAT-72): mixed case round-trips in default mode."""

    def test_mixed_case_lifecycle(self, client_catalog):
        ns = ("Conformance", "MixedCase")
        client_catalog.create_namespace(ns)
        assert ns in client_catalog.list_namespaces()

        table = client_catalog.create_table(
            (*ns, "Sales2024"),
            schema=Schema(NestedField(1, "id", LongType(), required=True)),
        )
        assert table.name() == (*ns, "Sales2024")

        loaded = client_catalog.load_table((*ns, "Sales2024"))
        assert loaded.schema().fields[0].name == "id"

        client_catalog.drop_table((*ns, "Sales2024"))
        assert not client_catalog.table_exists((*ns, "Sales2024"))


# =============================================================================
# Wire shapes (raw httpx — the client is lenient, the spec is not)
# =============================================================================


class TestWireShapes:
    def test_sort_orders_serialize_with_real_fields(self, sql_catalog, server_url):
        """A sorted table's loadTable body carries sort-order fields (Phase 1.3 guard)."""
        sql_catalog.create_table(
            f"{NS_PATH}.sorted_tbl",
            schema=COMPLEX_SCHEMA,
            sort_order=SortOrder(
                SortField(source_id=1, transform=IdentityTransform())
            ),
        )

        resp = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/sorted_tbl"
        )
        assert resp.status_code == 200
        metadata = resp.json()["metadata"]
        orders = {o["order-id"]: o for o in metadata["sort-orders"]}
        default_order = orders[metadata["default-sort-order-id"]]

        assert default_order["fields"], "sort order fields must not be empty"
        field = default_order["fields"][0]
        assert field["transform"] == "identity"
        assert field["direction"] in ("asc", "desc")
        assert field["null-order"] in ("nulls-first", "nulls-last")

    def test_snapshot_log_and_full_summary(self, client_catalog, server_url):
        """After a commit: snapshot-log present, summary keeps its stats keys."""
        # ensure lifecycle append ran (ordering-independent)
        table = client_catalog.load_table((*NS, "lifecycle_tbl"))
        if table.current_snapshot() is None:
            pytest.skip("append test did not run first")

        resp = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/lifecycle_tbl"
        )
        assert resp.status_code == 200
        metadata = resp.json()["metadata"]

        assert metadata["snapshot-log"], "snapshot-log must be emitted"
        entry = metadata["snapshot-log"][0]
        assert set(entry.keys()) == {"snapshot-id", "timestamp-ms"}

        summary = metadata["snapshots"][0]["summary"]
        assert summary["operation"] == "append"
        assert "added-records" in summary, "summary was stripped to operation only"

    def test_snapshots_refs_mode_filters(self, client_catalog, server_url):
        table = client_catalog.load_table((*NS, "lifecycle_tbl"))
        if table.current_snapshot() is None:
            pytest.skip("append test did not run first")

        resp_all = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/lifecycle_tbl",
            params={"snapshots": "all"},
        )
        resp_refs = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/lifecycle_tbl",
            params={"snapshots": "refs"},
        )
        all_ids = {
            s["snapshot-id"] for s in resp_all.json()["metadata"]["snapshots"]
        }
        refs_ids = {
            s["snapshot-id"] for s in resp_refs.json()["metadata"]["snapshots"]
        }
        assert refs_ids <= all_ids


class TestNativeRestParity:
    """CAT-79: complex types work identically on the native and REST paths."""

    def test_rest_created_complex_table_reads_via_native_path(
        self, catalyst_catalog, client_catalog
    ):
        """The UI's native schema view renders the REST-created complex table."""
        client_catalog.load_table((*NS, "lifecycle_tbl"))  # ensure it exists
        schema = catalyst_catalog.get_table_schema(f"{NS_PATH}.lifecycle_tbl")
        by_name = {f["name"]: f["type"] for f in schema}

        assert by_name["price"] == "decimal(10, 2)"
        assert by_name["tags"].startswith("list<")
        assert by_name["attrs"].startswith("map<")
        assert by_name["point"].startswith("struct<")

    def test_native_add_column_with_expanded_types_round_trips_to_rest(
        self, catalyst_catalog, client_catalog
    ):
        """The UI's add-column path (native API) creates types REST clients see."""
        catalyst_catalog.add_column(
            f"{NS_PATH}.lifecycle_tbl", "revenue", "decimal(38, 10)"
        )
        catalyst_catalog.add_column(f"{NS_PATH}.lifecycle_tbl", "event_t", "time")

        loaded = client_catalog.load_table((*NS, "lifecycle_tbl"))
        by_name = {f.name: str(f.field_type) for f in loaded.schema().fields}
        assert by_name["revenue"] == "decimal(38, 10)"
        assert by_name["event_t"] == "time"


class TestFormatVersion:
    """CAT-78: format-version selection at create + v3 gating."""

    def test_default_create_is_v2(self, client_catalog, server_url):
        client_catalog.create_table(
            (*NS, "fmt_default"),
            schema=Schema(NestedField(1, "id", LongType(), required=True)),
        )
        resp = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/fmt_default"
        )
        assert resp.json()["metadata"]["format-version"] == 2

    def test_v3_request_is_gated_400(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables",
            json={
                "name": "fmt_v3",
                "format-version": 3,
                "schema": {
                    "type": "struct",
                    "schema-id": 0,
                    "fields": [
                        {"id": 1, "name": "id", "required": True, "type": "long"}
                    ],
                },
            },
        )
        _assert_spec_error(resp, 400, "BadRequestException")
        assert "iceberg_v3_writes" in resp.json()["error"]["message"]


class TestOAuthBootstrap:
    """CAT-76: an engine configured with credential= bootstraps end-to-end."""

    def test_credential_bootstrap(self, server_url):
        import jwt as pyjwt
        from pyiceberg.catalog import load_catalog

        from tests.conformance.conftest import (
            CONFORMANCE_CLIENT_ID,
            CONFORMANCE_CLIENT_SECRET,
            CONFORMANCE_JWT_SECRET,
        )

        catalog = load_catalog(
            "oauth-conformance",
            **{
                "type": "rest",
                "uri": server_url,
                "credential": f"{CONFORMANCE_CLIENT_ID}:{CONFORMANCE_CLIENT_SECRET}",
            },
        )

        # The client fetched a real token from /v1/oauth/tokens; PyIceberg
        # attaches it via an AuthManager on the session
        auth_header = catalog._session.auth.auth_manager.auth_header() or ""
        assert auth_header.startswith("Bearer ")
        payload = pyjwt.decode(
            auth_header.removeprefix("Bearer "),
            CONFORMANCE_JWT_SECRET,
            algorithms=["HS256"],
            audience="authenticated",
        )
        assert payload["sub"] == "conformance-service-account"
        assert payload["exp"] - payload["iat"] == 3600

        # ...and normal catalog operations work with that session
        assert isinstance(catalog.list_namespaces(), list)

    def test_invalid_credential_is_oauth_error(self, server_url):
        resp = httpx.post(
            f"{server_url}/v1/oauth/tokens",
            data={
                "grant_type": "client_credentials",
                "client_id": "nobody",
                "client_secret": "sk_live_wrong",
            },
        )
        assert resp.status_code == 401
        body = resp.json()
        assert body["error"] == "invalid_client"
        assert "error_description" in body


# =============================================================================
# Error envelope per class (Phase 1.1 guard: never detail-wrapped)
# =============================================================================


class TestErrorEnvelope:
    def test_404_missing_table(self, server_url, client_catalog):
        resp = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/does_not_exist"
        )
        _assert_spec_error(resp, 404, "NoSuchTableException")

    def test_404_missing_namespace(self, server_url):
        resp = httpx.get(f"{server_url}/v1/catalyst/namespaces/no_such_ns")
        _assert_spec_error(resp, 404, "NoSuchNamespaceException")

    def test_409_duplicate_namespace(self, server_url, client_catalog):
        resp = httpx.post(
            f"{server_url}/v1/catalyst/namespaces",
            json={"namespace": list(NS)},
        )
        _assert_spec_error(resp, 409, "AlreadyExistsException")

    def test_400_invalid_namespace_component(self, server_url):
        # empty component violates baseline validation regardless of strict mode
        resp = httpx.delete(f"{server_url}/v1/catalyst/namespaces/bad..name")
        _assert_spec_error(resp, 400, "BadRequestException")

    def test_400_validation_error_not_422(self, server_url):
        resp = httpx.post(f"{server_url}/v1/catalyst/namespaces", json={})
        _assert_spec_error(resp, 400, "BadRequestException")

    def test_client_raises_typed_errors(self, client_catalog):
        """The RestCatalog client parses our errors into typed exceptions."""
        from pyiceberg.exceptions import NoSuchTableError

        with pytest.raises(NoSuchTableError):
            client_catalog.load_table((*NS, "definitely_missing"))

    def test_501_credential_refresh_without_sts(self, server_url):
        """CAT-287: loadCredentials exists but needs STS vending (off by default)."""
        resp = httpx.get(
            f"{server_url}/v1/catalyst/namespaces/{NS_PATH}/tables/any/credentials"
        )
        _assert_spec_error(resp, 501, "UnsupportedOperationException")
