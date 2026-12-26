"""User listing carries linked SSO providers and pending expected links (Users-table badges)."""

from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from core.auth_repository import AuthRepository


class _Cursor:
    def __init__(self, rows):
        self.statements, self._rows = [], rows

    def execute(self, sql, params=None):
        self.statements.append(" ".join(sql.split()))

    def fetchone(self):
        return {"count": len(self._rows)}

    def fetchall(self):
        return self._rows


def _row(**over):
    row = {"id": uuid4(), "email": "amy@contoso.com", "display_name": "Amy", "is_active": True,
           "is_super_admin": False, "is_idp_managed": False, "setup_super_admin": False,
           "created_at": datetime.now(timezone.utc), "role_name": "Viewer", "group_names": ["Viewers"],
           "sso_providers": ["Microsoft"], "sso_link_pending": []}
    row.update(over)
    return row


def _repo(monkeypatch, rows):
    cursor = _Cursor(rows)
    repo = AuthRepository.__new__(AuthRepository)

    @contextmanager
    def fake_cursor():
        yield cursor

    monkeypatch.setattr(repo, "_get_cursor", fake_cursor, raising=False)
    return repo, cursor


def test_list_returns_linked_and_pending_providers(monkeypatch):
    repo, cursor = _repo(monkeypatch, [_row(), _row(email="bo@contoso.com", sso_providers=None,
                                                sso_link_pending=["Microsoft"])])
    users, total = repo.get_all_users()
    assert total == 2
    assert users[0].sso_providers == ["Microsoft"] and users[0].sso_link_pending == []
    assert users[1].sso_providers == [] and users[1].sso_link_pending == ["Microsoft"]
    sql = cursor.statements[-1]
    assert "public.sso_identities" in sql and "public.sso_expected_links" in sql
    assert "el.consumed_at IS NULL" in sql and "el.expires_at > NOW()" in sql
