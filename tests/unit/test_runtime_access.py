"""CAT-391: PATCH /runtimes/{id}/access, changing an application's access tier
after creation.

Pinned: only the owner (or a super-admin) may change it; a change between
private / workspace / authenticated writes the row and touches nothing else
(the forward-auth reads the row on each request); a change to or from public
re-rolls the workload because only that changes the Ingress; going public
keeps creation's gate and needs a Workspace admin; refusals write nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from api.routes.workspaces import require_workspaces_enabled
from models.compute import AccessTier, RuntimeType, Workspace, WorkspaceStatus
from services.compute import runtime_access, runtimes as runtimes_module


def _ws(owner, *, status=WorkspaceStatus.READY, rtype=RuntimeType.APPLICATION,
        locked=False, tier="workspace"):
    now = datetime.now(timezone.utc)
    return Workspace(
        id=uuid4(), slug="app1", name="app1", description=None, status=status, type=rtype,
        app_command="python app.py", app_port=8000, app_health_path="/",
        status_message=None, runtime_id=uuid4(), package_id=None, template_id=None,
        cpus=1.0, memory_mb=1024, storage_gb=5, namespace="catalyst-ws-app1",
        ingress_host="h.example", ssh_nodeport=None, locked=locked, owner_id=owner,
        owner_name="Owner", created_at=now, updated_at=now, ready_at=None,
        last_started_at=None, last_stopped_at=None, terminated_at=None,
        subdomain="app1", access_tier=AccessTier(tier), project_ref="acme/churn",
    )


class FakeRepo:
    def __init__(self, ws, container_status="ready"):
        self.ws, self.updates, self.container_status = ws, [], container_status
        self.audits = []

    def get_runtime(self, _id):
        return SimpleNamespace(id=_id, status=SimpleNamespace(value=self.container_status))

    def get_workspace(self, _id):
        return self.ws

    def resolve_effective_access(self, _id, _user_id):
        return None

    def log_deployment_audit(self, *, action, actor_id, details, workspace_id=None):
        self.audits.append((action, details["outcome"]))

    def update_workspace_access_tier(self, workspace_id, tier):
        self.updates.append((workspace_id, tier))
        self.ws = self.ws.model_copy(update={"access_tier": AccessTier(tier)})


class FakeProvisioner:
    def __init__(self, fail=False):
        self.rerolled, self.fail = [], fail

    async def reapply_workspace_deployment(self, workspace_id, actor_id):
        self.rerolled.append(workspace_id)
        if self.fail:
            raise RuntimeError("k8s said no, with detail that must not leak")


def _user(*, super_admin=False):
    return SimpleNamespace(id=uuid4(), email="o@example.com", is_super_admin=super_admin)


@pytest.fixture
def make(monkeypatch):
    def build(ws_kwargs=None, *, caller=None, allow_public=True, ws_admin=True,
              container_status="ready", reroll_fails=False):
        owner = _user()
        ws = _ws(owner.id, **(ws_kwargs or {}))
        repo, prov, events = FakeRepo(ws, container_status), FakeProvisioner(reroll_fails), []
        admin_checks = []

        async def is_admin(workspace_ref, user):
            admin_checks.append(workspace_ref)
            return ws_admin or bool(getattr(user, "is_super_admin", False))

        for mod in (ws_routes, runtimes_module):
            monkeypatch.setattr(mod, "get_repository", lambda: repo)
        monkeypatch.setattr(ws_routes, "get_provisioner", lambda: prov)
        monkeypatch.setattr(ws_routes, "get_compute_settings",
                            lambda: SimpleNamespace(apps_allow_public=allow_public))
        monkeypatch.setattr(ws_routes, "_require_module_edit", lambda _u: None)
        monkeypatch.setattr(ws_routes, "_hydrate_workspace_effective", lambda _u, w: w)
        monkeypatch.setattr(ws_routes, "publish_runtime_event",
                            lambda *a, **k: events.append((a, k)))
        monkeypatch.setattr(runtime_access, "_is_workspace_admin", is_admin)
        app = FastAPI()
        app.include_router(runtime_access.router)
        app.dependency_overrides[get_current_user] = lambda: caller or owner
        app.dependency_overrides[require_workspaces_enabled] = lambda: None
        return SimpleNamespace(client=TestClient(app), repo=repo, prov=prov, ws=ws,
                               events=events, admin_checks=admin_checks)
    return build


def _patch(h, tier):
    return h.client.patch(f"/runtimes/{h.ws.id}/access", json={"access_tier": tier})


@pytest.mark.parametrize("start,target", [
    ("workspace", "private"), ("private", "workspace"),
    ("private", "authenticated"), ("authenticated", "private"),
])
def test_owner_changes_tier_without_touching_the_workload(make, start, target):
    h = make({"tier": start})
    r = _patch(h, target)
    assert r.status_code == 200, r.text
    assert h.repo.updates == [(h.ws.id, target)]
    assert h.prov.rerolled == []
    assert r.json()["access_tier"] == target and r.json()["rolled"] is False
    data = h.events[0][1]["data"]
    assert (data["access_tier"], data["previous_access_tier"]) == (target, start)


@pytest.mark.parametrize("status", [WorkspaceStatus.PROVISIONING, WorkspaceStatus.STOPPED])
def test_tier_change_that_is_not_public_works_in_any_live_state(make, status):
    h = make({"status": status, "tier": "workspace"})
    assert _patch(h, "private").status_code == 200
    assert h.repo.updates == [(h.ws.id, "private")] and h.prov.rerolled == []


def test_same_tier_is_a_no_op(make):
    h = make({"tier": "private"})
    r = _patch(h, "private")
    assert r.status_code == 200 and r.json()["rolled"] is False
    assert h.repo.updates == [] and h.events == []


@pytest.mark.parametrize("target", ["private", "workspace", "public"])
def test_someone_else_cannot_change_the_tier(make, target):
    h = make({"tier": "authenticated"}, caller=_user())
    assert _patch(h, target).status_code == 404
    assert h.repo.audits == [("access", "refused")]
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_super_admin_may_change_the_tier(make):
    h = make({"tier": "private"}, caller=_user(super_admin=True))
    assert _patch(h, "workspace").status_code == 200


def test_unknown_tier_and_unknown_fields_are_422(make):
    h = make()
    assert _patch(h, "everyone").status_code == 422
    r = h.client.patch(f"/runtimes/{h.ws.id}/access",
                       json={"access_tier": "private", "owner_id": str(uuid4())})
    assert r.status_code == 422
    assert h.repo.updates == []


def test_not_an_application_is_409(make):
    h = make({"rtype": RuntimeType.DEVELOPMENT})
    assert _patch(h, "private").status_code == 409
    assert h.repo.updates == []


def test_locked_and_terminated_are_refused(make):
    assert _patch(make({"locked": True}), "private").status_code == 409
    assert _patch(make({"status": WorkspaceStatus.TERMINATED}), "private").status_code == 404


# -- to and from public: the Ingress changes, so the workload is re-rolled ---

def test_public_to_private_rerolls_a_live_application(make):
    h = make({"tier": "public"})
    r = _patch(h, "private")
    assert r.status_code == 200, r.text
    assert h.repo.updates == [(h.ws.id, "private")]
    assert h.prov.rerolled == [h.ws.id]
    assert r.json()["rolled"] is True


def test_public_to_private_on_a_stopped_application_only_persists(make):
    h = make({"tier": "public", "status": WorkspaceStatus.STOPPED})
    r = _patch(h, "private")
    assert r.status_code == 200 and r.json()["rolled"] is False
    assert h.repo.updates == [(h.ws.id, "private")] and h.prov.rerolled == []


def test_leaving_public_needs_no_publish_right(make):
    h = make({"tier": "public"}, allow_public=False, ws_admin=False)
    assert _patch(h, "workspace").status_code == 200
    assert h.admin_checks == []


def test_tier_is_saved_before_the_reroll_and_a_failure_does_not_leak(make):
    h = make({"tier": "public"}, reroll_fails=True)
    r = _patch(h, "private")
    assert r.status_code == 502
    assert "k8s" not in r.text
    assert h.repo.updates == [(h.ws.id, "private")]


@pytest.mark.parametrize("start,target", [("public", "private"), ("workspace", "public")])
def test_busy_application_cannot_cross_public(make, start, target):
    h = make({"tier": start, "status": WorkspaceStatus.PROVISIONING})
    assert _patch(h, target).status_code == 409
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_container_not_ready_refuses_before_saving(make):
    h = make({"tier": "public"}, container_status="building")
    assert _patch(h, "private").status_code == 409
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_going_public_rerolls_when_allowed(make):
    h = make({"tier": "workspace"})
    r = _patch(h, "public")
    assert r.status_code == 200 and r.json()["rolled"] is True
    assert h.repo.updates == [(h.ws.id, "public")]
    assert h.admin_checks == ["acme"]


def test_going_public_needs_the_platform_flag(make):
    h = make({"tier": "workspace"}, allow_public=False)
    assert _patch(h, "public").status_code == 403
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_going_public_needs_a_workspace_admin(make):
    h = make({"tier": "workspace"}, ws_admin=False)
    assert _patch(h, "public").status_code == 403
    assert h.repo.updates == [] and h.prov.rerolled == []


def test_super_admin_may_publish_without_the_flag(make):
    h = make({"tier": "workspace"}, caller=_user(super_admin=True),
             allow_public=False, ws_admin=False)
    assert _patch(h, "public").status_code == 200


@pytest.mark.parametrize("enabled,owner,expected", [
    (True, True, True), (True, False, False), (False, True, False), (True, RuntimeError("git is down"), False)])
async def test_a_workspace_admin_is_an_owner_of_the_organization_and_a_failure_refuses(enabled, owner, expected):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from services.compute.workspace_membership import is_workspace_admin

    asked = AsyncMock(side_effect=owner if isinstance(owner, Exception) else None, return_value=owner)
    forgejo = SimpleNamespace(enabled=enabled, is_org_owner=asked,
                              is_same_person=AsyncMock(return_value=True))
    user = SimpleNamespace(email="Alice@example.com", is_super_admin=False)
    assert await is_workspace_admin("acme", user, lambda: forgejo) is expected
    if enabled:
        asked.assert_awaited_once_with("acme", "alice")
