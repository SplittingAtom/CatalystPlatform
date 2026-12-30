"""Unit tests for core/event_stream_access.py — GBAC stream filtering."""

from unittest.mock import MagicMock, patch

import pytest

from core.event_hub import STREAM_RETENTION
from core.event_stream_access import (
    STREAM_PUBLISH_ACCESS,
    STREAM_READ_ACCESS,
    filter_accessible_streams,
)
from models.auth import AccessLevel


def _make_user(*, is_super_admin=False, permissions=None):
    """Build a mock CurrentUser with given permissions."""
    user = MagicMock()
    user.is_super_admin = is_super_admin

    if permissions is None:
        permissions = {}

    def has_access(module, level):
        user_level = permissions.get(module, AccessLevel.NONE)
        return user_level >= level

    user.effective_permissions.has_access = has_access
    return user


class TestFilterAccessibleStreams:
    def test_super_admin_gets_all_streams(self):
        user = _make_user(is_super_admin=True)
        streams = ["events:catalog", "events:auth", "events:query"]
        result = filter_accessible_streams(streams, user, STREAM_READ_ACCESS)
        assert result == streams

    def test_user_with_catalog_reader_gets_catalog_stream(self):
        user = _make_user(permissions={"catalog": AccessLevel.READER})
        streams = ["events:catalog", "events:query"]
        result = filter_accessible_streams(streams, user, STREAM_READ_ACCESS)
        assert "events:catalog" in result
        assert "events:query" not in result

    def test_user_without_access_gets_empty(self):
        user = _make_user(permissions={})
        streams = ["events:catalog", "events:query"]
        result = filter_accessible_streams(streams, user, STREAM_READ_ACCESS)
        assert result == []

    def test_grant_on_unregistered_module_does_not_expose_stream(self):
        # A stale grant for a module missing from the registry must not
        # expose its event stream.
        user = _make_user(permissions={"catalog": AccessLevel.CONTRIBUTOR})
        seed_keys_without_catalog = frozenset(
            {"query", "logs", "scheduler", "configurations"}
        )
        with patch(
            "core.permissions._registry_module_keys",
            return_value=seed_keys_without_catalog,
        ):
            result = filter_accessible_streams(
                ["events:catalog"], user, STREAM_READ_ACCESS
            )
        assert result == []

    def test_unknown_stream_excluded(self):
        user = _make_user(is_super_admin=False, permissions={"catalog": AccessLevel.CONTRIBUTOR})
        streams = ["events:nonexistent"]
        result = filter_accessible_streams(streams, user, STREAM_READ_ACCESS)
        assert result == []

    def test_all_streams_have_read_access_defined(self):
        from core.event_hub import FIREHOSE_STREAM

        for stream in STREAM_RETENTION:
            if stream == FIREHOSE_STREAM:
                continue  # compositional rule, not a map entry
            assert stream in STREAM_READ_ACCESS, f"{stream} missing from STREAM_READ_ACCESS"

    def test_all_streams_have_publish_access_defined(self):
        from core.event_hub import FIREHOSE_STREAM

        from core.event_scope import WORKSPACE_SCOPED_STREAMS

        for stream in STREAM_RETENTION:
            if stream == FIREHOSE_STREAM:
                continue  # nobody publishes to the firehose directly
            if stream in WORKSPACE_SCOPED_STREAMS:
                # CAT-396: the Workspace an event claims decides who reads it,
                # so only the platform's own publishers write there.
                assert stream not in STREAM_PUBLISH_ACCESS
                continue
            assert stream in STREAM_PUBLISH_ACCESS, f"{stream} missing from STREAM_PUBLISH_ACCESS"

    def test_agent_streams_require_agents_module(self):
        for stream in ("agents:tasks", "agents:results", "agents:messages", "agents:status"):
            assert STREAM_READ_ACCESS[stream] == ("agents", AccessLevel.READER)
            assert STREAM_PUBLISH_ACCESS[stream] == ("agents", AccessLevel.CONTRIBUTOR)


class TestFirehoseAccess:
    """Compositional GBAC for events:all (decision D-4)."""

    def _all_read_permissions(self):
        """Permissions satisfying every entry in STREAM_READ_ACCESS."""
        perms = {}
        for module, level in STREAM_READ_ACCESS.values():
            current = perms.get(module, AccessLevel.NONE)
            perms[module] = max(current, level)
        return perms

    def test_super_admin_can_read_firehose(self):
        user = _make_user(is_super_admin=True)
        result = filter_accessible_streams(["events:all"], user, STREAM_READ_ACCESS)
        assert result == ["events:all"]

    def test_fully_privileged_user_can_read_firehose(self):
        # The intended agent identity: a fully-privileged non-super-admin
        # service account.
        user = _make_user(permissions=self._all_read_permissions())
        result = filter_accessible_streams(["events:all"], user, STREAM_READ_ACCESS)
        assert result == ["events:all"]

    def test_partially_privileged_user_cannot_read_firehose(self):
        perms = self._all_read_permissions()
        del perms["user_management"]  # missing events:auth access
        user = _make_user(permissions=perms)
        result = filter_accessible_streams(["events:all"], user, STREAM_READ_ACCESS)
        assert result == []

    def test_nobody_can_publish_to_firehose(self):
        user = _make_user(permissions=self._all_read_permissions())
        result = filter_accessible_streams(["events:all"], user, STREAM_PUBLISH_ACCESS)
        assert result == []

    def test_firehose_absent_from_publish_map(self):
        assert "events:all" not in STREAM_PUBLISH_ACCESS


class TestAuthStreamTier:
    """CAT-213: events:auth carries identity changes; reader is not enough."""

    def test_events_auth_read_requires_contributor(self):
        assert STREAM_READ_ACCESS["events:auth"] == (
            "user_management", AccessLevel.CONTRIBUTOR)

    def test_reader_cannot_read_auth_stream(self):
        user = _make_user(permissions={"user_management": AccessLevel.READER})
        assert filter_accessible_streams(
            ["events:auth"], user, STREAM_READ_ACCESS) == []

    def test_contributor_can_read_auth_stream(self):
        user = _make_user(permissions={"user_management": AccessLevel.CONTRIBUTOR})
        assert filter_accessible_streams(
            ["events:auth"], user, STREAM_READ_ACCESS) == ["events:auth"]
