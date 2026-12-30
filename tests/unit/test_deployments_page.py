"""CAT-400: the Deployments page and what it rests on.

Pinned here: the list holds exactly what ``deployment_access`` lets a caller
see and offers exactly what it lets them do; which application calls which
model is told only to someone who may see both; an unknown use is never called
unused; and what a caller says about itself is stored bounded and decides
nothing.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.routes import workspaces as ws_routes
from core.compute import first_commit
from core.compute.deploy_origin import MAX_CHARS, bounded, origin_of
from core.compute.deployment_use import use_view
from services.compute import deployment_access as app_access, deployments as page
from services.serving import deployment_access as model_access, deployments_list_api
from services.serving.router.use_log import UseLog
from tests.unit import test_shared_models as models
from tests.unit.test_shared_applications import (ADMIN, MEMBER, NAMESAKE, OWNER, ROOT, SERVICE,
                                                 STRANGER, Forgejo, Repo, _app)

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
EVERYONE = [OWNER, ADMIN, MEMBER, STRANGER, SERVICE, NAMESAKE, ROOT]


def ago(days):
    return NOW - timedelta(days=days)


# ── unused, or unknown (ac-3) ──────────────────────────────────────────────

@pytest.mark.parametrize("last,since,activity,state", [
    (None, None, (), "unknown"),                 # not recorded at all
    (None, ago(29), (ago(90),), "unknown"),      # recorded, but not for long enough
    (None, ago(31), (ago(90),), "unused"),
    (ago(45), ago(60), (ago(90),), "unused"),
    (ago(45), None, (ago(90),), "unknown"),      # recording stopped since
    (ago(45), ago(10), (ago(90),), "unknown"),   # a gap in the record
    (ago(3), ago(60), (ago(90),), "active"),
    (ago(3), None, (), "active"),
    (None, ago(60), (ago(90), ago(2), None), "active"),  # deployed two days ago
])
def test_only_30_days_of_complete_records_make_a_deployment_unused(last, since, activity, state):
    assert use_view(last_used_at=last, known_since=since, activity=activity, now=NOW)["state"] == state


# ── what a caller says about itself (ac-2) ─────────────────────────────────

def _request(headers=None, **state):
    from starlette.datastructures import Headers
    return SimpleNamespace(headers=Headers(headers or {}), state=SimpleNamespace(**state))


def test_origin_is_bounded_and_printable():
    said = origin_of(_request({
        "X-Foundry-Client": "Kaiju\x00\x1b[31m " + "x" * 500,
        "X-Foundry-Agent": "a" * 5000, "X-Foundry-Conversation": "  c\t1  "}))
    assert said["client"].startswith("Kaiju[31m x") and said["conversation"] == "c 1"
    for field, limit in MAX_CHARS.items():
        assert len(said[field] or "") <= limit
    assert bounded({"client": "x", "requested_by": "someone"}) == {
        "client": "x", "agent": None, "conversation": None, "connection": None}


def test_connection_is_what_the_middleware_established_not_a_header():
    headers = {"User-Agent": "curl/8.1 (x)", "X-Foundry-Connection": "session"}
    said = origin_of(_request(headers, authenticated_via="api_key"))
    assert (said["client"], said["connection"]) == ("curl/8.1", "api_key")
    assert origin_of(_request())["connection"] == "session"
    assert origin_of(_request(authenticated_via="mcp_internal", oauth_client_id="c1")
                     )["connection"] == "mcp:c1"
    assert origin_of(None) == bounded(None)


# ── the application half ───────────────────────────────────────────────────

@pytest.fixture
def apps(monkeypatch):
    def build(ws, facts=None, since=None):
        repo, forgejo = Repo(ws), Forgejo()
        repo.deployment_facts = lambda ids: {str(ws.id): facts or {}} if ids else {}
        repo.use_tracked_since = lambda: since
        monkeypatch.setattr(ws_routes, "get_repository", lambda: repo)
        for mod in (page, app_access):
            monkeypatch.setattr(mod, "get_forgejo", lambda: forgejo)
        app, w = FastAPI(), SimpleNamespace(ws=ws, repo=repo, forgejo=forgejo, user=OWNER)
        app.include_router(page.router)
        app.dependency_overrides[get_current_user] = lambda: w.user
        app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None

        def rows(who):
            w.user = who
            r = TestClient(app).get("/deployments/applications")
            assert r.status_code == 200, r.text
            return r.json()["deployments"]
        w.rows = rows
        return w
    return build


@pytest.mark.parametrize("tier", ["private", "workspace", "authenticated", "public"])
@pytest.mark.parametrize("who", EVERYONE, ids=lambda p: p.email)
def test_the_list_agrees_with_the_access_rule_action_by_action(apps, who, tier):
    w = apps(_app(tier))
    rows = w.rows(who)

    async def allowed():
        out = set()
        for action in app_access.Action:
            try:
                await app_access.authorize(w.ws, who, action, w.repo)
                out.add(action.value)
            except HTTPException:
                pass
        return out
    expected = asyncio.run(allowed())
    assert set(rows[0]["actions"]) == expected if rows else "view" not in expected
    if tier == "private" and who not in (OWNER, ROOT):
        assert rows == []


def test_a_group_grant_shows_the_application_with_its_level(apps):
    from models.compute import WorkspaceAccessLevel
    w = apps(_app("workspace"))
    w.repo.grants[STRANGER.id] = WorkspaceAccessLevel.EDITOR
    own = w.repo.list_workspaces_for_user
    w.repo.list_workspaces_for_user = lambda uid, *, is_super_admin=False, **k: (
        [w.ws] if uid == STRANGER.id else own(uid, is_super_admin=is_super_admin))
    row, = w.rows(STRANGER)
    assert row["role"] == "grant" and set(row["actions"]) == {"view", "inspect", "start", "stop"}


def test_a_row_carries_no_secret_and_the_last_deploys_origin(apps):
    w = apps(_app("workspace"), {
        "commit": "abc1234", "kind": "deploy", "status": "succeeded", "deployed_at": ago(5),
        "deployed_by": "Olga", "client": "Kaiju", "agent": "builder", "conversation": "c-1",
        "connection": "api_key"})
    row, = w.rows(MEMBER)
    assert "SECRET" not in str(row) and "namespace" not in row and "app_command" not in row
    assert (row["workspace"], row["project"], row["commit"]) == ("acme", "web", "abc1234")
    assert {k: row["last_deploy"][k] for k in ("by", "client", "agent", "conversation")} == {
        "by": "Olga", "client": "Kaiju", "agent": "builder", "conversation": "c-1"}


def test_an_application_never_deployed_again_shows_who_created_it(apps):
    row, = apps(_app(), {"created": {"by": str(OWNER.id), "client": "Kaiju"},
                         "created_by": "Olga"}).rows(OWNER)
    assert (row["last_deploy"]["kind"], row["last_deploy"]["by"], row["last_deploy"]["client"]
            ) == ("create", "Olga", "Kaiju")


def test_use_is_known_only_for_private_applications_and_from_when_they_became_so(apps):
    old = datetime.now(timezone.utc) - timedelta(days=90)
    recent = datetime.now(timezone.utc) - timedelta(days=3)

    def state(tier, **facts):
        ws = _app(tier).model_copy(update={"created_at": old})
        return apps(ws, facts, since=old).rows(OWNER)[0]["use"]["state"]
    assert state("private") == "unused"
    assert state("private", private_since=recent) == "unknown"
    assert state("private", last_opened_at=recent) == "active"
    assert state("workspace") == "unknown"


# ── recording that an application was opened ───────────────────────────────

def test_only_the_owner_opening_a_private_application_counts_and_not_every_request():
    page._opened.clear()
    repo = MagicMock()
    shared, private = _app("workspace"), _app("private")

    async def go():
        await page.note_opened(repo, shared, OWNER)
        await page.note_opened(repo, private, ROOT)   # refused by its tier
        assert not repo.note_opened.called
        for _ in range(3):
            await page.note_opened(repo, private, OWNER)
    asyncio.run(go())
    repo.note_opened.assert_called_once_with(private.id)


def test_a_failed_record_does_not_close_the_application_and_is_tried_again():
    page._opened.clear()
    repo, ws = MagicMock(), _app("private")
    repo.note_opened.side_effect = [RuntimeError("no database"), None]

    async def go():
        await page.note_opened(repo, ws, OWNER)
        await page.note_opened(repo, ws, OWNER)
    asyncio.run(go())
    assert repo.note_opened.call_count == 2


# ── the commit of a new application ────────────────────────────────────────

@pytest.mark.parametrize("answer,commit", [
    ("COMMIT:abc1234 main\n", "abc1234"), ("", None), ("COMMIT: ", None),
    ("COMMIT:$(reboot) main", None)])
def test_first_commit_is_read_once_per_start(answer, commit):
    first_commit._asked.clear()
    ws = SimpleNamespace(id=uuid4(), slug="s", namespace="n", last_started_at=None, ready_at=NOW)
    repo, k8s = MagicMock(), SimpleNamespace(exec_in_workspace=AsyncMock(return_value=answer))
    repo.get_deploys.return_value = []

    async def go():
        await first_commit.record_first_commit(repo, k8s, ws)
        await first_commit.record_first_commit(repo, k8s, ws)
    asyncio.run(go())
    assert k8s.exec_in_workspace.await_count == 1
    if commit:
        repo.record_first_commit.assert_called_once_with(ws.id, commit, "main", NOW.isoformat())
    else:
        assert not repo.record_first_commit.called


# ── the model half ─────────────────────────────────────────────────────────

def _model_app(who, *, access="workspace", authz=None, calls=(), since=None):
    authz = authz or models.Authz()
    dep = models.Deployments(access)
    dep.row.update(workspace="acme", project="web", name="Churn", slug="churn",
                   resource_profile="small", created_at=ago(90), owner_name="Olga",
                   commit="abc1234", active_version=2)
    dep.list_live = lambda: [dep.row]
    dep.list_calls = lambda ids: [dict(c) for c in calls if c["deployment_id"] in ids]
    dep.use_tracked_since = lambda: since
    app = FastAPI()
    app.state.deployments, app.state.authz = dep, authz
    app.include_router(deployments_list_api.router)
    app.dependency_overrides[get_current_user] = lambda: who
    r = TestClient(app).get("/deployments")
    assert r.status_code == 200, r.text
    return r.json(), dep


class ListingAuthz(models.Authz):
    async def list_user_orgs(self, username):
        return [{"username": "acme"}] if username in ("ada", "mo", "olga") else []


@pytest.mark.parametrize("access", ["private", "workspace"])
@pytest.mark.parametrize("read,write", [(True, True), (True, False), (False, False)])
@pytest.mark.parametrize("who", [models.OWNER, models.ADMIN, models.MEMBER, models.STRANGER,
                                 models.SERVICE, models.ROOT], ids=lambda p: p.email)
def test_the_model_list_agrees_with_the_access_rule_action_by_action(who, access, read, write):
    authz = ListingAuthz()
    authz.read, authz.write = read, write
    body, dep = _model_app(who, access=access, authz=authz)
    registry = MagicMock()
    registry.get_model.return_value = {"id": "m-1"}
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        authz=authz, deployments=dep, registry=registry)))

    async def allowed():
        out = set()
        for action in model_access.Action:
            try:
                await model_access.authorize(request, who, "acme", "web", "churn", action)
                out.add(action.value)
            except HTTPException:
                pass
        return out
    expected, rows = asyncio.run(allowed()), body["deployments"]
    assert set(rows[0]["actions"]) == expected if rows else "view" not in expected
    if access == "private" and who not in (models.OWNER, models.ROOT):
        assert rows == []
    assert "runtime_url" not in str(body)


def _call(tier, owner=OWNER):
    return {"runtime_id": f"app-{tier}", "deployment_id": "dep-1", "last_called_at": NOW,
            "owner_id": str(owner.id), "type": "application", "access_tier": tier,
            "workspace_ref": None, "project_ref": "acme/web"}


def test_a_call_is_told_only_to_someone_who_may_see_both_sides():
    calls = [_call("private"), _call("workspace")]

    def seen(who, access="workspace"):
        body, _ = _model_app(who, access=access, authz=ListingAuthz(), calls=calls)
        return {c["runtime_id"] for c in body["calls"]}
    assert seen(models.OWNER) == {"app-private", "app-workspace"} == seen(models.ROOT)
    assert seen(models.MEMBER) == {"app-workspace"} == seen(models.ADMIN)
    # The model is private: not even the shared application that calls it is named.
    assert seen(models.MEMBER, access="private") == set()


def test_a_model_uncalled_for_30_recorded_days_is_unused():
    old = datetime.now(timezone.utc) - timedelta(days=60)
    assert _model_app(models.OWNER, since=old)[0]["deployments"][0]["use"]["state"] == "unused"
    assert _model_app(models.OWNER)[0]["deployments"][0]["use"]["state"] == "unknown"


# ── the router's report ────────────────────────────────────────────────────

def test_the_router_keeps_a_report_that_failed_and_reports_when_idle(monkeypatch):
    import httpx
    sent, up = [], {"ok": False}

    async def post(self, url, json=None, headers=None, **_k):
        assert url.endswith("/internal/serving/use") and headers["X-Internal-Token"] == "t"
        sent.append(json)
        return httpx.Response(200 if up["ok"] else 500, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    log = UseLog()
    log.saw({"id": "d1"}, {"id": "tok", "kind": "instance_token"})
    log.saw({"id": "d2"}, {"id": "k", "kind": "key"})
    log.saw({"id": "d2"}, None)
    assert asyncio.run(log.report("http://cp", "t")) is False
    up["ok"] = True
    assert asyncio.run(log.report("http://cp", "t")) is True
    assert sent[0] == sent[1] == {"deployment_ids": ["d1", "d2"], "instance_calls": [("d1", "tok")]}
    assert asyncio.run(log.report("http://cp", "t")) is True
    assert sent[2] == {"deployment_ids": [], "instance_calls": []}


# ── a deploy call records its origin, and nothing is decided by it ─────────

def test_a_deploy_records_the_person_from_the_credential_and_the_rest_as_reported():
    from services.compute import runtimes
    from tests.unit import app_deploy_fakes as fakes
    repo, who = fakes.FakeRepo(), {"user": fakes.user()}
    app = FastAPI()
    app.include_router(runtimes.router)
    app.dependency_overrides[get_current_user] = lambda: who["user"]
    app.dependency_overrides[ws_routes.require_workspaces_enabled] = lambda: None
    said = {"X-Foundry-Client": "Kaiju", "X-Foundry-Agent": "builder",
            "X-Foundry-Conversation": "conv-1"}
    path = f"/runtimes/{fakes.RUNTIME_ID}"
    with fakes.Ctx(repo), TestClient(app) as client:
        # Claiming to be the portal, or the owner's agent, opens nothing.
        who["user"] = fakes.user(fakes.OTHER_ID)
        refused = client.post(f"{path}/deploy", json={"ref": "main"},
                              headers={**said, "X-Foundry-Client": "Foundry portal"})
        assert refused.status_code == 404 and not repo.rows
        who["user"] = fakes.user()
        assert client.post(f"{path}/deploy", json={"ref": "main", "wait": True},
                           headers=said).status_code == 200
        body = client.get(f"{path}/deploys").json()
    row = repo.only_row()
    assert row["requested_by"] == fakes.OWNER_ID
    assert {k: body["attempts"][0][k] for k in (
        "commit_sha", "requested_by_name", "client", "agent", "conversation", "connection")} == {
        "commit_sha": "def5678", "requested_by_name": "Dev", "client": "Kaiju",
        "agent": "builder", "conversation": "conv-1", "connection": "session"}


# ── nothing is deleted automatically (ac-3) ────────────────────────────────

async def test_the_reaper_removes_only_what_is_not_a_deployment(monkeypatch):
    from core.compute import reconciler
    from models.compute import RuntimeType, WorkspaceStatus
    old = datetime.now(timezone.utc) - timedelta(days=400)

    def rt(rtype, status, **extra):
        return _app("private", rtype=rtype, status=status, name=f"{rtype.value}-{status.value}"
                    ).model_copy(update={"updated_at": old, "last_stopped_at": old, **extra})
    app, dev, model = RuntimeType.APPLICATION, RuntimeType.DEVELOPMENT, RuntimeType.MODEL
    stopped = [rt(t, WorkspaceStatus.STOPPED) for t in (app, dev, model)]
    failed = [rt(t, WorkspaceStatus.ERROR) for t in (app, dev)]
    deleted = rt(app, WorkspaceStatus.TERMINATED, terminated_at=old)
    repo, k8s, prov = MagicMock(), AsyncMock(), MagicMock()
    repo.get_reaper_config.return_value = {
        "delete_enabled": True, "delete_after_hibernated_days": 1, "orphan_retention_hours": 1}
    repo.list_workspaces_for_user.side_effect = lambda *_a, include_terminated, **_k: (
        [*stopped, *failed, deleted] if include_terminated else [*stopped, *failed])
    by_id = {w.id: w for w in stopped + failed}
    prov.refresh_workspace_runtime_status = AsyncMock(side_effect=lambda i: by_id[i])
    prov.delete_workspace, prov.purge_workspace = AsyncMock(), AsyncMock()
    monkeypatch.setattr(reconciler, "WorkspaceProvisioner", lambda **_k: prov)
    monkeypatch.setattr("core.event_publishers.publish_runtime_event", lambda *a, **k: None)
    await reconciler.reconcile_once(repo, k8s, orphan_cleanup=False)
    assert [c.args[0] for c in prov.delete_workspace.await_args_list] == [stopped[1].id]
    # A failed development container, and an application somebody deleted.
    assert {c.args[0] for c in prov.purge_workspace.await_args_list} == {failed[1].id, deleted.id}
