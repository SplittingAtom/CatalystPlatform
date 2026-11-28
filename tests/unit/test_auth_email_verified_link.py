"""CAT-203: the middleware only asks to link by email with a verified email."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from api.middleware.auth import AuthMiddleware
from core.identity import ExternalIdentity, TokenStatus, TokenValidation
from models.auth import PermissionMatrix

SUB = "11111111-1111-1111-1111-111111111111"


def _user():
    u = MagicMock()
    u.id, u.supabase_id = uuid4(), uuid4()
    u.email, u.display_name, u.role, u.groups = "a@b.c", "A", None, []
    u.is_super_admin, u.is_active = False, True
    u.effective_permissions = PermissionMatrix()
    return u


def _identity(email="a@b.c", verified=False):
    return TokenValidation(status=TokenStatus.ACTIVE, subject=SUB, email=email,
                           email_verified=verified)


def _validate(identity, provider_user, repo):
    mw = AuthMiddleware(app=MagicMock())
    provider = MagicMock()
    provider.get_user = AsyncMock(return_value=provider_user)
    with patch("api.middleware.auth._verify_identity_token", return_value=identity), \
         patch("api.middleware.auth.get_supabase_client", return_value=provider), \
         patch.object(mw, "_get_auth_repository", return_value=repo):
        return asyncio.run(mw._validate_jwt("tok", MagicMock())), provider


def _repo():
    repo = MagicMock()
    repo.get_user_by_supabase_id.return_value = None
    repo.sync_external_identity.return_value = _user()
    return repo


def _passed_verified(repo):
    return repo.sync_external_identity.call_args.kwargs["email_verified"]


def test_provider_confirmed_email_is_verified():
    repo = _repo()
    _validate(_identity(), ExternalIdentity(SUB, "A@B.C", email_verified=True), repo)
    assert _passed_verified(repo) is True


def test_unconfirmed_provider_record_is_not_verified():
    repo = _repo()
    _validate(_identity(), ExternalIdentity(SUB, "a@b.c", email_verified=False), repo)
    assert _passed_verified(repo) is False


def test_provider_email_mismatch_is_not_verified():
    repo = _repo()
    _validate(_identity(), ExternalIdentity(SUB, "other@b.c", email_verified=True), repo)
    assert _passed_verified(repo) is False


def test_provider_lookup_failure_fails_closed():
    repo = _repo()
    mw = AuthMiddleware(app=MagicMock())
    provider = MagicMock()
    provider.get_user = AsyncMock(side_effect=RuntimeError("down"))
    with patch("api.middleware.auth._verify_identity_token", return_value=_identity()), \
         patch("api.middleware.auth.get_supabase_client", return_value=provider), \
         patch.object(mw, "_get_auth_repository", return_value=repo):
        asyncio.run(mw._validate_jwt("tok", MagicMock()))
    assert _passed_verified(repo) is False


def test_token_asserted_verified_skips_provider_call():
    repo = _repo()
    _, provider = _validate(_identity(verified=True), None, repo)
    assert _passed_verified(repo) is True
    provider.get_user.assert_not_called()


def test_already_linked_user_never_hits_provider():
    repo = _repo()
    repo.get_user_by_supabase_id.return_value = _user()
    _, provider = _validate(_identity(), None, repo)
    provider.get_user.assert_not_called()
    repo.sync_external_identity.assert_not_called()


def test_refused_link_rejects_request():
    repo = _repo()
    repo.sync_external_identity.return_value = None
    user, _ = _validate(_identity(), ExternalIdentity(SUB, "a@b.c"), repo)
    assert user is None
