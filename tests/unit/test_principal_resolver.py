"""Shield policy resolvers bound to a principal (core.data_policies.principal)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.data_policies.models import MaskingDirective, RowFilterDirective
from core.data_policies.principal import (
    PolicyEngineUnavailable,
    Viewer,
    resolver_for_owner,
    resolver_for_user,
    viewer_of,
)

TABLES = frozenset({"c.n.t"})


def _user(active=True, admin=False):
    return SimpleNamespace(
        id=uuid4(), email="u@x", is_active=active, is_super_admin=admin,
        groups=[SimpleNamespace(id="g1", name="analysts")],
    )


def _client(allowed=True):
    client = MagicMock()
    client.evaluate_with_masking.return_value = (
        [SimpleNamespace(table="c.n.t", allowed=allowed, denial_reason=None)],
        [MaskingDirective(table="c.n.t", column="ssn", function="redact", config={}, matched_policy="p")],
        [RowFilterDirective(table="c.n.t", expression="region = 'east'", matched_policy="p")],
    )
    return client


@pytest.fixture
def policies_on():
    with patch("config.settings.is_feature_enabled", return_value=True):
        yield


class TestResolverForUser:
    def test_evaluates_as_the_user(self, policies_on):
        user = _user()
        client = _client()
        with patch("core.data_policies.client.get_shield_client", return_value=client):
            policies = resolver_for_user(user)(TABLES)
        kwargs = client.evaluate_with_masking.call_args.kwargs
        assert kwargs["user_id"] == str(user.id) and kwargs["user_groups"] == ["g1"]
        assert policies["c.n.t"].row_filters == ("region = 'east'",)
        assert viewer_of(resolver_for_user(user)) == Viewer(str(user.id), frozenset({"g1"}))

    def test_denied(self, policies_on):
        with patch("core.data_policies.client.get_shield_client", return_value=_client(False)), \
             pytest.raises(PermissionError):
            resolver_for_user(_user())(TABLES)

    def test_shield_failure_fails_closed(self, policies_on):
        client = MagicMock()
        client.evaluate_with_masking.side_effect = ConnectionError("down")
        with patch("core.data_policies.client.get_shield_client", return_value=client), \
             patch("config.settings.is_shield_fail_open", return_value=False), \
             pytest.raises(PolicyEngineUnavailable):
            resolver_for_user(_user())(TABLES)

    def test_policies_flag_off_means_no_policies(self):
        with patch("config.settings.is_feature_enabled", return_value=False):
            assert resolver_for_user(_user())(TABLES) == {}


class TestResolverForOwner:
    def test_loads_owner_at_first_use(self, policies_on):
        user = _user()
        loader = MagicMock(return_value=user)
        resolver = resolver_for_owner(user.id, load_user=loader)
        loader.assert_not_called()
        with patch("core.data_policies.client.get_shield_client", return_value=_client()):
            assert "c.n.t" in resolver(TABLES)
            resolver(TABLES)
        loader.assert_called_once_with(str(user.id))
        assert resolver.viewer.group_ids == frozenset({"g1"})

    @pytest.mark.parametrize("loaded", [None, _user(active=False)])
    def test_unknown_or_inactive_owner_fails_closed(self, policies_on, loaded):
        resolver = resolver_for_owner(uuid4(), load_user=lambda _id: loaded)
        with pytest.raises(PermissionError):
            resolver(TABLES)

    def test_no_owner_fails_closed(self, policies_on):
        with pytest.raises(PermissionError, match="no owner"):
            resolver_for_owner(None)(TABLES)
        assert viewer_of(resolver_for_owner(None)) is None

    def test_no_owner_without_policies_is_allowed(self):
        with patch("config.settings.is_feature_enabled", return_value=False):
            assert resolver_for_owner(None)(TABLES) == {}


class TestAccessDenialSemantics:
    """L2: a table missing from Shield's answer is denied (access_denial)."""

    def _client(self, results):
        client = MagicMock()
        client.evaluate_with_masking.return_value = (results, [], [])
        return client

    def test_missing_table_is_denied(self, policies_on):
        client = self._client([SimpleNamespace(table="c.n.t", allowed=True, denial_reason=None)])
        with patch("core.data_policies.client.get_shield_client", return_value=client), \
             pytest.raises(PermissionError, match="c.n.other"):
            resolver_for_user(_user())(frozenset({"c.n.t", "c.n.other"}))

    def test_empty_answer_is_denied(self, policies_on):
        with patch("core.data_policies.client.get_shield_client", return_value=self._client([])), \
             pytest.raises(PermissionError):
            resolver_for_user(_user())(TABLES)

    def test_case_insensitive_match_is_allowed(self, policies_on):
        client = self._client([SimpleNamespace(table="C.N.T", allowed=True, denial_reason=None)])
        with patch("core.data_policies.client.get_shield_client", return_value=client):
            assert resolver_for_user(_user())(TABLES) == {}
