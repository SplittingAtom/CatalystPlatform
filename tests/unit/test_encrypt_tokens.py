"""Runtime tokens are encrypted in the database, old ones included (CAT-424)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from core.compute.encrypt_tokens import encrypt_stored
from core.compute.provisioner import _decrypt_token, _encrypt_token

KEY = Fernet.generate_key().decode()


class Table:
    """Just enough of the cursor for the two statements."""

    def __init__(self, *tokens):
        self.rows, self.rowcount, self.before_update = {uuid4(): t for t in tokens}, 0, None

    def execute(self, sql, params=None):
        if sql.startswith("SELECT"):
            self._found = [{"id": i, "access_token_enc": t} for i, t in self.rows.items()
                           if t is not None and not t.startswith("fernet:")]
            return
        new, row_id, old = params
        if self.before_update:
            self.before_update(self.rows, row_id)
        self.rowcount = int(self.rows[row_id] == old)
        if self.rowcount:
            self.rows[row_id] = new

    def fetchall(self):
        return self._found


def test_old_tokens_are_encrypted_and_stay_the_same_tokens():
    done = _encrypt_token("already", KEY)
    table = Table(_encrypt_token("one", ""), _encrypt_token("two", ""), done, None)
    assert encrypt_stored(table, KEY, apply=False) == (2, 0)
    assert encrypt_stored(table, KEY, apply=True) == (2, 2)
    stored = list(table.rows.values())
    assert all(t.startswith("fernet:") for t in stored[:3]) and stored[2] == done and stored[3] is None
    assert [_decrypt_token(t, KEY) for t in stored[:3]] == ["one", "two", "already"]
    assert encrypt_stored(table, KEY, apply=True) == (0, 0)      # safe to run again


def test_a_token_replaced_meanwhile_is_left_alone():
    table = Table(_encrypt_token("old", ""))
    newer = _encrypt_token("newer", KEY)
    table.before_update = lambda rows, row_id: rows.__setitem__(row_id, newer)
    assert encrypt_stored(table, KEY, apply=True) == (1, 0)
    assert list(table.rows.values()) == [newer]


def test_a_pod_with_the_key_still_reads_tokens_stored_without_it():
    assert _decrypt_token(_encrypt_token("t", ""), KEY) == "t"


def test_a_wrong_key_never_stores_a_readable_token():
    with pytest.raises(ValueError, match="not a Fernet key") as error:
        _encrypt_token("secret-token", "not-a-key")
    assert "secret-token" not in str(error.value) and "not-a-key" not in str(error.value)
    with pytest.raises(ValueError):
        encrypt_stored(Table(), "", apply=True)
