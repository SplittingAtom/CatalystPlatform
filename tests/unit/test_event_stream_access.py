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
        for stream in STREAM_RETENTION:
            assert stream in STREAM_READ_ACCESS, f"{stream} missing from STREAM_READ_ACCESS"

    def test_all_streams_have_publish_access_defined(self):
        for stream in STREAM_RETENTION:
            assert stream in STREAM_PUBLISH_ACCESS, f"{stream} missing from STREAM_PUBLISH_ACCESS"
