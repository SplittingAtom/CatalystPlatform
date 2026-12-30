"""Application deploys answer at once and report what happened (CAT-390).

ac-1  a deploy returns an id without waiting for git or pip
ac-2  status shows the current step and, on failure, the reason and log tail
ac-3  a failed install fails the deploy: no checkout, no restart
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException

from core.compute.repository import BEING_TRANSFERRED
from services.compute import app_deploys
from services.compute.runtimes import (_do_deploy, deploy_runtime, rollback_runtime,
                                       runtime_deploy_status, runtime_deploys)
from tests.unit.app_deploy_fakes import (OTHER_ID, RUNTIME_ID, TARGET, Ctx, FakePod, FakeRepo,
                                         body, settle, user)

PIP_ERROR = ("ERROR: Could not find a version that satisfies the requirement nopekg==9.9\n"
             "ERROR: No matching distribution found for nopekg==9.9")


# ── ac-1: the call answers before the work is done ──────────────────────────

async def test_deploy_answers_202_with_an_id_while_the_work_is_still_running():
    pod = FakePod()
    pod.gate = asyncio.Event()                       # the fetch never returns by itself
    with Ctx(FakeRepo(), pod) as ctx:
        response = await asyncio.wait_for(
            deploy_runtime(RUNTIME_ID, {"ref": "main"}, user()), timeout=2)
        started = body(response)
        assert response.status_code == 202
        assert started["deploy_id"] and started["done"] is False
        assert started["status"] in ("queued", "running")
        assert started["status_url"] == f"/runtimes/{RUNTIME_ID}/deploys/{started['deploy_id']}"

        await asyncio.sleep(0)                       # let the task reach the fetch
        status = await runtime_deploy_status(RUNTIME_ID, started["deploy_id"], user())
        assert (status["status"], status["step"]) == ("running", "fetch")
        assert ctx.repo.history == [] and pod.restart_mock.await_count == 0

        pod.gate.set()
        await settle()
        status = await runtime_deploy_status(RUNTIME_ID, started["deploy_id"], user())
    assert (status["status"], status["step"], status["done"]) == ("succeeded", "done", True)
    assert status["commit_sha"] == "def5678" and status["previous_sha"] == "abc1234"
    assert status["finished_at"]


async def test_steps_run_in_order_and_the_install_comes_before_the_checkout():
    with Ctx(FakeRepo()) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    assert ctx.pod.steps() == ["fetch", "install", "checkout"]
    assert ctx.repo.steps == ["fetch", "install", "checkout", "restart", "start", "done"]
    assert ctx.pod.restart_mock.await_count == 1


async def test_install_reads_requirements_from_the_target_commit_not_the_working_copy():
    with Ctx(FakeRepo()) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    install = ctx.pod.script("install")
    assert f"git show {TARGET}:requirements.txt" in install
    assert "git checkout" not in install
    # foundry-app-run apps import from the venv on the volume, so install there.
    assert ".foundry-venv/bin/python -m pip install" in install


async def test_no_requirements_file_skips_the_install_step():
    pod = FakePod(fetch=f"PREV:abc1234\nPREVREF:main\nTARGET:{TARGET}\nREQS:no")
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    assert pod.steps() == ["fetch", "checkout"]
    assert ctx.repo.only_row()["status"] == "succeeded"


# ── ac-3 + ac-2: a failed install fails the deploy and changes nothing ──────

async def test_failed_install_fails_the_deploy_and_the_previous_version_keeps_serving():
    history = [{"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}]
    pod = FakePod(install=f"INSTALL_FAIL\n{PIP_ERROR}")
    with Ctx(FakeRepo(history), pod) as ctx:
        started = body(await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user()))
        await settle()
        status = await runtime_deploy_status(RUNTIME_ID, started["deploy_id"], user())
        listing = await runtime_deploys(RUNTIME_ID, user())
    assert (status["status"], status["step"], status["done"]) == ("failed", "install", True)
    assert "dependency install failed" in status["reason"]
    assert "previous version is still running" in status["reason"]
    assert "No matching distribution found for nopekg==9.9" in status["log_tail"]
    assert "INSTALL_FAIL" not in status["log_tail"]
    # Nothing moved: no checkout ran, the pod was not restarted, history is unchanged.
    assert pod.steps() == ["fetch", "install"]
    assert pod.restart_mock.await_count == 0
    assert ctx.repo.history == history
    assert status["commit_sha"] is None
    assert listing["deploys"] == history and listing["latest"]["status"] == "failed"


async def test_log_tail_is_the_last_lines_and_hides_url_credentials():
    noise = "\n".join(f"line {i}" for i in range(200))
    pod = FakePod(install=f"INSTALL_FAIL\n{noise}\nfatal: https://bot:s3cr3t@git.example/x.git\n")
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    tail = ctx.repo.only_row()["log_tail"]
    assert len(tail.splitlines()) == app_deploys.LOG_TAIL_LINES
    assert "s3cr3t" not in tail and "https://***@git.example/x.git" in tail


async def test_unknown_ref_fails_at_fetch_without_touching_the_app():
    pod = FakePod(fetch="PREV:abc1234\nPREVREF:main\nNOREF")
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "no-such-branch"}, user())
        await settle()
    row = ctx.repo.only_row()
    assert (row["status"], row["step"]) == ("failed", "fetch")
    assert "no-such-branch" in row["reason"]
    assert pod.steps() == ["fetch"] and pod.restart_mock.await_count == 0


async def test_stopped_application_fails_with_the_reason():
    with Ctx(FakeRepo(), FakePod(running=False)) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    row = ctx.repo.only_row()
    assert row["status"] == "failed" and "not running" in row["reason"]


async def test_new_version_that_crashes_on_start_is_reported_with_its_logs():
    pod = FakePod(health={"ready": False, "restart_count": 1,
                          "crash_reason": "the app process exited with an error (exit 1)"},
                  logs="Traceback (most recent call last):\nModuleNotFoundError: No module named 'flask'")
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    row = ctx.repo.only_row()
    assert (row["status"], row["step"]) == ("failed", "start")
    assert "did not start" in row["reason"] and "roll back" in row["reason"]
    assert "No module named 'flask'" in row["log_tail"]
    assert row["commit_sha"] == "def5678"          # it was deployed; the history says so
    assert ctx.repo.history[0]["sha"] == "def5678"


async def test_start_check_waits_for_the_pod_this_deploy_created():
    """The old pod is still ready while it terminates; it must not count."""
    pod = FakePod()
    seen = []

    up = await pod.read_workspace_pod("ns", "ws-abc")

    async def read_pod(namespace, slug):
        if pod.restart_stamp is None:
            return up                                # before the deploy's restart
        seen.append(1)
        stamp = pod.restart_stamp if len(seen) > 2 else "an-earlier-restart"
        from types import SimpleNamespace
        return SimpleNamespace(metadata=SimpleNamespace(
            annotations={app_deploys.RESTART_ANNOTATION: stamp}, deletion_timestamp=None))

    pod.read_workspace_pod = read_pod
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    assert len(seen) == 3 and ctx.repo.only_row()["status"] == "succeeded"


async def test_restart_that_cannot_be_requested_fails_the_deploy():
    pod = FakePod()
    pod.restart_mock.side_effect = ConnectionError("api server away")
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    row = ctx.repo.only_row()
    assert (row["status"], row["step"]) == ("failed", "restart")
    assert "previous version is still running" in row["reason"]


async def test_worker_stops_when_its_row_was_failed_as_stale():
    pod = FakePod()
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await asyncio.sleep(0)
        ctx.repo.only_row().update(status="failed", reason=app_deploys.STALE_REASON)
        pod.gate.set()
        await settle()
    assert pod.steps() == ["fetch"] and pod.restart_mock.await_count == 0
    assert ctx.repo.only_row()["status"] == "failed"


async def test_cancelled_worker_marks_its_deploy_failed():
    pod = FakePod()
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod) as ctx:
        await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await asyncio.sleep(0)
        for task in list(app_deploys._TASKS):
            task.cancel()
        await settle()
    row = ctx.repo.only_row()
    assert row["status"] == "failed" and "compute service restarted" in row["reason"]
    assert "fetch step" in row["reason"]


# ── One at a time; who may; what is refused before anything starts ──────────

async def test_second_deploy_while_one_runs_is_refused_and_names_the_running_one():
    pod = FakePod()
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod):
        first = body(await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user()))
        with pytest.raises(HTTPException) as exc:
            await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        pod.gate.set()
        await settle()
        again = await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        await settle()
    assert exc.value.status_code == 409 and first["deploy_id"] in exc.value.detail
    assert again.status_code == 202


@pytest.mark.parametrize("call", ["deploy", "rollback", "list", "status"])
async def test_a_private_applications_deploys_do_not_exist_for_a_stranger(call):
    history = [{"sha": "def5678", "ref": "main", "at": "t1", "note": ""},
               {"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}]
    calls = {
        "deploy": lambda u: deploy_runtime(RUNTIME_ID, {"ref": "main"}, u),
        "rollback": lambda u: rollback_runtime(RUNTIME_ID, {}, u),
        "list": lambda u: runtime_deploys(RUNTIME_ID, u),
        "status": lambda u: runtime_deploy_status(RUNTIME_ID, uuid4(), u),
    }
    with Ctx(FakeRepo(history)) as ctx:
        with pytest.raises(HTTPException) as exc:
            await calls[call](user(OTHER_ID))
        assert exc.value.status_code == 404
        assert ctx.repo.rows == {} and ctx.pod.scripts == []
        if call != "status":
            await calls[call](user(OTHER_ID, super_admin=True))
            await settle()


async def test_bad_ref_and_non_application_are_refused_before_a_deploy_is_opened():
    with Ctx(FakeRepo()) as ctx:
        for ref in ("-rf", "a..b", "x y", "main.lock", "feature/"):
            with pytest.raises(HTTPException) as exc:
                await deploy_runtime(RUNTIME_ID, {"ref": ref}, user())
            assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            await deploy_runtime(RUNTIME_ID, {}, user())
        assert exc.value.status_code == 400
        assert ctx.repo.rows == {}
    with Ctx(FakeRepo(type_="development")) as ctx:
        with pytest.raises(HTTPException) as exc:
            await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user())
        assert exc.value.status_code == 409 and ctx.repo.rows == {}


async def test_status_of_another_runtimes_deploy_is_not_found():
    with Ctx(FakeRepo()) as ctx:
        started = body(await deploy_runtime(RUNTIME_ID, {"ref": "main"}, user()))
        await settle()
        ctx.repo.rows[started["deploy_id"]]["workspace_id"] = uuid4()
        with pytest.raises(HTTPException) as exc:
            await runtime_deploy_status(RUNTIME_ID, started["deploy_id"], user())
        with pytest.raises(HTTPException) as missing:
            await runtime_deploy_status(RUNTIME_ID, uuid4(), user())
    assert exc.value.status_code == 404 and missing.value.status_code == 404


async def test_rollback_is_a_deploy_of_the_previous_sha():
    history = [{"sha": "def5678", "ref": "main", "at": "t1", "note": ""},
               {"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}]
    pod = FakePod(fetch=f"PREV:def5678\nPREVREF:main\nTARGET:{TARGET}\nREQS:yes",
                  checkout="SHA:abc1234")
    with Ctx(FakeRepo(history), pod) as ctx:
        response = await rollback_runtime(RUNTIME_ID, {}, user())
        await settle()
    row = ctx.repo.only_row()
    assert response.status_code == 202 and body(response)["kind"] == "rollback"
    assert (row["status"], row["ref"], row["commit_sha"]) == ("succeeded", "abc1234", "abc1234")
    assert pod.steps() == ["fetch", "install", "checkout"]
    assert ctx.repo.history[0]["note"] == "rollback"


def _attempt(repo, sha, status):
    row = repo.create_app_deploy(RUNTIME_ID, "deploy", "main", None)
    repo.update_app_deploy(row["id"], status=status, commit_sha=sha)


@pytest.mark.parametrize("wait", [False, True])  # True: as the MCP tool rollback_runtime asks
async def test_rollback_without_a_sha_skips_commits_that_never_started(wait):
    repo = FakeRepo([{"sha": s, "ref": "main", "at": "t", "note": ""}
                     for s in ("ccc3333", "ccc3333", "bbb2222", "aaa1111", "9990000")])
    for sha, status in (("aaa1111", "failed"), ("aaa1111", "succeeded"),  # started on a retry
                        ("bbb2222", "failed"), ("ccc3333", "failed")):
        _attempt(repo, sha, status)
    with Ctx(repo, FakePod(checkout="SHA:aaa1111")):
        await rollback_runtime(RUNTIME_ID, {"wait": wait}, user())
        await settle()
    assert repo.latest_app_deploy(RUNTIME_ID)["ref"] == "aaa1111"


async def test_rollback_without_a_sha_refuses_when_nothing_earlier_started():
    repo = FakeRepo([{"sha": s, "ref": "main", "at": "t", "note": ""} for s in ("bbb2222", "aaa1111")])
    _attempt(repo, "aaa1111", "failed")
    with Ctx(repo) as ctx:
        with pytest.raises(HTTPException) as exc:
            await rollback_runtime(RUNTIME_ID, {}, user())
        assert exc.value.status_code == 409 and len(repo.rows) == 1 and ctx.pod.calls == []
        # Naming it is still allowed.
        assert (await rollback_runtime(RUNTIME_ID, {"sha": "aaa1111"}, user())).status_code == 202
        await settle()


@pytest.mark.parametrize("call", [
    lambda: deploy_runtime(RUNTIME_ID, {"ref": "main"}, user()),
    lambda: rollback_runtime(RUNTIME_ID, {}, user())], ids=["deploy", "rollback"])
async def test_no_deploy_while_the_owner_changes(call, monkeypatch):
    published = []
    monkeypatch.setattr("core.event_publishers.publish_application_event",
                        lambda *a, **k: published.append(a))
    repo = FakeRepo([{"sha": s, "ref": "main", "at": "t", "note": ""} for s in ("bbb2222", "aaa1111")])
    repo.transferring = True
    with Ctx(repo) as ctx:
        with pytest.raises(HTTPException) as exc:
            await call()
        await settle()
    assert (exc.value.status_code, exc.value.detail) == (409, BEING_TRANSFERRED)
    assert published == [] and repo.rows == {} and ctx.pod.calls == []


# ── wait: the response the present MCP tools read ───────────────────────────

async def test_wait_answers_200_with_the_commit_once_the_restart_is_requested():
    with Ctx(FakeRepo()) as ctx:
        response = await deploy_runtime(RUNTIME_ID, {"ref": "main", "wait": True}, user())
        await settle()
    done = body(response)
    assert response.status_code == 200
    assert done["deployed"] is True and done["commit_sha"] == "def5678" and done["ref"] == "main"
    assert done["history"][0]["sha"] == "def5678" and done["deploy_id"]
    assert ctx.pod.restart_mock.await_count == 1


async def test_wait_reports_a_failed_install_as_an_error_with_the_log_tail():
    with Ctx(FakeRepo(), FakePod(install=f"INSTALL_FAIL\n{PIP_ERROR}")):
        with pytest.raises(HTTPException) as exc:
            await deploy_runtime(RUNTIME_ID, {"ref": "main", "wait": True}, user())
        await settle()
    assert exc.value.status_code == 400
    assert exc.value.detail.startswith("deploy failed: the dependency install failed")
    assert "nopekg==9.9" in exc.value.detail


async def test_wait_keeps_the_409s_callers_already_handle():
    with Ctx(FakeRepo(), FakePod(fetch="NOGIT")):
        with pytest.raises(HTTPException) as nogit:
            await _do_deploy(RUNTIME_ID, "main", user(), wait=True)
        await settle()
    with Ctx(FakeRepo(), FakePod(running=False)):
        with pytest.raises(HTTPException) as stopped:
            await _do_deploy(RUNTIME_ID, "main", user(), wait=True)
        await settle()
    assert (nogit.value.status_code, nogit.value.detail) == (409, "no git repo in this app")
    assert (stopped.value.status_code, stopped.value.detail) == (409, app_deploys.NOT_RUNNING)


async def test_wait_that_runs_out_answers_202_with_the_id():
    pod = FakePod()
    pod.gate = asyncio.Event()
    with Ctx(FakeRepo(), pod):
        from unittest.mock import patch
        with patch("services.compute.runtimes._DEPLOY_WAIT_SECONDS", 0.05):
            response = await deploy_runtime(RUNTIME_ID, {"ref": "main", "wait": True}, user())
        pod.gate.set()
        await settle()
    assert response.status_code == 202 and body(response)["deploy_id"]


# ── The scripts ──────────────────────────────────────────────────────────────

def test_fetch_script_changes_nothing_in_the_working_copy():
    script = app_deploys._fetch_script("main")
    assert "git checkout" not in script and "git pull" not in script and "pip" not in script
    assert "refs/remotes/origin/main^{commit}" in script


def test_install_script_without_a_venv_keeps_the_packages_dir_install():
    script = app_deploys._install_script(TARGET, "d-1")
    assert "--target /home/workspace/.packages" in script
    assert script.index("INSTALL_FAIL") < script.index("INSTALL_OK")


def test_deploy_view_marks_only_terminal_states_done():
    base = {"id": uuid4(), "workspace_id": RUNTIME_ID}
    assert [app_deploys.deploy_view({**base, "status": s})["done"]
            for s in ("queued", "running", "succeeded", "failed")] == [False, False, True, True]
