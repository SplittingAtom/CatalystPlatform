"""Unit tests for the personal API key cap (MAX_PERSONAL_KEYS_PER_USER).

Only live personal keys count toward the cap: expired keys still flagged
is_active, and instance-bound lake credentials minted for Foundry
workspaces, must not lock a user out of creating keys.
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.user_api_keys_repository import (
    INSTANCE_KEY_DESCRIPTION,
    UserApiKeysRepository,
)


@pytest.fixture
def mock_cursor():
    cursor = MagicMock()
    cursor.__enter__ = MagicMock(return_value=cursor)
    cursor.__exit__ = MagicMock(return_value=False)
    return cursor


@pytest.fixture
def repo(mock_cursor):
    with patch.object(UserApiKeysRepository, "__init__", lambda self, *a: None):
        repository = UserApiKeysRepository.__new__(UserApiKeysRepository)
        repository._get_cursor = MagicMock(return_value=mock_cursor)
        return repository


def _executed_sql_and_params(mock_cursor):
    sql, params = mock_cursor.execute.call_args.args
    return " ".join(sql.split()), params


class TestActiveKeyCount:
    def test_excludes_expired_keys(self, repo, mock_cursor):
        mock_cursor.fetchone.return_value = {"count": 0}

        repo.get_active_key_count(uuid4())

        sql, _ = _executed_sql_and_params(mock_cursor)
        assert "expires_at IS NULL OR expires_at > NOW()" in sql

    def test_excludes_instance_keys(self, repo, mock_cursor):
        mock_cursor.fetchone.return_value = {"count": 0}
        user_id = uuid4()

        repo.get_active_key_count(user_id)

        sql, params = _executed_sql_and_params(mock_cursor)
        assert "description IS DISTINCT FROM %s" in sql
        assert params == (str(user_id), INSTANCE_KEY_DESCRIPTION)

    def test_returns_count(self, repo, mock_cursor):
        mock_cursor.fetchone.return_value = {"count": 2}

        assert repo.get_active_key_count(uuid4()) == 2


class TestInstanceKeyTagging:
    def test_instance_keys_carry_the_excluded_description(self, repo, mock_cursor):
        mock_cursor.fetchone.return_value = {"id": uuid4()}

        repo.create_instance_key(uuid4(), "workspace-lake-test")

        _, params = _executed_sql_and_params(mock_cursor)
        assert INSTANCE_KEY_DESCRIPTION in params


class TestCreateKeyExpiration:
    """Personal keys may expire in 1-365 days or never (expires_at NULL)."""

    def _create(self, repo, mock_cursor, expires_in_days):
        from models.auth import UserApiKeyCreate

        mock_cursor.fetchone.return_value = {
            "id": uuid4(),
            "created_at": "2026-10-19T00:00:00Z",
            "updated_at": "2026-10-19T00:00:00Z",
        }
        repo.get_active_key_count = MagicMock(return_value=0)
        data = UserApiKeyCreate(name="My Key", expires_in_days=expires_in_days)
        return repo.create_key(user_id=uuid4(), data=data)

    def _inserted_expires_at(self, mock_cursor):
        insert_call = next(
            c for c in mock_cursor.execute.call_args_list
            if "INSERT INTO public.user_api_keys" in c.args[0]
        )
        return insert_call.args[1][-1]

    def test_never_expires_stores_null(self, repo, mock_cursor):
        key = self._create(repo, mock_cursor, None)

        assert self._inserted_expires_at(mock_cursor) is None
        assert key.expires_at is None

    @pytest.mark.parametrize("days", [180, 365])
    def test_long_lived_keys_store_future_timestamp(self, repo, mock_cursor, days):
        from datetime import datetime, timedelta, timezone

        before = datetime.now(timezone.utc)
        key = self._create(repo, mock_cursor, days)

        expected = before + timedelta(days=days)
        assert key.expires_at is not None
        assert abs((key.expires_at - expected).total_seconds()) < 5
