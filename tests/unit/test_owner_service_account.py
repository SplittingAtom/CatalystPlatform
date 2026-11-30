"""M6: job/dataset owners may be service accounts.

resolver_for_owner/_load_user resolve a platform user OR a service account
(the CurrentUser shape get_service_account_user produces). Service accounts are
never super admins (CAT-279 python script guard).
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.data_policies import principal
from core.data_policies.models import MaskingDirective
from models.auth import CurrentUser, PermissionMatrix

SA_ID = uuid4()
SA_USER = CurrentUser(
    id=SA_ID, email="etl@service-account.local", is_super_admin=False,
    effective_permissions=PermissionMatrix({}), is_service_account=True,
)


def _repo(user=None, service_account=None):
    repo = MagicMock()
    repo.get_user.return_value = user
    repo.get_service_account_user.return_value = service_account
    return repo


@pytest.fixture
def repo_factory():
    holder = {}

    def install(repo):
        holder["repo"] = repo
        return patch("core.auth_repository.AuthRepository", return_value=repo)

    return install


class TestLoadUser:
    def test_falls_back_to_service_account(self, repo_factory):
        repo = _repo(service_account=SA_USER)
        with repo_factory(repo), patch("config.settings.get_app_db_uri", return_value="pg://x"):
            assert principal._load_user(str(SA_ID)) is SA_USER
        repo.get_service_account_user.assert_called_once()

    def test_platform_user_wins(self, repo_factory):
        user = SimpleNamespace(id=uuid4(), is_active=True)
        repo = _repo(user=user)
        with repo_factory(repo), patch("config.settings.get_app_db_uri", return_value="pg://x"):
            assert principal._load_user(str(user.id)) is user
        repo.get_service_account_user.assert_not_called()

    def test_unknown_is_none(self, repo_factory):
        with repo_factory(_repo()), patch("config.settings.get_app_db_uri", return_value="pg://x"):
            assert principal._load_user(str(uuid4())) is None


class TestResolverForServiceAccountOwner:
    def test_service_account_owner_is_evaluated_not_refused(self):
        client = MagicMock()
        client.evaluate_with_masking.return_value = (
            [SimpleNamespace(table="c.n.t", allowed=True, denial_reason=None)],
            [MaskingDirective(table="c.n.t", column="ssn", function="redact", config={}, matched_policy="p")],
            [],
        )
        resolver = principal.resolver_for_owner(SA_ID, load_user=lambda _id: SA_USER)
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client", return_value=client):
            policies = resolver(frozenset({"c.n.t"}))
        assert "c.n.t" in policies
        assert client.evaluate_with_masking.call_args.kwargs["user_id"] == str(SA_ID)
        assert client.evaluate_with_masking.call_args.kwargs["is_super_admin"] is False


def test_service_account_owner_is_never_super_admin():
    from core.scheduler.executors import _owner_is_super_admin

    with patch.object(principal, "_load_user", return_value=SA_USER):
        assert _owner_is_super_admin(SA_ID) is False


def test_service_account_counts_as_active():
    assert principal.owner_is_active(SA_USER) is True
    assert principal.owner_is_active(SimpleNamespace(is_active=False)) is False
    assert principal.owner_is_active(SimpleNamespace(is_active=True)) is True
    assert principal.owner_is_active(None) is False
