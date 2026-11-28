"""Unit tests for core/data_policies/client.py — Shield HTTP client."""

from unittest.mock import MagicMock, patch

import httpx
import pytest

from core.data_policies.client import ShieldClient, get_shield_client
from core.data_policies.models import (
    DataPolicy,
    MaskingDirective,
    PolicyCreate,
    PolicyUpdate,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

EVAL_ALLOWED = {
    "results": [{"table": "c.n.t", "allowed": True}],
    "masking": [],
}

EVAL_DENIED = {
    "results": [
        {"table": "c.n.t", "allowed": False, "denial_reason": "blocked by policy-1"}
    ],
    "masking": [],
}

EVAL_WITH_MASKING = {
    "results": [{"table": "c.n.t", "allowed": True}],
    "masking": [
        {
            "table": "c.n.t",
            "column": "email",
            "function": "redact",
            "config": {},
            "matched_policy": "policy-1",
        }
    ],
}

POLICY_DICT = {
    "id": "p-1",
    "name": "test policy",
    "policy_type": "access",
    "catalog_pattern": "*",
    "namespace_pattern": "*",
    "table_pattern": "*",
    "effect": "deny",
    "priority": 0,
    "is_enabled": True,
}

AUDIT_RESPONSE = {
    "entries": [
        {
            "id": 1,
            "user_id": "u-1",
            "effect": "allow",
            "evaluated_at": "2025-01-01T00:00:00",
        }
    ],
    "total": 1,
    "limit": 100,
    "offset": 0,
}


def _mock_response(json_data=None, status_code=200):
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.json.return_value = json_data
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=resp
        )
    return resp


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_http():
    """Patch httpx.Client so no real HTTP calls are made."""
    with patch("core.data_policies.client.httpx.Client") as cls:
        mock_client = MagicMock()
        cls.return_value = mock_client
        yield mock_client


@pytest.fixture()
def client(mock_http):
    return ShieldClient(base_url="http://shield:8818", timeout=2.0)


# ===========================================================================
# Constructor / Singleton
# ===========================================================================


class TestShieldClientInit:
    def test_strips_trailing_slash(self, mock_http):
        c = ShieldClient(base_url="http://shield:8818/")
        assert c.base_url == "http://shield:8818"

    def test_stores_timeout(self, mock_http):
        c = ShieldClient(timeout=10.0)
        assert c.timeout == 10.0

    def test_close_delegates_to_httpx(self, client, mock_http):
        client.close()
        mock_http.close.assert_called_once()


class TestGetShieldClient:
    def test_returns_singleton(self, mock_http):
        import core.data_policies.client as mod

        mod._shield_client = None
        c1 = get_shield_client()
        c2 = get_shield_client()
        assert c1 is c2
        mod._shield_client = None  # cleanup

    def test_reads_env_vars(self, mock_http):
        import core.data_policies.client as mod

        mod._shield_client = None
        with patch.dict("os.environ", {"SHIELD_URL": "http://custom:9999", "SHIELD_TIMEOUT": "12"}):
            c = get_shield_client()
            assert c.base_url == "http://custom:9999"
            assert c.timeout == 12.0
        mod._shield_client = None

    def test_uses_defaults_without_env(self, mock_http):
        import core.data_policies.client as mod

        mod._shield_client = None
        with patch.dict("os.environ", {}, clear=True):
            c = get_shield_client()
            assert c.base_url == "http://localhost:8818"
            assert c.timeout == 5.0
        mod._shield_client = None


# ===========================================================================
# evaluate
# ===========================================================================


class TestEvaluate:
    def test_returns_eval_results(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_ALLOWED)

        results = client.evaluate("u-1", ["g-1"], False, ["c.n.t"])

        assert len(results) == 1
        assert results[0].table == "c.n.t"
        assert results[0].allowed is True

    def test_posts_to_evaluate_endpoint(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_ALLOWED)

        client.evaluate("u-1", [], False, ["c.n.t"])

        mock_http.post.assert_called_once()
        args, kwargs = mock_http.post.call_args
        assert args[0] == "/evaluate"

    def test_sends_correct_request_body(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_ALLOWED)

        client.evaluate("u-1", ["g-1", "g-2"], True, ["cat.ns.tbl"])

        body = mock_http.post.call_args[1]["json"]
        assert body["user_id"] == "u-1"
        assert body["user_groups"] == ["g-1", "g-2"]
        assert body["is_super_admin"] is True
        assert len(body["tables"]) == 1
        assert body["tables"][0] == {"catalog": "cat", "namespace": "ns", "table": "tbl"}

    def test_skips_invalid_identifiers(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_ALLOWED)

        client.evaluate("u-1", [], False, ["invalid", "c.n.t"])

        body = mock_http.post.call_args[1]["json"]
        assert len(body["tables"]) == 1

    def test_returns_empty_when_all_identifiers_invalid(self, client, mock_http):
        results = client.evaluate("u-1", [], False, ["bad", "also-bad"])

        assert results == []
        mock_http.post.assert_not_called()

    def test_returns_empty_for_empty_identifiers(self, client, mock_http):
        results = client.evaluate("u-1", [], False, [])

        assert results == []
        mock_http.post.assert_not_called()

    def test_raises_on_http_error(self, client, mock_http):
        mock_http.post.return_value = _mock_response(status_code=500)

        with pytest.raises(httpx.HTTPStatusError):
            client.evaluate("u-1", [], False, ["c.n.t"])

    def test_multiple_tables(self, client, mock_http):
        response_data = {
            "results": [
                {"table": "c.n.t1", "allowed": True},
                {"table": "c.n.t2", "allowed": False, "denial_reason": "denied"},
            ],
            "masking": [],
        }
        mock_http.post.return_value = _mock_response(response_data)

        results = client.evaluate("u-1", [], False, ["c.n.t1", "c.n.t2"])

        assert len(results) == 2
        assert results[0].allowed is True
        assert results[1].allowed is False


# ===========================================================================
# check_table_access
# ===========================================================================


class TestCheckTableAccess:
    def test_passes_when_all_allowed(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_ALLOWED)

        # Should not raise
        client.check_table_access("u-1", [], False, ["c.n.t"])

    def test_raises_permission_error_when_denied(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_DENIED)

        with pytest.raises(PermissionError, match="Access denied"):
            client.check_table_access("u-1", [], False, ["c.n.t"])

    def test_error_message_includes_table_name(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_DENIED)

        with pytest.raises(PermissionError, match="c.n.t"):
            client.check_table_access("u-1", [], False, ["c.n.t"])

    def test_error_message_includes_denial_reason(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_DENIED)

        with pytest.raises(PermissionError, match="blocked by policy-1"):
            client.check_table_access("u-1", [], False, ["c.n.t"])

    def test_default_reason_when_none_provided(self, client, mock_http):
        data = {
            "results": [{"table": "c.n.t", "allowed": False}],
            "masking": [],
        }
        mock_http.post.return_value = _mock_response(data)

        with pytest.raises(PermissionError, match="Access denied to c.n.t"):
            client.check_table_access("u-1", [], False, ["c.n.t"])

    def test_mixed_allowed_and_denied(self, client, mock_http):
        data = {
            "results": [
                {"table": "c.n.t1", "allowed": True},
                {"table": "c.n.t2", "allowed": False, "denial_reason": "nope"},
            ],
            "masking": [],
        }
        mock_http.post.return_value = _mock_response(data)

        with pytest.raises(PermissionError, match="c.n.t2"):
            client.check_table_access("u-1", [], False, ["c.n.t1", "c.n.t2"])

    def test_table_missing_from_answer_is_denied(self, client, mock_http):
        data = {"results": [{"table": "c.n.t1", "allowed": True}], "masking": []}
        mock_http.post.return_value = _mock_response(data)

        with pytest.raises(PermissionError, match="c.n.t2"):
            client.check_table_access("u-1", [], False, ["c.n.t1", "c.n.t2"])


# ===========================================================================
# evaluate_with_masking
# ===========================================================================


class TestEvaluateWithMasking:
    def test_returns_results_and_masking(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_WITH_MASKING)

        results, masking, row_filters = client.evaluate_with_masking("u-1", [], False, ["c.n.t"])

        assert len(results) == 1
        assert results[0].allowed is True
        assert len(masking) == 1
        assert masking[0].column == "email"
        assert masking[0].function == "redact"
        assert row_filters == []

    def test_returns_empty_tuples_for_no_tables(self, client, mock_http):
        results, masking, row_filters = client.evaluate_with_masking("u-1", [], False, [])

        assert results == []
        assert masking == []
        assert row_filters == []

    def test_returns_empty_tuples_for_invalid_tables(self, client, mock_http):
        results, masking, row_filters = client.evaluate_with_masking("u-1", [], False, ["bad"])

        assert results == []
        assert masking == []
        assert row_filters == []
        mock_http.post.assert_not_called()

    def test_skips_invalid_identifiers(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_WITH_MASKING)

        client.evaluate_with_masking("u-1", [], False, ["bad", "c.n.t"])

        body = mock_http.post.call_args[1]["json"]
        assert len(body["tables"]) == 1

    def test_empty_masking_list(self, client, mock_http):
        mock_http.post.return_value = _mock_response(EVAL_ALLOWED)

        results, masking, row_filters = client.evaluate_with_masking("u-1", [], False, ["c.n.t"])

        assert masking == []
        assert row_filters == []


# ===========================================================================
# Policy CRUD
# ===========================================================================


class TestListPolicies:
    def test_returns_policies(self, client, mock_http):
        mock_http.get.return_value = _mock_response([POLICY_DICT])

        policies = client.list_policies()

        assert len(policies) == 1
        assert policies[0].id == "p-1"
        assert policies[0].name == "test policy"

    def test_calls_get_policies(self, client, mock_http):
        mock_http.get.return_value = _mock_response([])

        client.list_policies()

        mock_http.get.assert_called_once()
        assert mock_http.get.call_args[0][0] == "/policies"

    def test_passes_auth_token(self, client, mock_http):
        mock_http.get.return_value = _mock_response([])

        client.list_policies(auth_token="tok-123")

        headers = mock_http.get.call_args[1]["headers"]
        assert headers["Authorization"] == "Bearer tok-123"

    def test_no_auth_header_without_token(self, client, mock_http):
        mock_http.get.return_value = _mock_response([])

        client.list_policies()

        headers = mock_http.get.call_args[1]["headers"]
        assert headers == {}

    def test_empty_list(self, client, mock_http):
        mock_http.get.return_value = _mock_response([])

        assert client.list_policies() == []


class TestGetPolicy:
    def test_returns_policy(self, client, mock_http):
        mock_http.get.return_value = _mock_response(POLICY_DICT)

        policy = client.get_policy("p-1")

        assert policy.id == "p-1"

    def test_calls_correct_endpoint(self, client, mock_http):
        mock_http.get.return_value = _mock_response(POLICY_DICT)

        client.get_policy("p-42")

        assert mock_http.get.call_args[0][0] == "/policies/p-42"

    def test_raises_on_404(self, client, mock_http):
        mock_http.get.return_value = _mock_response(status_code=404)

        with pytest.raises(httpx.HTTPStatusError):
            client.get_policy("nonexistent")


class TestCreatePolicy:
    def test_returns_created_policy(self, client, mock_http):
        mock_http.post.return_value = _mock_response(POLICY_DICT)
        policy_create = PolicyCreate(name="test policy")

        result = client.create_policy(policy_create)

        assert result.id == "p-1"

    def test_posts_to_policies_endpoint(self, client, mock_http):
        mock_http.post.return_value = _mock_response(POLICY_DICT)
        policy_create = PolicyCreate(name="test policy")

        client.create_policy(policy_create)

        args, kwargs = mock_http.post.call_args
        assert args[0] == "/policies"

    def test_sends_policy_body(self, client, mock_http):
        mock_http.post.return_value = _mock_response(POLICY_DICT)
        policy_create = PolicyCreate(name="new policy", effect="deny", priority=5)

        client.create_policy(policy_create)

        body = mock_http.post.call_args[1]["json"]
        assert body["name"] == "new policy"
        assert body["effect"] == "deny"
        assert body["priority"] == 5

    def test_passes_auth_token(self, client, mock_http):
        mock_http.post.return_value = _mock_response(POLICY_DICT)

        client.create_policy(PolicyCreate(name="x"), auth_token="tok")

        headers = mock_http.post.call_args[1]["headers"]
        assert headers["Authorization"] == "Bearer tok"


class TestUpdatePolicy:
    def test_returns_updated_policy(self, client, mock_http):
        mock_http.put.return_value = _mock_response(POLICY_DICT)

        result = client.update_policy("p-1", PolicyUpdate(name="updated"))

        assert result.id == "p-1"

    def test_puts_to_correct_endpoint(self, client, mock_http):
        mock_http.put.return_value = _mock_response(POLICY_DICT)

        client.update_policy("p-99", PolicyUpdate(priority=10))

        assert mock_http.put.call_args[0][0] == "/policies/p-99"

    def test_excludes_none_fields(self, client, mock_http):
        mock_http.put.return_value = _mock_response(POLICY_DICT)

        client.update_policy("p-1", PolicyUpdate(name="updated"))

        body = mock_http.put.call_args[1]["json"]
        assert body["name"] == "updated"
        assert "priority" not in body
        assert "effect" not in body


class TestDeletePolicy:
    def test_calls_delete(self, client, mock_http):
        mock_http.delete.return_value = _mock_response()

        client.delete_policy("p-1")

        assert mock_http.delete.call_args[0][0] == "/policies/p-1"

    def test_passes_auth_token(self, client, mock_http):
        mock_http.delete.return_value = _mock_response()

        client.delete_policy("p-1", auth_token="tok")

        headers = mock_http.delete.call_args[1]["headers"]
        assert headers["Authorization"] == "Bearer tok"

    def test_raises_on_http_error(self, client, mock_http):
        mock_http.delete.return_value = _mock_response(status_code=403)

        with pytest.raises(httpx.HTTPStatusError):
            client.delete_policy("p-1")


# ===========================================================================
# Audit Log
# ===========================================================================


class TestGetAuditLog:
    def test_returns_audit_response(self, client, mock_http):
        mock_http.get.return_value = _mock_response(AUDIT_RESPONSE)

        result = client.get_audit_log()

        assert result.total == 1
        assert len(result.entries) == 1
        assert result.entries[0].user_id == "u-1"

    def test_calls_audit_endpoint(self, client, mock_http):
        mock_http.get.return_value = _mock_response(AUDIT_RESPONSE)

        client.get_audit_log()

        assert mock_http.get.call_args[0][0] == "/audit"

    def test_passes_default_params(self, client, mock_http):
        mock_http.get.return_value = _mock_response(AUDIT_RESPONSE)

        client.get_audit_log()

        params = mock_http.get.call_args[1]["params"]
        assert params["limit"] == 100
        assert params["offset"] == 0
        assert "user_id" not in params
        assert "table_identifier" not in params

    def test_passes_filter_params(self, client, mock_http):
        mock_http.get.return_value = _mock_response(AUDIT_RESPONSE)

        client.get_audit_log(
            user_id="u-1", table_identifier="c.n.t", limit=10, offset=20
        )

        params = mock_http.get.call_args[1]["params"]
        assert params["user_id"] == "u-1"
        assert params["table_identifier"] == "c.n.t"
        assert params["limit"] == 10
        assert params["offset"] == 20

    def test_passes_auth_token(self, client, mock_http):
        mock_http.get.return_value = _mock_response(AUDIT_RESPONSE)

        client.get_audit_log(auth_token="tok")

        headers = mock_http.get.call_args[1]["headers"]
        assert headers["Authorization"] == "Bearer tok"


# ===========================================================================
# Cache
# ===========================================================================


class TestInvalidateCache:
    def test_posts_to_cache_invalidate(self, client, mock_http):
        mock_http.post.return_value = _mock_response()

        client.invalidate_cache()

        assert mock_http.post.call_args[0][0] == "/cache/invalidate"

    def test_passes_auth_token(self, client, mock_http):
        mock_http.post.return_value = _mock_response()

        client.invalidate_cache(auth_token="tok")

        headers = mock_http.post.call_args[1]["headers"]
        assert headers["Authorization"] == "Bearer tok"

    def test_raises_on_http_error(self, client, mock_http):
        mock_http.post.return_value = _mock_response(status_code=500)

        with pytest.raises(httpx.HTTPStatusError):
            client.invalidate_cache()


# ===========================================================================
# Health
# ===========================================================================


class TestHealthCheck:
    def test_returns_json_on_success(self, client, mock_http):
        mock_http.get.return_value = _mock_response({"status": "healthy"})

        result = client.health_check()

        assert result == {"status": "healthy"}

    def test_calls_health_endpoint(self, client, mock_http):
        mock_http.get.return_value = _mock_response({"status": "healthy"})

        client.health_check()

        assert mock_http.get.call_args[0][0] == "/health"

    def test_returns_unhealthy_on_connection_error(self, client, mock_http):
        mock_http.get.side_effect = httpx.ConnectError("refused")

        result = client.health_check()

        assert result["status"] == "unhealthy"
        assert "refused" in result["error"]

    def test_returns_unhealthy_on_http_error(self, client, mock_http):
        resp = _mock_response(status_code=503)
        mock_http.get.return_value = resp

        result = client.health_check()

        assert result["status"] == "unhealthy"

    def test_returns_unhealthy_on_timeout(self, client, mock_http):
        mock_http.get.side_effect = httpx.ReadTimeout("timed out")

        result = client.health_check()

        assert result["status"] == "unhealthy"
        assert "timed out" in result["error"]


# ===========================================================================
# _auth_headers
# ===========================================================================


class TestAuthHeaders:
    def test_with_token(self, client):
        assert client._auth_headers("my-token") == {
            "Authorization": "Bearer my-token"
        }

    def test_without_token(self, client):
        assert client._auth_headers(None) == {}

    def test_empty_string_is_truthy(self, client):
        # Empty string is falsy in Python, so no header
        assert client._auth_headers("") == {}
