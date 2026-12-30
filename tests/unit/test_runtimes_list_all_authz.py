"""``GET /runtimes?all=true`` authorization (Hadron WS c17e48c1).

The BFF calls ``all=true`` on behalf of ORDINARY Project members so everyone
sees every Runtime in their Project. That must NOT hand any authenticated
caller every tenant's Runtimes: a non-admin gets only rows they own plus rows
attributed (``workspace_ref`` wins, else the ``project_ref`` org, lower-cased)
to a Forgejo org they belong to. Unattributed rows are owner-only; service
accounts and Forgejo failures fail closed to own rows.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute.forgejo_authz import ForgejoUnavailable
from models.compute import RuntimeType, Workspace, WorkspaceStatus
from services.compute import runtimes as runtimes_module

ALICE_ID = UUID("11111111-1111-1111-1111-111111111111")
BOB_ID = UUID("22222222-2222-2222-2222-222222222222")


def _user(email="alice@example.com", *, uid=ALICE_ID, super_admin=False, service_account=False):
    return SimpleNamespace(id=uid, email=email, display_name="X",
                           is_super_admin=super_admin, is_service_account=service_account)


def _runtime(slug, *, owner=BOB_ID, project_ref=None, workspace_ref=None):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug=slug, name=slug, description=None, status=WorkspaceStatus.READY,
        type=RuntimeType.DEVELOPMENT, app_command=None, agent_output=None, lake_key_id=uuid4(),
        status_message=None, runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5, namespace=f"catalyst-ws-{slug}",
        ingress_host="h.example", ssh_nodeport=None, locked=False, owner_id=owner,
        owner_name="Owner", project_ref=project_ref, workspace_ref=workspace_ref,
        created_at=now - timedelta(minutes=5), updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
    )


class FakeForgejo:
    def __init__(self, members=None, *, enabled=True, unavailable=False):
        self.enabled = enabled
        self.members = members or {}          # org -> {shadow username}
        self.unavailable = unavailable
        self.user_org_calls = []

    async def is_same_person(self, username, email):
        return email == f"{username}@example.com"

    async def list_user_orgs(self, username):
        self.user_org_calls.append(username)
        if self.unavailable:
            raise ForgejoUnavailable("down")
        return [{"username": org} for org, users in sorted(self.members.items())
                if username in users]


class FakeRepo:
    def __init__(self, rows):
        self.rows = rows
        self.list_kwargs = []

    def list_workspaces_for_user(self, user_id, **kwargs):
        self.list_kwargs.append(kwargs)
        return [r for r in self.rows if kwargs.get("is_super_admin") or r.owner_id == user_id]


class NoopProvisioner:
    async def refresh_workspace_runtime_status(self, ws_id):
        raise RuntimeError("k8s unavailable in unit tests")


@pytest.fixture
def harness(monkeypatch):
    rows = {
        "alice-own": _runtime("alice-own", owner=ALICE_ID, project_ref="globex/site"),
        "alice-loose": _runtime("alice-loose", owner=ALICE_ID),
        "acme-proj": _runtime("acme-proj", project_ref="acme/shop"),
        "acme-upper": _runtime("acme-upper", project_ref="ACME/Shop"),
        "acme-ws": _runtime("acme-ws", workspace_ref="Acme"),
        "globex-proj": _runtime("globex-proj", project_ref="globex/site"),
        "globex-ws": _runtime("globex-ws", workspace_ref="globex"),
        "loose": _runtime("loose"),
        # workspace_ref wins over the project_ref org (precedence, not OR).
        "split-out": _runtime("split-out", workspace_ref="globex", project_ref="acme/x"),
        "split-in": _runtime("split-in", workspace_ref="acme", project_ref="globex/x"),
    }
    repo = FakeRepo(list(rows.values()))
    forgejo = FakeForgejo({"acme": {"alice"}, "globex": {"carol"}})
    monkeypatch.setattr(runtimes_module, "get_repository", lambda: repo)
    monkeypatch.setattr(ws_routes, "get_provisioner", lambda: NoopProvisioner())
    monkeypatch.setattr(runtimes_module, "get_forgejo", lambda: forgejo)

    app = FastAPI()
    app.include_router(runtimes_module.router)
    app.include_router(runtimes_module.alias_router)
    state = SimpleNamespace(user=_user())
    app.dependency_overrides[get_current_user] = lambda: state.user
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    return SimpleNamespace(client=TestClient(app), state=state, repo=repo, forgejo=forgejo)


def _slugs(resp):
    assert resp.status_code == 200, resp.text
    return sorted(r["slug"] for r in resp.json())


MEMBER_VISIBLE = ["acme-proj", "acme-upper", "acme-ws", "alice-loose", "alice-own", "split-in"]
OWN_ONLY = ["alice-loose", "alice-own"]


def test_super_admin_all_true_sees_every_row(harness):
    harness.state.user = _user("admin@example.com", super_admin=True)
    assert len(_slugs(harness.client.get("/runtimes?all=true"))) == 10
    assert harness.forgejo.user_org_calls == []


def test_member_all_true_sees_own_and_member_org_rows_only(harness):
    assert _slugs(harness.client.get("/runtimes?all=true")) == MEMBER_VISIBLE
    assert harness.repo.list_kwargs[-1]["is_super_admin"] is True


def test_member_never_sees_other_orgs_or_unattributed_rows(harness):
    slugs = _slugs(harness.client.get("/runtimes?all=true"))
    for hidden in ("globex-proj", "globex-ws", "loose", "split-out"):
        assert hidden not in slugs


def test_plain_api_key_user_is_treated_like_a_member(harness):
    harness.state.user = _user("alice@example.com", service_account=False)
    assert _slugs(harness.client.get("/runtimes?all=true")) == MEMBER_VISIBLE


def test_forgejo_is_queried_once_per_request_with_shadow_username(harness):
    harness.client.get("/runtimes?all=true")
    assert harness.forgejo.user_org_calls == ["alice"]


def test_member_of_several_orgs_sees_each(harness):
    harness.forgejo.members["globex"].add("alice")
    slugs = _slugs(harness.client.get("/runtimes?all=true"))
    assert {"globex-proj", "globex-ws", "split-out", "acme-proj"} <= set(slugs)
    assert "loose" not in slugs


@pytest.mark.parametrize("kwargs", [
    {"email": "bot@service-account.local"},
    {"email": "bot@example.com", "service_account": True},
])
def test_service_account_all_true_gets_own_rows_only(harness, kwargs):
    harness.state.user = _user(**kwargs)
    assert _slugs(harness.client.get("/runtimes?all=true")) == OWN_ONLY
    assert harness.forgejo.user_org_calls == []


def test_forgejo_error_fails_closed_to_own_rows(harness):
    harness.forgejo.unavailable = True
    assert _slugs(harness.client.get("/runtimes?all=true")) == OWN_ONLY


def test_forgejo_disabled_fails_closed_to_own_rows(harness):
    harness.forgejo.enabled = False
    assert _slugs(harness.client.get("/runtimes?all=true")) == OWN_ONLY


def test_user_without_forgejo_identity_gets_own_rows_only(harness):
    harness.state.user = _user("")
    assert _slugs(harness.client.get("/runtimes?all=true")) == OWN_ONLY


def test_all_false_is_unchanged_for_members(harness):
    assert _slugs(harness.client.get("/runtimes")) == OWN_ONLY
    assert harness.repo.list_kwargs[-1]["is_super_admin"] is False
    assert harness.forgejo.user_org_calls == []


def test_all_false_is_unchanged_for_super_admin(harness):
    harness.state.user = _user("admin@example.com", super_admin=True)
    assert len(_slugs(harness.client.get("/runtimes"))) == 10
    assert harness.repo.list_kwargs[-1]["is_super_admin"] is True


def test_deprecated_instances_alias_enforces_the_same_rule(harness):
    assert _slugs(harness.client.get("/instances?all=true")) == MEMBER_VISIBLE


def test_response_projection_is_unchanged(harness):
    row = next(r for r in harness.client.get("/runtimes?all=true").json() if r["slug"] == "acme-ws")
    assert row["mine"] is False and row["workspace_ref"] == "Acme"
    assert {"id", "slug", "owner_id", "project_ref", "status", "namespace"} <= set(row)
