"""Per-user stars: hydration, read-time GBAC, and the purge edges
(spec e9523fa8 D15, WS aae5c402).

The rule that needs guarding is the privacy one: a star the caller can no
longer reach must vanish from the response WITHOUT the row being deleted and
WITHOUT the response echoing anything about it. Access can come back; a leaked
name cannot be taken back.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from models.auth import CurrentUser, PermissionMatrix
from services.compute.favorites import (
    _hydrate,
    add_favorite,
    purge_entity_favorites,
    remove_favorite,
    router,
)

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
VISIBLE_ID = UUID("22222222-2222-2222-2222-222222222222")
HIDDEN_ID = UUID("33333333-3333-3333-3333-333333333333")
STAMP = datetime(2026, 7, 25, 12, 0, tzinfo=timezone.utc)


def _user(is_super_admin: bool = False) -> CurrentUser:
    return CurrentUser(
        id=USER_ID, supabase_id=None, email="dev@example.com", display_name="Dev",
        role=None, groups=[], is_super_admin=is_super_admin,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


def _workspace(ws_id, *, name="proj--dev", status="ready", project_ref="acme/web",
               owner_id=USER_ID):
    return SimpleNamespace(
        id=ws_id, name=name, slug="ws-abc", status=status,
        status_message=None, type="development", runtime_name="JupyterLab",
        subdomain=None, access_tier="workspace", cpus=1.0, memory_mb=2048,
        storage_gb=5, created_at=STAMP, owner_name="Dev", owner_id=owner_id,
        project_ref=project_ref,
    )


class FakeFavoritesRepo:
    def __init__(self, rows):
        self.rows = rows
        self.added = []
        self.removed = []
        self.purged = []

    def list_for_user(self, _user_id):
        return self.rows

    def add(self, user_id, entity_type, entity_id):
        self.added.append((user_id, entity_type, entity_id))

    def remove(self, user_id, entity_type, entity_id):
        self.removed.append((user_id, entity_type, entity_id))

    def purge_entity(self, entity_type, entity_id):
        self.purged.append((entity_type, entity_id))
        return 1


class FakeComputeRepo:
    def __init__(self, workspaces):
        self.workspaces = workspaces

    def list_workspaces_for_user(self, _user_id, is_super_admin=False,
                                 include_terminated=False):
        return self.workspaces


def _ctx(fav_rows, workspaces):
    return (
        patch("services.compute.favorites.get_favorites_repo",
              return_value=FakeFavoritesRepo(fav_rows)),
        patch("services.compute.favorites.get_repository",
              return_value=FakeComputeRepo(workspaces)),
    )


def _row(entity_type, entity_id):
    return {"entity_type": entity_type, "entity_id": str(entity_id), "created_at": STAMP}


class TestHydration:
    def test_no_stars_returns_empty_without_touching_compute(self):
        fav, repo = _ctx([], [])
        with fav, repo:
            assert _hydrate(_user()) == {"workloads": [], "projects": []}

    def test_workload_card_carries_what_the_home_page_renders(self):
        fav, repo = _ctx([_row("workload", VISIBLE_ID)], [_workspace(VISIBLE_ID)])
        with fav, repo:
            result = _hydrate(_user())
        (card,) = result["workloads"]
        # Enough to render and launch the tile without a second request.
        assert card["id"] == str(VISIBLE_ID)
        assert card["status"] == "ready"
        assert card["type"] == "development"
        assert card["container"] == "JupyterLab"
        assert card["mine"] is True
        assert card["project_ref"] == "acme/web"
        assert card["memory_mb"] == 2048

    def test_star_on_an_inaccessible_workload_is_hidden_not_deleted(self):
        # The row is still there — the repo was never asked to delete it — but
        # the caller cannot see the entity, so no card comes back.
        fav_repo = FakeFavoritesRepo([_row("workload", HIDDEN_ID)])
        with patch("services.compute.favorites.get_favorites_repo", return_value=fav_repo), \
             patch("services.compute.favorites.get_repository",
                   return_value=FakeComputeRepo([])):
            result = _hydrate(_user())
        assert result["workloads"] == []
        assert fav_repo.removed == []
        assert fav_repo.purged == []

    def test_inaccessible_star_leaks_nothing_about_the_entity(self):
        hidden = _workspace(HIDDEN_ID, name="secret-project--prod",
                            project_ref="secret-org/classified")
        fav, repo = _ctx([_row("workload", HIDDEN_ID)], [])  # not in the visible list
        with fav, repo:
            result = _hydrate(_user())
        blob = repr(result)
        assert hidden.name not in blob
        assert "secret-org" not in blob

    def test_mine_is_false_for_a_teammates_workload(self):
        fav, repo = _ctx([_row("workload", VISIBLE_ID)],
                         [_workspace(VISIBLE_ID, owner_id=uuid4())])
        with fav, repo:
            (card,) = _hydrate(_user())["workloads"]
        assert card["mine"] is False


class TestProjectCards:
    def test_counts_come_from_the_visible_workloads(self):
        workspaces = [
            _workspace(uuid4(), status="ready"),
            _workspace(uuid4(), status="stopped"),
            _workspace(uuid4(), status="error"),
        ]
        fav, repo = _ctx([_row("project", "acme/web")], workspaces)
        with fav, repo:
            (card,) = _hydrate(_user())["projects"]
        assert card["workspace"] == "acme"
        assert card["project"] == "web"
        assert card["workload_count"] == 3
        assert card["running_count"] == 1

    def test_paused_counts_as_running(self):
        # Paused releases CPU but holds RAM, so it occupies a slot.
        workspaces = [_workspace(uuid4(), status="paused")]
        fav, repo = _ctx([_row("project", "acme/web")], workspaces)
        with fav, repo:
            (card,) = _hydrate(_user())["projects"]
        assert card["running_count"] == 1

    def test_a_malformed_project_ref_is_dropped(self):
        fav, repo = _ctx([_row("project", "no-slash-here")], [])
        with fav, repo:
            assert _hydrate(_user())["projects"] == []

    def test_workloads_of_other_projects_do_not_inflate_the_count(self):
        workspaces = [_workspace(uuid4(), project_ref="other/repo")]
        fav, repo = _ctx([_row("project", "acme/web")], workspaces)
        with fav, repo:
            (card,) = _hydrate(_user())["projects"]
        assert card["workload_count"] == 0


class TestWriteValidation:
    async def test_unknown_entity_type_is_rejected(self):
        fav, repo = _ctx([], [])
        with fav, repo:
            with pytest.raises(HTTPException) as e:
                await add_favorite("dashboard", "anything", _user())
        assert e.value.status_code == 400

    async def test_workload_id_must_be_a_uuid(self):
        fav, repo = _ctx([], [])
        with fav, repo:
            with pytest.raises(HTTPException) as e:
                await add_favorite("workload", "not-a-uuid", _user())
        assert e.value.status_code == 400

    async def test_starring_an_invisible_workload_is_a_404(self):
        fav, repo = _ctx([], [])
        with fav, repo:
            with pytest.raises(HTTPException) as e:
                await add_favorite("workload", str(HIDDEN_ID), _user())
        assert e.value.status_code == 404

    async def test_project_ref_must_look_like_workspace_slash_project(self):
        fav, repo = _ctx([], [])
        with fav, repo:
            with pytest.raises(HTTPException) as e:
                await add_favorite("project", "just-a-name", _user())
        assert e.value.status_code == 400

    async def test_starring_a_visible_workload_records_it_for_this_user_only(self):
        fav_repo = FakeFavoritesRepo([])
        with patch("services.compute.favorites.get_favorites_repo", return_value=fav_repo), \
             patch("services.compute.favorites.get_repository",
                   return_value=FakeComputeRepo([_workspace(VISIBLE_ID)])):
            await add_favorite("workload", str(VISIBLE_ID), _user())
        assert fav_repo.added == [(USER_ID, "workload", str(VISIBLE_ID))]

    async def test_unstar_is_scoped_to_the_caller(self):
        fav_repo = FakeFavoritesRepo([])
        with patch("services.compute.favorites.get_favorites_repo", return_value=fav_repo):
            await remove_favorite("project", "acme/web", _user())
        assert fav_repo.removed == [(USER_ID, "project", "acme/web")]


class FakeForge:
    def __init__(self, gone):
        self.gone, self.asked = gone, []

    async def repo_is_gone(self, owner, repo):
        self.asked.append((owner, repo))
        return self.gone


@pytest.fixture
def forge(monkeypatch):
    fake = FakeForge(gone=True)
    monkeypatch.setattr("services.compute.favorites.get_forgejo", lambda: fake)
    return fake


class TestPurge:
    @pytest.mark.parametrize("ref, gone, code", [
        ("acme/web", False, 403), ("acme/..", True, 400), ("acme/web/x", True, 400), ("acme", True, 400)])
    async def test_stars_of_an_existing_project_stay(self, forge, ref, gone, code):
        """CAT-422: anybody signed in can call this route."""
        forge.gone = gone
        fav_repo = FakeFavoritesRepo([])
        with patch("services.compute.favorites.get_favorites_repo", return_value=fav_repo):
            with pytest.raises(HTTPException) as e:
                await purge_entity_favorites("project", ref, _user())
        assert e.value.status_code == code and fav_repo.purged == []
        assert forge.asked == ([("acme", "web")] if code == 403 else [])

    async def test_purge_refuses_workloads(self):
        # Workload stars are purged inside provisioner.delete_workspace, the
        # choke point every delete path goes through — exposing a second way in
        # would let a caller drop other users' rows.
        with pytest.raises(HTTPException) as e:
            await purge_entity_favorites("workload", str(VISIBLE_ID), _user())
        assert e.value.status_code == 400

    async def test_purge_drops_every_users_row_for_a_deleted_project(self, forge):
        fav_repo = FakeFavoritesRepo([])
        with patch("services.compute.favorites.get_favorites_repo", return_value=fav_repo):
            await purge_entity_favorites("project", "acme/web", _user())
        assert fav_repo.purged == [("project", "acme/web")]

    async def test_purge_never_raises_when_the_repo_is_down(self, forge):
        # A favorites problem must not block the deletion that triggered it.
        with patch("services.compute.favorites.get_favorites_repo",
                   side_effect=RuntimeError("db down")):
            await purge_entity_favorites("project", "acme/web", _user())


class TestRepositorySQL:
    """The scoping lives in the WHERE clauses — a missing user_id would let one
    user delete another's stars, which no amount of route-level testing catches.
    """

    @pytest.fixture
    def repo(self):
        from core.favorites.repository import FavoritesRepository

        cursor = MagicMock()
        cursor.__enter__ = MagicMock(return_value=cursor)
        cursor.__exit__ = MagicMock(return_value=False)
        with patch.object(FavoritesRepository, "__init__", lambda self, *a, **kw: None):
            instance = FavoritesRepository.__new__(FavoritesRepository)
            instance._get_cursor = MagicMock(return_value=cursor)
            instance.cursor = cursor
            return instance

    def test_add_is_idempotent_in_sql(self, repo):
        repo.add(USER_ID, "workload", str(VISIBLE_ID))
        sql, params = repo.cursor.execute.call_args.args
        assert "ON CONFLICT DO NOTHING" in sql
        assert params == (str(USER_ID), "workload", str(VISIBLE_ID))

    def test_remove_is_scoped_to_the_user(self, repo):
        repo.remove(USER_ID, "project", "acme/web")
        sql, params = repo.cursor.execute.call_args.args
        assert "user_id = %s" in sql
        assert params[0] == str(USER_ID)

    def test_list_is_scoped_to_the_user_and_newest_first(self, repo):
        repo.cursor.fetchall.return_value = []
        repo.list_for_user(USER_ID)
        sql, params = repo.cursor.execute.call_args.args
        assert "WHERE user_id = %s" in sql
        assert "ORDER BY created_at DESC" in sql
        assert params == (str(USER_ID),)

    def test_purge_is_deliberately_cross_user(self, repo):
        # The entity is gone, so every user's row for it must go — this is the
        # ONE query that must not filter by user_id.
        repo.cursor.rowcount = 3
        removed = repo.purge_entity("project", "acme/web")
        sql, params = repo.cursor.execute.call_args.args
        assert "user_id" not in sql
        assert params == ("project", "acme/web")
        assert removed == 3


class TestRouteOrdering:
    def test_purge_is_declared_before_the_generic_delete(self):
        """`/favorites/purge/project/x/y` must not bind entity_type="purge".

        The generic delete takes `{entity_type}/{entity_id:path}`, which
        swallows the purge path whole if it is declared first.
        """
        deletes = [r.path for r in router.routes if "DELETE" in getattr(r, "methods", set())]
        assert deletes.index("/favorites/purge/{entity_type}/{entity_id:path}") < \
            deletes.index("/favorites/{entity_type}/{entity_id:path}")
