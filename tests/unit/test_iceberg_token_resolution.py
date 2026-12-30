"""CAT-254: Iceberg OAuth shim tokens resolve to their service account."""

from datetime import datetime, timedelta, timezone
import asyncio
import time
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from api.middleware import auth as authmod
from api.middleware.auth import AuthMiddleware
from api.routes import iceberg_oauth
from core.identity import TokenStatus, TokenValidation
from models.auth import CurrentUser, PermissionMatrix

ACCOUNT = uuid4()
KEY_PREFIX = "sk_live_abcd1234"


def _identity(sub=None, **claims):
    base = {"sub": str(sub or ACCOUNT), "token_use": "iceberg_rest",
            "iss": iceberg_oauth.TOKEN_ISSUER, "aud": "authenticated", "kp": KEY_PREFIX}
    base.update(claims)
    return TokenValidation(status=TokenStatus.ACTIVE, subject=base["sub"], claims=base)


def _sa_user():
    return CurrentUser(id=ACCOUNT, supabase_id=None, email="etl@service-account.local",
                       display_name="etl", role=None, groups=[], is_super_admin=False,
                       effective_permissions=PermissionMatrix(), is_service_account=True)


def _run(identity, repo):
    mw = AuthMiddleware(app=MagicMock())
    with patch.object(authmod, "_verify_identity_token", return_value=identity), \
         patch.object(mw, "_get_auth_repository", return_value=repo):
        return asyncio.run(mw._validate_jwt("tok", MagicMock()))


def test_constants_match_minter():
    assert authmod.ICEBERG_TOKEN_USE == "iceberg_rest"
    assert authmod.ICEBERG_TOKEN_ISSUER == iceberg_oauth.TOKEN_ISSUER
    claims = __import__("jwt").decode(
        iceberg_oauth.mint_token(str(ACCOUNT), "s" * 40), "s" * 40,
        algorithms=["HS256"], audience="authenticated")
    assert claims["token_use"] == authmod.ICEBERG_TOKEN_USE


def test_token_authorized_as_service_account_and_no_user_synced():
    repo = MagicMock()
    repo.get_service_account_user.return_value = _sa_user()
    user = _run(_identity(), repo)
    assert user is not None and user.is_service_account and user.id == ACCOUNT
    repo.get_service_account_user.assert_called_once_with(ACCOUNT, key_prefix=KEY_PREFIX)
    repo.sync_external_identity.assert_not_called()
    repo.get_user_by_supabase_id.assert_not_called()


@pytest.mark.parametrize("kp", [None, "", 123])
def test_token_without_usable_key_prefix_is_rejected(kp):
    # L4: tokens must be bound to the key that minted them.
    repo = MagicMock()
    identity = _identity()
    claims = {k: v for k, v in identity.claims.items() if k != "kp"}
    if kp is not None:
        claims["kp"] = kp
    identity = TokenValidation(status=TokenStatus.ACTIVE, subject=identity.subject, claims=claims)
    assert _run(identity, repo) is None
    repo.get_service_account_user.assert_not_called()


def test_minted_token_embeds_key_prefix():
    claims = __import__("jwt").decode(
        iceberg_oauth.mint_token(str(ACCOUNT), "s" * 40, key_prefix=KEY_PREFIX), "s" * 40,
        algorithms=["HS256"], audience="authenticated")
    assert claims["kp"] == KEY_PREFIX


def test_unknown_or_inactive_account_is_rejected_without_user_row():
    repo = MagicMock()
    repo.get_service_account_user.return_value = None
    assert _run(_identity(), repo) is None
    repo.sync_external_identity.assert_not_called()


@pytest.mark.parametrize("claims", [{"iss": "gotrue"}, {"iss": None}])
def test_foreign_issuer_with_token_use_is_rejected(claims):
    repo = MagicMock()
    identity = _identity(**{k: v for k, v in claims.items()})
    assert _run(identity, repo) is None
    repo.get_service_account_user.assert_not_called()
    repo.sync_external_identity.assert_not_called()


def test_non_uuid_subject_is_rejected():
    repo = MagicMock()
    assert _run(_identity(sub="not-a-uuid"), repo) is None
    repo.sync_external_identity.assert_not_called()


def test_repo_error_fails_closed():
    repo = MagicMock()
    repo.get_service_account_user.side_effect = RuntimeError("db")
    assert _run(_identity(), repo) is None


def test_ordinary_user_token_still_syncs_path_unchanged():
    repo = MagicMock()
    repo.get_user_by_supabase_id.return_value = None
    repo.sync_external_identity.return_value = None
    ident = TokenValidation(status=TokenStatus.ACTIVE, subject=str(uuid4()), claims={"sub": "x"})
    assert _run(ident, repo) is None
    repo.sync_external_identity.assert_called_once()
    repo.get_service_account_user.assert_not_called()


class TestRepositoryLookup:
    def _repo(self, account):
        from core.auth_repository import AuthRepository
        r = AuthRepository.__new__(AuthRepository)
        r.get_service_account = MagicMock(return_value=account)
        r.update_service_account_last_used = MagicMock()
        r.get_role = MagicMock()
        return r

    def _account(self, active=True, expires_at=None):
        a = MagicMock()
        a.id, a.name, a.is_active, a.expires_at = ACCOUNT, "etl", active, expires_at
        a.role_id, a.permissions = None, []
        return a

    def test_active_account_resolves_to_service_account_user(self):
        user = self._repo(self._account()).get_service_account_user(ACCOUNT)
        assert user.is_service_account and user.id == ACCOUNT and user.supabase_id is None

    def test_rotated_key_prefix_no_longer_resolves(self):
        account = self._account()
        account.key_prefix = "sk_live_NEWKEY99"
        repo = self._repo(account)
        assert repo.get_service_account_user(ACCOUNT, key_prefix="sk_live_abcd1234") is None
        assert repo.get_service_account_user(ACCOUNT, key_prefix="sk_live_NEWKEY99") is not None

    def test_an_account_that_has_not_expired_resolves(self):
        future = datetime.now(timezone.utc) + timedelta(hours=1)
        assert self._repo(self._account(expires_at=future)).get_service_account_user(ACCOUNT) is not None

    def test_inactive_expired_and_missing_are_none(self):
        assert self._repo(self._account(active=False)).get_service_account_user(ACCOUNT) is None
        past = datetime.now(timezone.utc) - timedelta(days=1)  # Postgres returns aware times
        assert self._repo(self._account(expires_at=past)).get_service_account_user(ACCOUNT) is None
        assert self._repo(None).get_service_account_user(ACCOUNT) is None
