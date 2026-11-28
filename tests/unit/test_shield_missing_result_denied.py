"""L7(b) (security review wave 1): a table missing from Shield's answer is
denied (fail closed), matching rust-flight's ``shield_denied_tables``.

Shield's /evaluate answers every requested table, in request order, with
``table`` = the identifier as sent (shield/api/evaluate.go), so requiring an
explicit ``allowed=true`` per table does not deny normal traffic.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from api.routes import query as query_mod
from core.data_policies.access import access_denial
from core.data_policies.models import EvalResult


def _ok(table):
    return EvalResult(table=table, allowed=True, matched_policy="p")


def _deny(table, reason="blocked"):
    return EvalResult(table=table, allowed=False, denial_reason=reason)


class TestAccessDenial:
    def test_all_answered_and_allowed(self):
        assert access_denial(["c.n.a", "c.n.b"], [_ok("c.n.a"), _ok("c.n.b")]) is None

    def test_match_is_case_insensitive(self):
        assert access_denial(["c.n.a"], [_ok("C.N.A")]) is None

    def test_missing_table_is_denied(self):
        message = access_denial(["c.n.a", "c.n.b"], [_ok("c.n.a")])
        assert message is not None and "c.n.b" in message and "c.n.a," not in message

    def test_empty_answer_denies_everything(self):
        assert "c.n.a" in access_denial(["c.n.a"], [])

    def test_explicit_denial_keeps_its_reason(self):
        message = access_denial(["c.n.a"], [_deny("c.n.a", "PII tier")])
        assert "c.n.a" in message and "PII tier" in message

    def test_unevaluable_identifier_is_denied(self):
        # Shield cannot evaluate a non catalog.namespace.table id (the client
        # skips it); rust denies it, so does Python now.
        assert "bare.table" in access_denial(["bare.table"], [])


def _request():
    user = SimpleNamespace(id="u1", groups=[], email="u@example.com", is_super_admin=False)
    return SimpleNamespace(state=SimpleNamespace(user=user))


class TestRoutesFailClosed:
    def _client(self, results):
        client = MagicMock()
        client.evaluate_with_masking.return_value = (results, [], [])
        return client

    def test_table_path_denies_a_table_shield_did_not_answer(self):
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client", return_value=self._client([])):
            with pytest.raises(PermissionError):
                query_mod._check_table_policies_with_masking("c.n.t", _request())

    def test_resolver_denies_a_partially_answered_query(self):
        resolve = query_mod._policy_resolver(_request())
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client",
                   return_value=self._client([_ok("c.n.a")])):
            with pytest.raises(PermissionError) as exc:
                resolve(frozenset({"c.n.a", "c.n.b"}))
        assert "c.n.b" in str(exc.value)

    def test_fully_answered_query_is_allowed(self):
        resolve = query_mod._policy_resolver(_request())
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client",
                   return_value=self._client([_ok("c.n.a"), _ok("c.n.b")])):
            assert resolve(frozenset({"c.n.a", "c.n.b"})) == {}

    def test_sql_path_denies_a_table_shield_did_not_answer(self):
        catalog = MagicMock()
        catalog.list_namespaces.return_value = ["c.n"]
        catalog.list_tables.return_value = ["t"]
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch.object(query_mod, "get_catalog", return_value=catalog), \
             patch("core.data_policies.client.get_shield_client", return_value=self._client([])):
            with pytest.raises(PermissionError):
                query_mod._check_data_policies_with_masking("SELECT * FROM c.n.t", _request())
