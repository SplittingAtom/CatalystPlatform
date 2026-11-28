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
    repo.sync_external_identity(external_id=ext, email="a@b.c", email_verified=True)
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


# --- CAT-203: email linking requires a verified email -------------------------

def test_unverified_email_match_is_refused_and_audited(repo):
    repo.get_user_by_email.return_value = MagicMock()
    repo.log_login_failure = MagicMock()
    result = repo.sync_external_identity(external_id=uuid4(), email="victim@b.c")
    assert result is None
    repo.link_supabase_id.assert_not_called()
    repo.create_user.assert_not_called()
    _, kwargs = repo.log_login_failure.call_args
    assert kwargs["email"] == "victim@b.c" and "email_not_verified" in kwargs["reason"]


def test_verified_email_match_is_linked(repo):
    by_email = MagicMock()
    repo.get_user_by_email.return_value = by_email
    ext = uuid4()
    repo.sync_external_identity(external_id=ext, email="a@b.c", email_verified=True)
    repo.link_supabase_id.assert_called_once_with(by_email.id, ext)


@pytest.mark.parametrize("email", ["", "   ", None])
def test_empty_email_is_rejected_without_lookup(repo, email):
    repo.log_login_failure = MagicMock()
    assert repo.sync_external_identity(external_id=uuid4(), email=email, email_verified=True) is None
    repo.get_user_by_email.assert_not_called()
    repo.create_user.assert_not_called()
    assert "missing_email" in repo.log_login_failure.call_args.kwargs["reason"]


def test_already_linked_user_unaffected_by_unverified_flag(repo):
    existing = MagicMock()
    repo.get_user_by_supabase_id.return_value = existing
    assert repo.sync_external_identity(external_id=uuid4(), email="", email_verified=False) is existing
    repo.get_user_by_email.assert_not_called()


def test_audit_failure_does_not_raise(repo):
    repo.get_user_by_email.return_value = MagicMock()
    repo.log_login_failure = MagicMock(side_effect=RuntimeError("db down"))
    assert repo.sync_external_identity(external_id=uuid4(), email="v@b.c") is None
