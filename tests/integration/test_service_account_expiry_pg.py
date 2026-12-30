"""Service account expiry against a real Postgres, whose timestamps carry a timezone (CAT-414).

Needs ``AUTH_TEST_DATABASE_URL`` (see oauth_support.py).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import core.db_pool as db_pool
from core.auth_repository import AuthRepository
from models.auth import ServiceAccountCreate
from tests.integration.oauth_support import DB, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def repo():
    with fresh_database("sa_expiry_t") as url:
        pool = db_pool.ConnectionPoolManager()
        pool._build_app_db_uri = lambda: url
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(db_pool, "_pool_manager", pool)
            yield AuthRepository(url)
        pool.close_all()


@pytest.mark.parametrize("name, expires_in, works", [
    ("no-expiry", None, True),
    ("future", timedelta(hours=1), True),
    ("past", timedelta(seconds=-1), False),
])
def test_expiry_decides_whether_the_key_works(repo, name, expires_in, works):
    expires_at = datetime.now(timezone.utc) + expires_in if expires_in else None
    account = repo.create_service_account(ServiceAccountCreate(name=name, expires_at=expires_at))

    by_key = repo.validate_api_key(account.api_key)
    by_id = repo.get_service_account_user(account.id)

    assert (by_key is not None, by_id is not None) == (works, works)


def test_an_inactive_account_is_refused_before_it_expires(repo):
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    account = repo.create_service_account(ServiceAccountCreate(name="inactive", expires_at=expires_at))
    with repo._get_cursor() as cur:
        cur.execute("UPDATE public.service_accounts SET is_active = FALSE WHERE id = %s", (str(account.id),))

    assert repo.validate_api_key(account.api_key) is None
    assert repo.get_service_account_user(account.id) is None
