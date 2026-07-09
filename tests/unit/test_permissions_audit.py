"""Unit tests for permission-denied audit logging in api/middleware/permissions.py."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from prometheus_client import REGISTRY

import api.middleware.permissions as permissions_middleware
from api.middleware.permissions import _log_permission_denied
from core.permissions import ANONYMOUS_USER
from models.auth import AccessLevel


FAKE_CONN = "postgresql://test:test@localhost:5432/test"


def _make_request() -> SimpleNamespace:
    return SimpleNamespace(client=SimpleNamespace(host="10.0.0.1"))


def _failure_count(event_type: str) -> float:
    value = REGISTRY.get_sample_value(
        "catalyst_auth_audit_write_failures_total",
        {"event_type": event_type},
    )
    return value or 0.0


def _reset_repo_cache():
    permissions_middleware._audit_repo = None
    permissions_middleware._audit_repo_conn_string = None


class TestAuditRepositoryReuse:
    def test_repository_constructed_once_across_calls(self):
        _reset_repo_cache()
        with (
            patch.object(permissions_middleware, "get_app_db_uri", return_value=FAKE_CONN),
            patch("core.auth_repository.AuthRepository") as repo_cls,
        ):
            repo_cls.return_value = MagicMock()
            request = _make_request()
            for _ in range(3):
                _log_permission_denied(
                    ANONYMOUS_USER, "catalog", AccessLevel.READER, request
                )
            assert repo_cls.call_count == 1
            assert repo_cls.return_value.log_permission_denied.call_count == 3

    def test_repository_rebuilt_when_conn_string_changes(self):
        _reset_repo_cache()
        with patch("core.auth_repository.AuthRepository") as repo_cls:
            repo_cls.return_value = MagicMock()
            request = _make_request()
            with patch.object(
                permissions_middleware, "get_app_db_uri", return_value=FAKE_CONN
            ):
                _log_permission_denied(
                    ANONYMOUS_USER, "catalog", AccessLevel.READER, request
                )
            with patch.object(
                permissions_middleware,
                "get_app_db_uri",
                return_value=FAKE_CONN + "_other",
            ):
                _log_permission_denied(
                    ANONYMOUS_USER, "catalog", AccessLevel.READER, request
                )
            assert repo_cls.call_count == 2


class TestAuditWriteFailures:
    def test_failure_increments_metric_and_does_not_raise(self):
        _reset_repo_cache()
        before = _failure_count("permission_denied")
        with (
            patch.object(permissions_middleware, "get_app_db_uri", return_value=FAKE_CONN),
            patch("core.auth_repository.AuthRepository") as repo_cls,
        ):
            repo = MagicMock()
            repo.log_permission_denied.side_effect = RuntimeError("db down")
            repo_cls.return_value = repo

            # Must not raise — a denied request should still get its 403.
            _log_permission_denied(
                ANONYMOUS_USER, "catalog", AccessLevel.READER, _make_request()
            )

        assert _failure_count("permission_denied") == before + 1

    def test_success_does_not_increment_metric(self):
        _reset_repo_cache()
        before = _failure_count("permission_denied")
        with (
            patch.object(permissions_middleware, "get_app_db_uri", return_value=FAKE_CONN),
            patch("core.auth_repository.AuthRepository") as repo_cls,
        ):
            repo_cls.return_value = MagicMock()
            user = ANONYMOUS_USER.model_copy(update={"id": uuid4()})
            _log_permission_denied(
                user, "query", AccessLevel.CONTRIBUTOR, _make_request()
            )
            repo_cls.return_value.log_permission_denied.assert_called_once()

        assert _failure_count("permission_denied") == before
