"""CAT-198: the auth repositories publish identity events after commit.

Drives the real AuthRepository / UserApiKeysRepository write methods over a
scripted fake cursor. BaseRepository._get_cursor is replaced by a fake that
"commits" on clean exit and "rolls back" on error, so the tests can assert
the publish happens only after the commit.
"""

from contextlib import contextmanager
from uuid import uuid4

import pytest

import core.auth_events as auth_events
from core import event_types
from core.auth_repository import AuthRepository
from core.base_repository import BaseRepository
from core.user_api_keys_repository import UserApiKeysRepository
from models.auth import UserCreate, UserUpdate


class FakeCursor:
    def __init__(self, fetchone=(), fetchall=(), rowcount=1):
        self.executed = []
        self._one = list(fetchone)
        self._all = list(fetchall)
        self.rowcount = rowcount

    def execute(self, sql, params=None):
        self.executed.append(" ".join(sql.split()))
        if sql.lstrip().upper().startswith("INSERT INTO PUBLIC.AUTH_AUDIT_LOG"):
            self.rowcount = 1

    def fetchone(self):
        return self._one.pop(0) if self._one else None

    def fetchall(self):
        return self._all.pop(0) if self._all else []


@pytest.fixture
def harness(monkeypatch):
    log = []
    state = {"cursor": FakeCursor()}

    @contextmanager
    def fake_get_cursor(self):
        try:
            yield state["cursor"]
        except Exception:
            log.append("rollback")
            raise
        log.append("commit")

    monkeypatch.setattr(BaseRepository, "_get_cursor", fake_get_cursor)
    monkeypatch.setattr(auth_events, "_hub_available", lambda: True)
    monkeypatch.setattr(auth_events, "publish_auth_event",
                        lambda **kw: log.append(("publish", kw["event_type"], kw)) or True)
    return log, state


def _published(log):
    return [entry[1] for entry in log if isinstance(entry, tuple)]


def _repo(cls=AuthRepository):
    return cls("postgresql://unused", use_pool=False)


class TestPublishAfterCommit:
    def test_create_user_publishes_after_commit(self, harness, monkeypatch):
        log, state = harness
        new_id = uuid4()
        state["cursor"] = FakeCursor(fetchone=[{"id": new_id}])
        repo = _repo()
        monkeypatch.setattr(repo, "get_default_role", lambda: None)
        monkeypatch.setattr(repo, "get_user", lambda uid: "user")

        repo.create_user(UserCreate(email="ada@example.com", display_name="Ada"), actor_id=uuid4())

        assert log[0] == "commit"
        assert _published(log) == [event_types.USER_CREATED]
        kw = log[1][2]
        assert kw["subject_identifier"] == str(new_id)
        assert kw["data"] == {"target_user_id": str(new_id), "target_email": "ada@example.com"}

    def test_rolled_back_write_publishes_nothing(self, harness, monkeypatch):
        log, state = harness

        class ExplodingCursor(FakeCursor):
            def execute(self, sql, params=None):
                super().execute(sql, params)
                if "auth_audit_log" in sql:
                    raise RuntimeError("commit fails after the audit insert")

        state["cursor"] = ExplodingCursor(rowcount=1)
        with pytest.raises(RuntimeError):
            _repo().delete_user(uuid4(), hard=True)
        assert log == ["rollback"]

    def test_soft_delete_publishes_deactivated(self, harness):
        log, state = harness
        target = uuid4()
        state["cursor"] = FakeCursor(rowcount=1)
        assert _repo().delete_user(target, actor_id=uuid4()) is True
        assert _published(log) == [event_types.USER_DEACTIVATED]

    def test_hard_delete_publishes_deleted(self, harness):
        log, state = harness
        state["cursor"] = FakeCursor(rowcount=1)
        assert _repo().delete_user(uuid4(), actor_id=uuid4(), hard=True) is True
        assert _published(log) == [event_types.USER_DELETED]

    def test_deleting_a_missing_user_returns_false_and_publishes_nothing(self, harness):
        log, state = harness
        state["cursor"] = FakeCursor(rowcount=0)
        assert _repo().delete_user(uuid4(), hard=True) is False
        assert _published(log) == []
        assert not any("auth_audit_log" in sql for sql in state["cursor"].executed)

    def test_update_user_deactivation_and_role_change(self, harness, monkeypatch):
        log, state = harness
        role_old, role_new = uuid4(), uuid4()
        state["cursor"] = FakeCursor(
            fetchone=[{"is_active": True, "role_id": role_old, "is_super_admin": False}],
            fetchall=[[]],
        )
        repo = _repo()
        monkeypatch.setattr(repo, "get_user", lambda uid: "user")

        repo.update_user(uuid4(), UserUpdate(is_active=False, role_id=role_new), actor_id=uuid4())

        assert sorted(_published(log)) == sorted(
            [event_types.USER_DEACTIVATED, event_types.PERMISSION_CHANGED])

    def test_update_user_profile_only_publishes_nothing(self, harness, monkeypatch):
        log, state = harness
        state["cursor"] = FakeCursor(
            fetchone=[{"is_active": True, "role_id": None, "is_super_admin": False}],
            fetchall=[[]],
        )
        repo = _repo()
        monkeypatch.setattr(repo, "get_user", lambda uid: "user")
        repo.update_user(uuid4(), UserUpdate(display_name="New Name"), actor_id=uuid4())
        assert _published(log) == []

    def test_service_account_revoked(self, harness):
        log, state = harness
        account = uuid4()
        state["cursor"] = FakeCursor(fetchone=[{"name": "etl"}])
        assert _repo().delete_service_account(account, actor_id=uuid4()) is True
        assert _published(log) == [event_types.APIKEY_REVOKED]
        assert log[-1][2]["subject_identifier"] == str(account)

    def test_login_success_publishes_user_login_with_email(self, harness):
        log, state = harness
        user = uuid4()
        _repo().log_login_success(user_id=user, email="ada@x.test")
        [(_, event_type, kw)] = [e for e in log if isinstance(e, tuple)]
        assert event_type == event_types.USER_LOGIN
        assert (kw["user_id"], kw["user_email"]) == (str(user), "ada@x.test")

    def test_admin_password_reset(self, harness):
        log, state = harness
        target = uuid4()
        _repo().log_password_reset(target, "ada@x.test", actor_id=uuid4())
        assert _published(log) == [event_types.USER_PASSWORD_RESET]

    def test_personal_key_revoked(self, harness):
        log, state = harness
        key, owner = uuid4(), uuid4()
        state["cursor"] = FakeCursor(fetchone=[{"name": "laptop"}])
        assert _repo(UserApiKeysRepository).revoke_key(key, owner) is True
        [(_, event_type, kw)] = [e for e in log if isinstance(e, tuple)]
        assert event_type == event_types.PERSONAL_KEY_REVOKED
        assert kw["subject_identifier"] == str(key)
        assert kw["data"]["owner_user_id"] == str(owner)

    def test_publish_failure_never_fails_the_write(self, harness, monkeypatch):
        log, state = harness

        def boom(**kw):
            raise RuntimeError("valkey down")

        monkeypatch.setattr(auth_events, "publish_auth_event", boom)
        state["cursor"] = FakeCursor(rowcount=1)
        assert _repo().delete_user(uuid4(), hard=True) is True
        assert log == ["commit"]


class TestLoginAudit:
    """Login audit rows must reference users.id (FK), not the IdP subject (CAT-198 review)."""

    def test_idp_subject_is_resolved_to_the_catalyst_user(self, harness):
        log, state = harness
        catalyst_id, external_id = uuid4(), uuid4()
        state["cursor"] = FakeCursor(fetchone=[{"id": catalyst_id}])
        _repo().log_login_success(user_id=external_id, email="ada@example.com")
        insert = next(s for s in state["cursor"].executed if "auth_audit_log" in s)
        assert "INSERT" in insert
        [(_, event_type, kw)] = [e for e in log if isinstance(e, tuple)]
        assert event_type == event_types.USER_LOGIN
        assert kw["user_id"] == str(catalyst_id)

    def test_unsynced_user_still_audits_and_publishes(self, harness):
        log, state = harness
        external_id = uuid4()
        state["cursor"] = FakeCursor(fetchone=[None])
        _repo().log_login_success(user_id=external_id, email="new@example.com")
        [(_, event_type, kw)] = [e for e in log if isinstance(e, tuple)]
        assert event_type == event_types.USER_LOGIN
        assert kw["user_id"] == str(external_id)  # falls back to the IdP subject
        assert kw["user_email"] == "new@example.com"

    def test_update_user_snapshot_locks_the_row(self, harness, monkeypatch):
        log, state = harness
        state["cursor"] = FakeCursor(
            fetchone=[{"is_active": True, "role_id": None, "is_super_admin": False}], fetchall=[[]])
        repo = _repo()
        monkeypatch.setattr(repo, "get_user", lambda uid: "user")
        repo.update_user(uuid4(), UserUpdate(is_active=False), actor_id=uuid4())
        snapshot = next(s for s in state["cursor"].executed if s.startswith("SELECT is_active"))
        assert snapshot.endswith("FOR UPDATE")


class FkAuditCursor:
    """Fake cursor enforcing auth_audit_log's service_account_id FK."""

    def __init__(self, accounts):
        self.accounts = set(accounts)
        self.audit_rows = []
        self.rowcount = 1
        self._last = None

    def execute(self, sql, params=None):
        flat = " ".join(sql.split()).upper()
        if flat.startswith("SELECT NAME FROM PUBLIC.SERVICE_ACCOUNTS"):
            self._last = {"name": "etl"} if params[0] in self.accounts else None
        elif flat.startswith("DELETE FROM PUBLIC.SERVICE_ACCOUNTS"):
            self.accounts.discard(params[0])
            # ON DELETE SET NULL on existing audit rows
            self.audit_rows = [
                {**r, "sa": None if r["sa"] == params[0] else r["sa"]}
                for r in self.audit_rows
            ]
        elif flat.startswith("INSERT INTO PUBLIC.AUTH_AUDIT_LOG"):
            sa = params[2]
            if sa is not None and sa not in self.accounts:
                raise RuntimeError("ForeignKeyViolation: auth_audit_log_service_account_id_fkey")
            self.audit_rows.append({"event": params[0], "sa": sa, "details": params[5]})

    def fetchone(self):
        return self._last


class TestDeleteServiceAccountAudit:
    """CAT-244: the deletion audit row must not violate the FK."""

    def test_delete_with_prior_audit_rows_succeeds_and_audits(self, harness):
        log, state = harness
        account = uuid4()
        cursor = FkAuditCursor({str(account)})
        cursor.audit_rows.append({"event": "api_key_created", "sa": str(account), "details": None})
        state["cursor"] = cursor

        assert _repo().delete_service_account(account, actor_id=uuid4()) is True

        assert "rollback" not in log
        assert str(account) not in cursor.accounts
        revoked = [r for r in cursor.audit_rows if r["event"] == "api_key_revoked"]
        assert len(revoked) == 1
        assert str(account) in revoked[0]["details"]

    def test_delete_unknown_account_returns_false(self, harness):
        log, state = harness
        state["cursor"] = FkAuditCursor(set())
        assert _repo().delete_service_account(uuid4()) is False
