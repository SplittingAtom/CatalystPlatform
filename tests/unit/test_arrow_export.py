"""Unit tests for the Arrow IPC export endpoint."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pyarrow.ipc as ipc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.auth import AccessLevel, PermissionMatrix

from api.routes.arrow_export import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    _IDENTIFIER_RE,
    router,
)


class TestIdentifierRegex:
    """Tests for the three-part identifier validation regex."""

    @pytest.mark.parametrize("identifier", [
        "baseball.mlb.batting",
        "sales.bronze.orders",
        "a.b.c",
        "catalog1.ns_raw.table_name",
    ])
    def test_valid_identifiers(self, identifier):
        assert _IDENTIFIER_RE.match(identifier) is not None

    @pytest.mark.parametrize("identifier", [
        "twoParts.only",
        "four.parts.here.extra",
        "UPPER.case.bad",
        "1starts.with.number",
        "has spaces.in.name",
        "has-dashes.in.name",
        "",
        "a.b.",
        ".a.b",
    ])
    def test_invalid_identifiers(self, identifier):
        assert _IDENTIFIER_RE.match(identifier) is None


class TestLimits:
    """Test default and max limit constants."""

    def test_default_limit(self):
        assert DEFAULT_LIMIT == 100_000

    def test_max_limit(self):
        assert MAX_LIMIT == 1_000_000


class TestArrowExportEndpoint:
    """Tests using an isolated FastAPI app with the arrow_export router."""

    @pytest.fixture
    def app(self):
        """FastAPI app with the arrow_export router mounted."""
        application = FastAPI()
        application.include_router(router)

        @application.middleware("http")
        async def inject_user(request, call_next):
            request.state.user = SimpleNamespace(
                id="test-user",
                email="test@example.com",
                is_super_admin=False,
                groups=[],
                effective_permissions=PermissionMatrix({"query": AccessLevel.READER}),
            )
            return await call_next(request)

        return application

    @patch("api.routes.arrow_export.is_feature_enabled", return_value=False)
    def test_feature_flag_disabled_returns_404(self, mock_flag, app):
        client = TestClient(app)
        resp = client.get("/export/arrow?type=table&identifier=a.b.c")
        assert resp.status_code == 404
        assert "not enabled" in resp.json()["detail"]

    @patch("api.routes.arrow_export.is_feature_enabled", return_value=True)
    def test_invalid_type_returns_400(self, mock_flag, app):
        client = TestClient(app)
        resp = client.get("/export/arrow?type=catalog&identifier=a.b.c")
        assert resp.status_code == 400
        assert "table" in resp.json()["detail"] or "view" in resp.json()["detail"]

    @patch("api.routes.arrow_export.is_feature_enabled", return_value=True)
    def test_invalid_identifier_returns_400(self, mock_flag, app):
        client = TestClient(app)
        resp = client.get("/export/arrow?type=table&identifier=bad-format")
        assert resp.status_code == 400
        assert "three-part" in resp.json()["detail"]

    @patch("api.routes.arrow_export.is_feature_enabled", return_value=True)
    @patch("api.routes.query._check_query_rate_limit")
    @patch("api.routes.query._check_data_policies_with_masking", return_value=([], []))
    @patch("api.routes.query._audit_query")
    @patch("api.routes.arrow_export.query_sql")
    def test_successful_export_returns_arrow_ipc(
        self, mock_query, mock_audit, mock_policies, mock_rate, mock_flag, app
    ):
        table = pa.table({"id": [1, 2, 3], "name": ["a", "b", "c"]})
        mock_query.return_value = table

        client = TestClient(app)
        resp = client.get("/export/arrow?type=table&identifier=test.ns.tbl&limit=10")

        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/vnd.apache.arrow.file"
        assert "attachment" in resp.headers["content-disposition"]
        assert "test.ns.tbl.arrow" in resp.headers["content-disposition"]

        # Verify the response is valid Arrow IPC
        reader = ipc.open_file(pa.BufferReader(resp.content))
        result = reader.read_all()
        assert result.num_rows == 3
        assert result.column_names == ["id", "name"]

    @patch("api.routes.arrow_export.is_feature_enabled", return_value=True)
    @patch("api.routes.query._check_query_rate_limit")
    @patch("api.routes.query._evaluate_table_policies")
    @patch("api.routes.query._audit_query")
    @patch("api.routes.arrow_export.query_sql")
    def test_policy_denial_returns_403(
        self, mock_query, mock_audit, mock_policies, mock_rate, mock_flag, app
    ):
        # CAT-216: core.query resolves policies for the tables it registers.
        mock_policies.side_effect = PermissionError("Access denied to table(s): test.ns.tbl")
        mock_query.side_effect = (
            lambda catalog, sql, policy_resolver: policy_resolver(frozenset({"test.ns.tbl"}))
        )

        client = TestClient(app)
        resp = client.get("/export/arrow?type=table&identifier=test.ns.tbl")

        assert resp.status_code == 403
        assert "Access denied" in resp.json()["detail"]

    @patch("api.routes.arrow_export.is_feature_enabled", return_value=True)
    @patch("api.routes.query._check_query_rate_limit")
    @patch("api.routes.query._check_data_policies_with_masking", return_value=([], []))
    @patch("api.routes.query._audit_query")
    @patch("api.routes.arrow_export.query_sql")
    def test_limit_is_applied_in_sql(
        self, mock_query, mock_audit, mock_policies, mock_rate, mock_flag, app
    ):
        table = pa.table({"x": [1]})
        mock_query.return_value = table

        client = TestClient(app)
        client.get("/export/arrow?type=view&identifier=a.b.c&limit=500")

        # Verify the SQL passed to query_sql contains LIMIT 500 and the identifier
        assert mock_query.called
        call_args = mock_query.call_args
        sql_arg = call_args[0][1]  # second positional arg is SQL
        assert "LIMIT 500" in sql_arg
        assert "a.b.c" in sql_arg
