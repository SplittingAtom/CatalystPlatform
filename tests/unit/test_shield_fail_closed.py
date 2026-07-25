"""Regression tests for the Shield fail-closed fix (CAT-118).

Before: any Shield failure on the query hot path returned ([], []) — NO masking,
NO row filters — silently leaking unmasked/unfiltered data. Now the query FAILS
CLOSED (blocked) by default; operators may opt back into fail-open via the
SHIELD_FAIL_OPEN env var.
"""

import os
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api.routes import query as query_mod


class TestOnShieldFailure:
    def test_fails_closed_by_default(self):
        """Default (SHIELD_FAIL_OPEN unset) -> block the query with a 503."""
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SHIELD_FAIL_OPEN", None)
            with pytest.raises(HTTPException) as ei:
                query_mod._on_shield_failure(RuntimeError("shield down"))
            assert ei.value.status_code == 503
            assert "unmasked" in ei.value.detail.lower()

    def test_fail_open_opt_in_returns_no_directives(self):
        """SHIELD_FAIL_OPEN=true -> legacy behavior: allow with no policies."""
        with patch.dict(os.environ, {"SHIELD_FAIL_OPEN": "true"}):
            masking, row_filters = query_mod._on_shield_failure(RuntimeError("down"))
            assert masking == []
            assert row_filters == []

    @pytest.mark.parametrize("val", ["false", "0", "no", ""])
    def test_non_truthy_values_fail_closed(self, val):
        with patch.dict(os.environ, {"SHIELD_FAIL_OPEN": val}):
            with pytest.raises(HTTPException):
                query_mod._on_shield_failure(RuntimeError("down"))


class TestCheckPoliciesFailClosed:
    """End-to-end at the helper level: a failing Shield client blocks the query."""

    def _fake_user_request(self):
        from unittest.mock import MagicMock

        req = MagicMock()
        user = MagicMock()
        user.id = "u1"
        user.groups = []
        user.email = "u@example.com"
        user.is_super_admin = False
        req.state.user = user
        return req

    # Note: the SQL path (_check_data_policies_with_masking) first extracts table
    # references from the SQL via the catalog (needs a DB), so it is exercised at
    # integration level, not here. Both _check_* helpers route their Shield-failure
    # branch through the same _on_shield_failure, covered directly above.

    def test_table_path_fails_closed_when_shield_errors(self):
        req = self._fake_user_request()
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client") as gc, \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SHIELD_FAIL_OPEN", None)
            gc.return_value.evaluate_with_masking.side_effect = TimeoutError("slow")
            with pytest.raises(HTTPException) as ei:
                query_mod._check_table_policies_with_masking("a.b.c", req)
            assert ei.value.status_code == 503

    def test_permission_denied_still_raises_403_not_503(self):
        """A genuine table-level deny must remain a PermissionError (403), not the
        503 fail-closed path — the fix must not swallow real access denials."""
        req = self._fake_user_request()
        denied = type("R", (), {"allowed": False, "table": "a.b.c", "denial_reason": "no"})()
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client") as gc:
            gc.return_value.evaluate_with_masking.return_value = ([denied], [], [])
            with pytest.raises(PermissionError):
                query_mod._check_table_policies_with_masking("a.b.c", req)
