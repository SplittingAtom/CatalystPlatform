"""A deploy reads the project with a token of its own (CAT-417).

ac-1  a deploy works after the token the application was made with is deleted
ac-2  the token is read-only, the application owner's, and gone afterwards
ac-3  it is not left on the volume, on a command line or in the deploy record
ac-4  an application made before this works as it is

The scripts run in real clones, against a Git server that asks for a token.
"""

from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import repeat
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest

from core.compute.config import get_compute_settings
from core.compute.k8s_client import K8sClient
from models.compute import RuntimeType
from services.compute import app_deploys, push_token
from services.compute.runtimes import deploy_runtime, rollback_runtime
from tests.unit.app_deploy_fakes import (CRASH_LOOP, OTHER_ID, RUNTIME_ID, Ctx, FakePod, FakeRepo,
                                         container, settle, user)
from tests.unit.test_serving_model_runtime_type import _provisioner, _resolve

HISTORY = [{"sha": "def5678", "ref": "main", "at": "t1", "note": ""},
           {"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}]


class Forgejo:
    """The token calls of ForgejoAuthzClient."""
    enabled = basic_enabled = True

    def __init__(self):
        self.token, self.minted, self.alive, self.active = "fresh-token", [], set(), True
        self.revokes = repeat(True)

    async def is_same_person(self, username, email):
        return self.active

    async def prune_clone_tokens(self, username, max_age):
        return 0

    async def mint_token(self, username, *, prefix, scopes):
        if self.token is None:
            return None
        self.minted.append((username, prefix, scopes))
        self.alive.add(self.token)
        return 7, self.token

    async def delete_token(self, username, token_id):
        done = next(self.revokes)
        if done:
            self.alive.discard(self.token)
        return done


@pytest.fixture
def forgejo(monkeypatch):
    fake = Forgejo()
    monkeypatch.setattr("services.compute.workspace_membership.get_forgejo", lambda: fake)
    return fake


async def deploy(pod, by=None, call=deploy_runtime, payload=None, repo=None) -> dict:
    with Ctx(repo or FakeRepo(), pod) as ctx:
        await call(RUNTIME_ID, payload if payload is not None else {"ref": "main"}, by or user())
        await settle()
    return ctx.repo.only_row()


# ── ac-2: whose token, and for how long ─────────────────────────────────────

@pytest.mark.parametrize("by", [user(), user(OTHER_ID, super_admin=True)], ids=["owner", "admin"])
@pytest.mark.parametrize("status", [container(), CRASH_LOOP], ids=["app", "deploy-pod"])
async def test_the_fetch_gets_a_read_only_token_of_the_owner_on_stdin_only(forgejo, status, by):
    pod = FakePod(status=status)
    row = await deploy(pod, by)
    assert row["status"] == "succeeded" and row["requested_by"] == by.id
    assert forgejo.minted == [("olga", "catalyst-deploy-", ["read:repository"])]
    assert pod.stdin == {"fetch": "fresh-token\n", "install": None, "checkout": None}
    assert "fresh-token" not in str(pod.scripts) and forgejo.alive == set()


@pytest.mark.parametrize("fetch", ["FETCH_FAIL\nfatal: fresh-token refused", TimeoutError,
                                   ConnectionError("fresh-token")])
async def test_a_failed_fetch_leaves_no_token(forgejo, fetch):
    pod = FakePod(fetch=fetch)
    if not isinstance(fetch, str):
        pod._run = AsyncMock(side_effect=fetch)
    row = await deploy(pod)
    assert row["status"] == "failed" and forgejo.alive == set()
    assert "fresh-token" not in str(row)


async def test_a_deploy_cut_off_at_the_fetch_leaves_no_token(forgejo):
    pod = FakePod()
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod):
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        for _ in range(1000):
            await asyncio.sleep(0)
        assert forgejo.alive and pod.calls == ["fetch"]
        for task in list(app_deploys._TASKS):
            task.cancel()
        await settle()
    assert forgejo.alive == set()


async def test_revoking_is_tried_again(forgejo, monkeypatch):
    forgejo.revokes, forgejo.alive = iter([False, True]), {"fresh-token"}
    monkeypatch.setattr(app_deploys.asyncio, "sleep", AsyncMock())
    await app_deploys._revoke(push_token.PushCredential("dev", "fresh-token", 7))
    assert forgejo.alive == set()


async def test_a_rollback_needs_no_token_whoever_asks(forgejo):
    pod = FakePod(checkout="SHA:abc1234")
    row = await deploy(pod, user(OTHER_ID, super_admin=True), rollback_runtime, {},
                       FakeRepo(HISTORY))
    assert row["status"] == "succeeded" and forgejo.minted == []
    assert "git fetch" not in pod.script("fetch") and pod.stdin["fetch"] is None


async def test_an_owner_without_an_active_git_account_fails_the_deploy(forgejo):
    forgejo.active = False
    pod = FakePod()
    row = await deploy(pod)
    assert "no Git access could be issued for the application's owner" in row["reason"]
    assert pod.calls == [] and forgejo.minted == []


async def test_where_no_token_can_be_minted_the_clones_own_is_used(forgejo):
    forgejo.basic_enabled = False
    pod = FakePod()
    assert (await deploy(pod))["status"] == "succeeded"
    assert "git fetch --all" in pod.script("fetch")


# ── ac-1, ac-3, ac-4: real clones ───────────────────────────────────────────

GIT_ENV = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**GIT_ENV, "HOME": str(cwd)}).stdout.strip()


@pytest.fixture
def server(tmp_path):
    """``git http-backend`` behind basic auth. ``valid`` are the live tokens."""
    root, valid, no_access = tmp_path / "srv", {"creation-token"}, set()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            sent = self.headers.get("Authorization", "")[6:]
            token = base64.b64decode(sent).decode().removeprefix("oauth2:")
            if token not in valid:
                self.send_response(404 if token in no_access else 401)
                self.send_header("WWW-Authenticate", 'Basic realm="git"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            path, _, query = self.path.partition("?")
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            out = subprocess.run(["git", "http-backend"], input=data, capture_output=True, env={
                "PATH": os.environ["PATH"], "GIT_PROJECT_ROOT": str(root), "PATH_INFO": path,
                "GIT_HTTP_EXPORT_ALL": "1", "QUERY_STRING": query, "REQUEST_METHOD": self.command,
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""),
                "GIT_PROTOCOL": self.headers.get("Git-Protocol", "")}).stdout
            head, _, body = out.partition(b"\r\n\r\n")
            self.send_response(200)
            for line in head.decode().splitlines():
                name, _, value = line.partition(": ")
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET

        def log_message(self, *args):
            pass

    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-qb", "main")
    git(work, "commit", "-q", "--allow-empty", "-m", "one")
    git(work, "clone", "-q", "--bare", str(work), str(root / "acme/web.git"))
    git(work, "remote", "add", "origin", str(root / "acme/web.git"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    at = f"127.0.0.1:{httpd.server_port}/acme/web.git"
    volume = tmp_path / "volume"
    git(tmp_path, "clone", "-q", f"http://oauth2:creation-token@{at}", str(volume))
    valid.clear()                                    # the creation token is deleted

    def push(branch="main") -> str:
        git(work, "checkout", "-qB", branch)
        git(work, "commit", "-q", "--allow-empty", "-m", "more")
        git(work, "push", "-q", "origin", branch)
        return git(work, "rev-parse", "HEAD")

    yield SimpleNamespace(url=f"http://{at}", valid=valid, no_access=no_access, volume=volume, push=push)
    httpd.shutdown()


def run(script: str, server, token="") -> str:
    return subprocess.run(["sh", "-c", script.replace("/home/workspace", str(server.volume))],
                          input=token + "\n", capture_output=True, text=True,
                          env={**GIT_ENV, "HOME": str(server.volume.parent)}).stdout


def on_volume(server, text: str) -> bool:
    return any(text.encode() in p.read_bytes()
               for p in server.volume.rglob("*") if p.is_file())


@pytest.mark.parametrize("branch", ["main", "feature"])
def test_an_application_whose_creation_token_is_gone_can_be_deployed(server, branch):
    assert on_volume(server, "creation-token")
    new = server.push(branch)
    assert "FETCH_FAIL" in run(app_deploys._fetch_script(branch), server)
    server.valid.add("fresh-token")
    out = run(app_deploys._fetch_script(branch, url=server.url), server, "fresh-token")
    assert f"TARGET:{new}" in out and "fresh-token" not in out
    server.valid.clear()                             # revoked before the checkout
    assert new.startswith(run(app_deploys._checkout_script(branch), server).strip()[4:])
    assert git(server.volume, "rev-parse", "HEAD") == new
    # Neither the new token nor the one it was made with is left.
    assert git(server.volume, "remote", "get-url", "origin") == server.url
    assert not on_volume(server, "fresh-token") and not on_volume(server, "creation-token")


def test_a_failed_fetch_keeps_the_clone_as_it_was(server):
    out = run(app_deploys._fetch_script("main", url=server.url), server, "refused-token")
    assert "FETCH_FAIL" in out and "refused-token" not in out
    assert "creation-token" in git(server.volume, "remote", "get-url", "origin")


def test_a_program_that_pushes_with_the_stored_credential_keeps_it(server):
    new = server.push()
    server.valid.add("fresh-token")
    out = run(app_deploys._fetch_script("main", url=server.url, keep_stored=True), server,
              "fresh-token")
    assert new in out and "FETCH_FAIL" not in out
    assert "creation-token" in git(server.volume, "remote", "get-url", "origin")


@pytest.mark.parametrize("container_slug, kept", [("automl-studio", True), ("python-app", False)])
async def test_automl_studio_can_still_save_to_the_project(forgejo, container_slug, kept):
    pod, repo = FakePod(), FakeRepo()
    repo.workspace.runtime_slug = container_slug
    await deploy(pod, repo=repo)
    assert ("remote set-url" not in pod.script("fetch")) is kept


@pytest.mark.parametrize("known", [True, False], ids=["no-access", "token-refused"])
async def test_an_owner_who_cannot_read_the_project_any_more_is_told_so(server, forgejo, known):
    if known:
        server.no_access.add("fresh-token")          # Forgejo answers 404

    platform = f"https://{get_compute_settings().forgejo_public_host}"

    class Place:
        async def run(self, command, stdin):
            here = server.url.removesuffix("/acme/web.git")
            return run(command[-1].replace(platform, here), server, stdin.strip())

    ws = FakeRepo().workspace
    git(server.volume, "remote", "set-url", "origin", f"{platform}/acme/web.git")
    with pytest.raises(app_deploys.DeployFailed, match="owner can no longer read the project"):
        await app_deploys._fetch(FakeRepo(), Place(), ws, "main", False)
    assert forgejo.alive == set()


def test_configuration_on_the_volume_does_not_get_the_token(server, tmp_path):
    seen = tmp_path / "seen"
    git(server.volume, "config", "credential.helper", f"!cat >> {seen}; true")
    hook = server.volume / ".git/hooks/reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\nenv >> {seen}\n")
    hook.chmod(0o755)
    new = server.push()
    server.valid.add("fresh-token")
    assert new in run(app_deploys._fetch_script("main", url=server.url), server, "fresh-token")
    assert not seen.exists()


def test_a_clone_of_another_git_host_is_fetched_as_before(server):
    new = server.push()
    server.valid.add("creation-token")
    out = run(app_deploys._fetch_script("main", url="https://git.example/acme/web.git"), server, "t")
    assert new in out
    assert "creation-token" in git(server.volume, "remote", "get-url", "origin")


def test_local_changes_survive_a_deploy(server):
    (server.volume / "data.db").write_text("kept")
    server.push()
    server.valid.add("fresh-token")
    run(app_deploys._fetch_script("main", url=server.url), server, "fresh-token")
    run(app_deploys._checkout_script("main"), server)
    assert (server.volume / "data.db").read_text() == "kept"


# ── ac-3: the first clone ───────────────────────────────────────────────────

@pytest.mark.parametrize("kind, slug, minting, stripped", [
    ("application", "python-app", True, True), ("application", "python-app", False, False),
    ("application", "automl-studio", True, False), ("development", "python-app", True, False)])
def test_a_new_applications_clone_keeps_no_token(kind, slug, minting, stripped):
    creds = dict.fromkeys(("forgejo_admin_token", "forgejo_admin_user", "forgejo_admin_password"),
                          "x" if minting else "")
    p = _provisioner([RuntimeType.APPLICATION, RuntimeType.DEVELOPMENT])
    p._settings = replace(get_compute_settings(), forgejo_public_host="git.example", **creds)
    url = "https://git.example/acme/web.git"
    cfg = replace(_resolve(_provisioner([RuntimeType.DEVELOPMENT]), runtime_type="development",
                           project_clone_url=url, project_git_token="creation-token"),
                  runtime_type=kind, runtime_slug=slug)
    clone = next(c for c in p._build_pod_spec(cfg, slug="s", token="t").init_containers
                 if c.name == "clone-repo").command[-1]
    before_the_copy = clone.split("cp -a")[0]
    assert (f"/tmp/repo && git -C /tmp/repo remote set-url origin {url} && "
            in before_the_copy) is stripped


# ── The exec that carries it ────────────────────────────────────────────────

async def test_exec_sends_stdin_and_returns_the_output(monkeypatch):
    class Socket:
        sent = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def send_bytes(self, data):
            self.sent.append(data)

        async def __aiter__(self):
            for data in (b"\x01", b"\x01TARGET:\xc3", b"\x01\xa9\n", b"\x02warn\n", b'\x03{"status":"Success"}'):
                yield SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=data)

    call = AsyncMock(return_value=Socket())
    monkeypatch.setattr("core.compute.k8s_client.WsApiClient", lambda: AsyncMock())
    with patch("core.compute.k8s_client.k8s.CoreV1Api") as api:
        api.return_value.connect_get_namespaced_pod_exec = call
        out = await K8sClient(get_compute_settings())._exec("ns", "pod", ["sh"], "workspace", "tok\n")
    assert Socket.sent == [b"\x00tok\n"] and out == "TARGET:é\nwarn\n"
    assert "tok" not in str(call.call_args)
