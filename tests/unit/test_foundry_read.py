"""Membership-enforced Foundry read routes (Foundry MCP F3, ledger G1 decision 5).

What these pin down:

* ``GET /foundry/workspaces`` answers "which Workspaces is this caller in" from
  Forgejo, with an explicit identity (super_admin / member / none) and never a
  Forgejo token, team id or raw error body;
* ``GET /foundry/workspaces/{ref}/runtimes[/{id}]`` widens the repository fetch
  ONLY to filter it straight back down to one Workspace the caller is a member
  of — a teammate's Runtime is visible, another Workspace's never is;
* the shared row serializer emits ``workspace_ref`` on both lists, so the
  canonical ``/runtimes`` and the Foundry list cannot drift.
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute.forgejo_authz import ForgejoAuthz, ForgejoUnavailable
from models.compute import RuntimeType, Workspace, WorkspaceStatus
from services.compute import foundry_read
from services.compute.foundry_projection import DETAIL_EXTRA_KEYS, REDUCED_ROW_KEYS
from services.compute import runtimes as runtimes_module

ALICE_ID = UUID("11111111-1111-1111-1111-111111111111")
BOB_ID = UUID("22222222-2222-2222-2222-222222222222")


def _user(email="alice@example.com", *, uid=ALICE_ID, super_admin=False, service_account=False):
    return SimpleNamespace(id=uid, email=email, display_name="X",
                           is_super_admin=super_admin, is_service_account=service_account)


def _runtime(slug, *, owner=ALICE_ID, project_ref=None, workspace_ref=None,
             status=WorkspaceStatus.READY, rtype=RuntimeType.DEVELOPMENT):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug=slug, name=slug, description=None, status=status, type=rtype,
        app_command="API_KEY=s3cr3t python app.py", agent_output="secret output",
        lake_key_id=uuid4(),
        status_message=None, runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5, namespace=f"catalyst-ws-{slug}",
        ingress_host="h.example", ssh_nodeport=30422, locked=False, owner_id=owner,
        owner_name="Owner", project_ref=project_ref, workspace_ref=workspace_ref,
        created_at=now - timedelta(minutes=5), updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
    )


class FakeForgejo:
    """Org directory + membership, keyed by shadow username."""

    def __init__(self, members=None, *, enabled=True, all_orgs=None, unavailable=False):
        self.enabled = enabled
        self.members = members or {}          # org -> {username}
        self.all_orgs = all_orgs or []
        self.unavailable = unavailable
        self.user_org_calls = []

    async def list_all_orgs(self):
        if self.unavailable:
            raise ForgejoUnavailable("down")
        return list(self.all_orgs)

    async def list_user_orgs(self, username):
        self.user_org_calls.append(username)
        if self.unavailable:
            raise ForgejoUnavailable("down")
        return [{"username": org, "full_name": org.title()}
                for org, users in sorted(self.members.items()) if username in users]

    async def is_same_person(self, username, email):
        return email == f"{username}@example.com"

    async def is_org_owner(self, org, username):
        return False

    async def _get_json(self, path, sudo=None):
        org, username = path.split("/orgs/")[1].split("/members/")
        return (204 if username in self.members.get(org, set()) else 404), None


class FakeRepo:
    def __init__(self, rows):
        self.rows = rows
        self.list_kwargs = []

    def list_workspaces_for_user(self, user_id, **kwargs):
        self.list_kwargs.append(kwargs)
        return [r for r in self.rows
                if kwargs.get("is_super_admin") or r.owner_id == user_id]

    def get_workspace(self, workspace_id):
        return next((r for r in self.rows if r.id == workspace_id), None)

    def resolve_effective_access(self, workspace_id, user_id):
        return None


class NoopProvisioner:
    calls = 0

    async def refresh_workspace_runtime_status(self, ws_id):
        NoopProvisioner.calls += 1
        raise RuntimeError("k8s unavailable in unit tests")


@pytest.fixture
def harness(monkeypatch):
    rows = {
        "alice-dev": _runtime("alice-dev", project_ref="acme/site"),
        "bob-app": _runtime("bob-app", owner=BOB_ID, project_ref="ACME/shop"),
        "bob-agent": _runtime("bob-agent", owner=BOB_ID, workspace_ref="Acme"),
        "other": _runtime("other", owner=BOB_ID, project_ref="globex/site"),
        "other-ws": _runtime("other-ws", owner=BOB_ID, workspace_ref="globex"),
        "loose": _runtime("loose", owner=BOB_ID),
        "bob-pod": _runtime("bob-pod", owner=BOB_ID, workspace_ref="acme", rtype=RuntimeType.AGENT),
        "alice-pod": _runtime("alice-pod", project_ref="acme/site", rtype=RuntimeType.AGENT),
        # workspace_ref wins over the project_ref org (precedence, not OR).
        "split": _runtime("split", owner=BOB_ID, workspace_ref="globex", project_ref="acme/x"),
    }
    repo = FakeRepo(list(rows.values()))
    forgejo = FakeForgejo({"acme": {"alice", "bob"}, "globex": {"carol"}},
                          all_orgs=[{"username": "Globex", "full_name": "Globex Corp", "id": 7},
                                    {"username": "acme", "full_name": "", "id": 3},
                                    {"username": "Bad Name!", "full_name": "x"}])
    monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
    monkeypatch.setattr(runtimes_module, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "get_provisioner", lambda: NoopProvisioner())
    monkeypatch.setattr(foundry_read, "get_forgejo", lambda: forgejo)

    app = FastAPI()
    app.include_router(foundry_read.router)
    app.include_router(runtimes_module.router)
    state = SimpleNamespace(user=_user())
    app.dependency_overrides[get_current_user] = lambda: state.user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    app.dependency_overrides[foundry_read.workspaces_feature_enabled] = lambda: True
    return SimpleNamespace(client=TestClient(app), app=app, state=state,
                           repo=repo, forgejo=forgejo, rows=rows)


# ── GET /foundry/workspaces ──────────────────────────────────────────────────

def test_super_admin_lists_every_org_sorted_without_forgejo_internals(harness):
    harness.state.user = _user("admin@example.com", super_admin=True)
    body = harness.client.get("/foundry/workspaces").json()
    assert body["identity"] == "super_admin"
    assert body["workspaces"] == [{"ref": "acme", "name": "acme"},
                                  {"ref": "globex", "name": "Globex Corp"}]
    assert harness.forgejo.user_org_calls == []


def test_member_lists_own_orgs_via_shadow_username(harness):
    body = harness.client.get("/foundry/workspaces").json()
    assert body == {"workspaces": [{"ref": "acme", "name": "Acme"}], "identity": "member"}
    assert harness.forgejo.user_org_calls == ["alice"]


def test_a_look_alike_gets_no_workspaces(harness):
    """alice@elsewhere.example derives the username of alice@example.com (CAT-421)."""
    harness.state.user = _user("alice@elsewhere.example")
    assert harness.client.get("/foundry/workspaces").json()["identity"] == "none"
    assert harness.client.get("/foundry/workspaces/acme/runtimes").status_code == 403


def test_unknown_shadow_user_gets_empty_member_list(harness):
    harness.state.user = _user("nobody@example.com")
    body = harness.client.get("/foundry/workspaces").json()
    assert body == {"workspaces": [], "identity": "member"}


def test_service_account_has_no_workspace_identity(harness):
    harness.state.user = _user("bot@service-account.local", service_account=True)
    body = harness.client.get("/foundry/workspaces").json()
    assert body["identity"] == "none" and body["workspaces"] == []
    assert body["reason"] == "service accounts have no Workspace identity"
    assert harness.forgejo.user_org_calls == []


def test_forgejo_disabled_reports_feature_off(harness):
    harness.forgejo.enabled = False
    body = harness.client.get("/foundry/workspaces").json()
    assert body == {"workspaces": [], "identity": "none",
                    "reason": "Workspaces feature is not enabled"}


def test_workspaces_flag_off_reports_feature_off(harness):
    harness.app.dependency_overrides[foundry_read.workspaces_feature_enabled] = lambda: False
    body = harness.client.get("/foundry/workspaces").json()
    assert body["identity"] == "none" and body["reason"] == "Workspaces feature is not enabled"


def test_forgejo_outage_is_a_502_without_upstream_detail(harness):
    harness.forgejo.unavailable = True
    r = harness.client.get("/foundry/workspaces")
    assert r.status_code == 502
    assert r.json() == {"detail": "Workspace directory is unavailable"}


# ── GET /foundry/workspaces/{ref}/runtimes ───────────────────────────────────

@pytest.mark.parametrize("ref", ["-acme", "ac me", "a" * 101, "_acme", "ü"])
def test_bad_workspace_ref_is_422(harness, ref):
    assert harness.client.get(f"/foundry/workspaces/{ref}/runtimes").status_code == 422


def test_non_member_is_403(harness):
    r = harness.client.get("/foundry/workspaces/globex/runtimes")
    assert r.status_code == 403
    assert r.json() == {"detail": "not a member of this Workspace"}


def test_service_account_is_403_even_if_name_collides_with_a_member(harness):
    harness.state.user = _user("alice@service-account.local", service_account=True)
    assert harness.client.get("/foundry/workspaces/acme/runtimes").status_code == 403


def test_member_sees_teammates_runtimes_attributed_to_the_workspace(harness):
    r = harness.client.get("/foundry/workspaces/ACME/runtimes")
    assert r.status_code == 200, r.text
    by_slug = {row["slug"]: row for row in r.json()}
    # project_ref org (case-insensitive) and row.workspace_ref both attribute.
    assert set(by_slug) == {"alice-dev", "bob-app", "bob-agent"}
    assert by_slug["bob-app"]["mine"] is False and by_slug["alice-dev"]["mine"] is True
    assert by_slug["bob-agent"]["workspace_ref"] == "Acme"
    assert by_slug["alice-dev"]["workspace_ref"] is None
    # The only widened fetch, and it never includes terminated rows.
    assert harness.repo.list_kwargs == [{"is_super_admin": True, "include_terminated": False}]


def test_agent_rows_never_appear(harness):
    for user in (_user(), _user("admin@example.com", uid=uuid4(), super_admin=True)):
        harness.state.user = user
        rows = harness.client.get("/foundry/workspaces/acme/runtimes").json()
        assert all(r["type"] != "agent" for r in rows)
        assert not {"bob-pod", "alice-pod"} & {r["slug"] for r in rows}


def test_non_owner_rows_use_the_reduced_projection(harness):
    r = harness.client.get("/foundry/workspaces/acme/runtimes")
    by_slug = {row["slug"]: row for row in r.json()}
    teammate = by_slug["bob-app"]
    assert set(teammate) == REDUCED_ROW_KEYS and teammate["mine"] is False
    for hidden in ("ssh_nodeport", "namespace", "owner_id", "app_command", "app_port",
                   "app_health_path", "config_source", "agent_output"):
        assert hidden not in teammate
    assert "s3cr3t" not in json.dumps(teammate)
    # The caller's own row keeps the full /runtimes shape.
    assert "namespace" in by_slug["alice-dev"] and by_slug["alice-dev"]["mine"] is True


def test_super_admin_rows_keep_the_full_shape(harness):
    harness.state.user = _user("admin@example.com", uid=uuid4(), super_admin=True)
    rows = harness.client.get("/foundry/workspaces/acme/runtimes").json()
    assert rows and all("namespace" in r and "owner_id" in r for r in rows)


def test_workspace_ref_takes_precedence_over_project_ref(harness):
    harness.state.user = _user("admin@example.com", uid=uuid4(), super_admin=True)
    acme = {r["slug"] for r in harness.client.get("/foundry/workspaces/acme/runtimes").json()}
    globex = {r["slug"] for r in harness.client.get("/foundry/workspaces/globex/runtimes").json()}
    assert "split" in globex and "split" not in acme


def test_foundry_routes_do_not_refresh_on_the_event_loop(harness):
    NoopProvisioner.calls = 0
    harness.repo.rows.append(_runtime("spinning", project_ref="acme/x",
                                      status=WorkspaceStatus.PROVISIONING))
    harness.client.get("/foundry/workspaces/acme/runtimes")
    harness.client.get(f"/foundry/workspaces/acme/runtimes/{harness.rows['alice-dev'].id}")
    assert NoopProvisioner.calls == 0


def test_row_shape_matches_the_canonical_list(harness):
    foundry = harness.client.get("/foundry/workspaces/acme/runtimes").json()
    canonical = harness.client.get("/runtimes").json()
    mine = next(r for r in canonical if r["slug"] == "alice-dev")
    assert next(r for r in foundry if r["slug"] == "alice-dev") == mine


def test_super_admin_passes_membership(harness):
    harness.state.user = _user("admin@example.com", uid=uuid4(), super_admin=True)
    rows = harness.client.get("/foundry/workspaces/globex/runtimes").json()
    assert {r["slug"] for r in rows} == {"other", "other-ws", "split"}


# ── GET /foundry/workspaces/{ref}/runtimes/{id} ──────────────────────────────

def test_detail_of_own_runtime_has_the_canonical_detail_shape(harness):
    rid = harness.rows["alice-dev"].id
    r = harness.client.get(f"/foundry/workspaces/acme/runtimes/{rid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == str(rid) and body["namespace"] == "catalyst-ws-alice-dev"
    assert set(body) == set(Workspace.model_fields)


def test_detail_of_teammates_runtime_is_the_reduced_projection(harness):
    rid = harness.rows["bob-app"].id
    r = harness.client.get(f"/foundry/workspaces/acme/runtimes/{rid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == REDUCED_ROW_KEYS | DETAIL_EXTRA_KEYS
    assert body["mine"] is False and body["project_ref"] == "ACME/shop"
    assert "s3cr3t" not in r.text and "secret output" not in r.text


def test_super_admin_detail_keeps_the_full_shape(harness):
    harness.state.user = _user("admin@example.com", uid=uuid4(), super_admin=True)
    rid = harness.rows["bob-app"].id
    body = harness.client.get(f"/foundry/workspaces/acme/runtimes/{rid}").json()
    assert set(body) == set(Workspace.model_fields)


@pytest.mark.parametrize("slug", ["bob-pod", "alice-pod"])
def test_detail_of_agent_runtime_is_404(harness, slug):
    rid = harness.rows[slug].id
    r = harness.client.get(f"/foundry/workspaces/acme/runtimes/{rid}")
    assert r.status_code == 404 and r.json() == {"detail": "Runtime not found"}


@pytest.mark.parametrize("slug", ["other", "other-ws", "loose", "split"])
def test_detail_of_another_workspaces_runtime_is_404(harness, slug):
    rid = harness.rows[slug].id
    r = harness.client.get(f"/foundry/workspaces/acme/runtimes/{rid}")
    assert r.status_code == 404 and r.json() == {"detail": "Runtime not found"}


def test_detail_of_missing_or_terminated_runtime_is_404(harness):
    gone = _runtime("gone", project_ref="acme/x", status=WorkspaceStatus.TERMINATED)
    harness.repo.rows.append(gone)
    for rid in (gone.id, uuid4()):
        r = harness.client.get(f"/foundry/workspaces/acme/runtimes/{rid}")
        assert r.status_code == 404 and r.json() == {"detail": "Runtime not found"}


def test_detail_requires_membership_before_lookup(harness):
    rid = harness.rows["other"].id
    assert harness.client.get(f"/foundry/workspaces/globex/runtimes/{rid}").status_code == 403


# ── /runtimes carries workspace_ref ──────────────────────────────────────────

def test_canonical_runtimes_list_rows_carry_workspace_ref(harness):
    harness.state.user = _user("bob@example.com", uid=BOB_ID)
    rows = {r["slug"]: r for r in harness.client.get("/runtimes").json()}
    assert rows["bob-agent"]["workspace_ref"] == "Acme"
    assert rows["bob-app"]["workspace_ref"] is None


# ── ForgejoAuthz org listing + pagination ────────────────────────────────────

def _paged_forgejo(pages_by_path, status_by_path=None):
    fj = ForgejoAuthz("http://forgejo", "admin-token")
    calls = []

    async def get_json(path, sudo=None):
        calls.append((path, sudo))
        base, _, query = path.partition("?")
        params = dict(p.split("=") for p in query.split("&") if p)
        status = (status_by_path or {}).get(base, 200)
        if status != 200:
            return status, "raw forgejo error mentioning the admin user"
        pages = pages_by_path.get(base, [])
        idx = int(params.get("page", "1")) - 1
        return 200, (pages[idx] if idx < len(pages) else [])
    fj._get_json = get_json
    return fj, calls


async def test_list_user_orgs_follows_every_page_with_sudo():
    page1 = [{"username": f"org{i:02d}"} for i in range(50)]
    page2 = [{"username": "zeta", "full_name": "Zeta"}]
    fj, calls = _paged_forgejo({"/user/orgs": [page1, page2]})
    orgs = await fj.list_user_orgs("alice")
    assert len(orgs) == 51 and orgs[-1]["username"] == "zeta"
    assert {sudo for _, sudo in calls} == {"alice"}
    assert [c[0].split("page=")[1].split("&")[0] for c in calls] == ["1", "2", "3"]


async def test_list_user_orgs_unknown_user_is_empty():
    for status in (403, 404):
        fj, _ = _paged_forgejo({}, {"/user/orgs": status})
        assert await fj.list_user_orgs("ghost") == []


async def test_list_user_orgs_other_errors_raise_without_body():
    fj, _ = _paged_forgejo({}, {"/user/orgs": 500})
    with pytest.raises(ForgejoUnavailable) as exc:
        await fj.list_user_orgs("alice")
    assert "admin user" not in str(exc.value)


async def test_list_all_orgs_pages_admin_endpoint_without_sudo():
    fj, calls = _paged_forgejo({"/admin/orgs": [[{"username": "a"}], [{"username": "b"}]]})
    assert [o["username"] for o in await fj.list_all_orgs()] == ["a", "b"]
    assert all(sudo is None for _, sudo in calls)


async def test_list_all_orgs_falls_back_to_public_org_listing():
    fj, _ = _paged_forgejo({"/orgs": [[{"username": "a"}]]}, {"/admin/orgs": 403})
    assert [o["username"] for o in await fj.list_all_orgs()] == ["a"]


async def test_pagination_stops_when_server_ignores_page():
    fj = ForgejoAuthz("http://forgejo", "admin-token")
    calls = []

    async def get_json(path, sudo=None):
        calls.append(path)
        return 200, [{"username": "same"}]
    fj._get_json = get_json
    assert [o["username"] for o in await fj.list_all_orgs()] == ["same"]
    assert len(calls) == 2


async def test_disabled_forgejo_lists_nothing():
    fj = ForgejoAuthz("http://forgejo", "")
    assert await fj.list_user_orgs("alice") == [] and await fj.list_all_orgs() == []
