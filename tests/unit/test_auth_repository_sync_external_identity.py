"""CAT-196 AC-3: provider-neutral ``sync_external_identity`` (was sync_from_supabase).

The DB column stays ``supabase_id``; only the method contract is neutral. The
repository's DB helpers are stubbed so the branch logic is tested hermetically.
"""

from contextlib import contextmanager
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from core.auth_repository import AuthRepository


@pytest.fixture
def repo():
    r = AuthRepository.__new__(AuthRepository)  # skip pool/connection setup
    r.get_user_by_supabase_id = MagicMock(return_value=None)
    r.get_user_by_email = MagicMock(return_value=None)
    r.link_supabase_id = MagicMock()
    r.get_user = MagicMock()
    r.create_user = MagicMock()
    cursor = MagicMock()
    cursor.fetchone.return_value = {"count": 3}

    @contextmanager
    def fake_cursor():
        yield cursor

    r._get_cursor = fake_cursor
    r._cursor = cursor
    return r


def test_existing_linked_user_is_returned(repo):
    existing = MagicMock()
    repo.get_user_by_supabase_id.return_value = existing
    ext = uuid4()
    assert repo.sync_external_identity(external_id=ext, email="a@b.c") is existing
    repo.get_user_by_supabase_id.assert_called_once_with(ext)
    repo.create_user.assert_not_called()


def test_user_matched_by_email_is_linked(repo):
    by_email = MagicMock()
    repo.get_user_by_email.return_value = by_email
    ext = uuid4()
    repo.sync_external_identity(external_id=ext, email="a@b.c")
    repo.link_supabase_id.assert_called_once_with(by_email.id, ext)
    repo.get_user.assert_called_once_with(by_email.id)


def test_new_user_is_created_with_external_id(repo):
    ext = uuid4()
    repo.sync_external_identity(external_id=ext, email="new@b.c", display_name=None)
    (user_create,), kwargs = repo.create_user.call_args
    assert kwargs == {"supabase_id": ext}
    assert user_create.display_name == "new"
    assert user_create.is_super_admin is False


def test_first_user_becomes_super_admin(repo):
    repo._cursor.fetchone.return_value = {"count": 0}
    repo.sync_external_identity(external_id=uuid4(), email="first@b.c", display_name="First")
    (user_create,), _ = repo.create_user.call_args
    assert user_create.is_super_admin is True and user_create.display_name == "First"


def test_sync_from_supabase_is_a_deprecated_alias(repo):
    ext = uuid4()
    repo.sync_external_identity = MagicMock(return_value="user")
    assert repo.sync_from_supabase(supabase_id=ext, email="a@b.c", display_name="A") == "user"
    repo.sync_external_identity.assert_called_once_with(
        external_id=ext, email="a@b.c", display_name="A")
