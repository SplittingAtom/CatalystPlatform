"""Deploy history must include the commit that was running before the first
explicit deploy, or `rollback_runtime` has nothing to roll back to (WS abde2124).

The deploy reads the working copy's HEAD before anything moves; when the
history is empty, or its newest entry is not that commit, the captured commit is
recorded first (as the baseline) so the new deploy lands on top of it.

These call the routes with ``wait`` (the response the `deploy_runtime` and
`rollback_runtime` MCP tools read), which carries the history.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from services.compute.runtimes import _do_deploy as _start_deploy
from services.compute.runtimes import rollback_runtime
from tests.unit.app_deploy_fakes import (RUNTIME_ID, Ctx, FakePod, FakeRepo, TARGET, body, settle,
                                         user as _user)


def _Ctx(repo, fetch: str | None = None, checkout: str = "SHA:def5678"):
    pod = FakePod(checkout=checkout) if fetch is None else FakePod(fetch=fetch, checkout=checkout)
    return Ctx(repo, pod)


async def _do_deploy(runtime_id, ref, user) -> dict:
    result = body(await _start_deploy(runtime_id, ref, user, wait=True))
    await settle()
    return result


def _shas(history: list[dict]) -> list[str]:
    return [h["sha"] for h in history]


@pytest.mark.asyncio
async def test_first_deploy_records_the_provisioned_commit_as_baseline():
    repo = FakeRepo()
    with _Ctx(repo):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert result["commit_sha"] == "def5678"
    assert _shas(result["history"]) == ["def5678", "abc1234"]
    baseline = result["history"][1]
    assert baseline["ref"] == "main" and baseline["note"] == "provision"


@pytest.mark.asyncio
async def test_script_reads_head_before_it_fetches_or_checks_out():
    with _Ctx(FakeRepo()) as ctx:
        await _do_deploy(RUNTIME_ID, "main", _user())
    script = ctx.pod.script("fetch")
    assert script.index("PREV:") < script.index("git fetch")
    assert ctx.pod.steps().index("fetch") < ctx.pod.steps().index("checkout")


@pytest.mark.asyncio
async def test_no_duplicate_baseline_when_history_already_heads_at_the_running_commit():
    repo = FakeRepo([{"sha": "abc1234", "ref": "main", "at": "t0", "note": ""}])
    with _Ctx(repo):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678", "abc1234"]


@pytest.mark.asyncio
async def test_running_commit_unknown_to_history_is_recorded_before_the_new_deploy():
    repo = FakeRepo([{"sha": "0ld0000", "ref": "main", "at": "t0", "note": ""}])
    with _Ctx(repo):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678", "abc1234", "0ld0000"]
    assert result["history"][1]["note"] == "baseline"


@pytest.mark.asyncio
async def test_missing_prev_marker_still_deploys_without_a_baseline():
    repo = FakeRepo()
    with _Ctx(repo, fetch=f"TARGET:{TARGET}\nREQS:no"):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678"]


@pytest.mark.asyncio
async def test_redeploying_the_running_commit_adds_no_baseline():
    repo = FakeRepo()
    with _Ctx(repo, fetch=f"PREV:def5678\nPREVREF:main\nTARGET:{TARGET}\nREQS:no"):
        result = await _do_deploy(RUNTIME_ID, "main", _user())
    assert _shas(result["history"]) == ["def5678"]


@pytest.mark.asyncio
async def test_rollback_works_right_after_the_first_deploy():
    repo = FakeRepo()
    with _Ctx(repo) as ctx:
        await _do_deploy(RUNTIME_ID, "main", _user())
        ctx.pod.scripts.clear()
        ctx.pod.outputs["fetch"] = f"PREV:def5678\nPREVREF:HEAD\nTARGET:{TARGET}\nREQS:no"
        ctx.pod.outputs["checkout"] = "SHA:abc1234"
        result = body(await rollback_runtime(RUNTIME_ID, {"wait": True}, _user()))
        await settle()
    assert result["commit_sha"] == "abc1234"
    assert "--disambiguate=abc1234" in ctx.pod.script("fetch")
    assert TARGET in ctx.pod.script("checkout")
    assert result["history"][0]["note"] == "rollback"


@pytest.mark.asyncio
async def test_rollback_with_a_single_entry_and_no_baseline_still_refuses():
    repo = FakeRepo([{"sha": "def5678", "ref": "main", "at": "t0", "note": ""}])
    with _Ctx(repo):
        with pytest.raises(HTTPException) as exc:
            await rollback_runtime(RUNTIME_ID, {}, _user())
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_failed_checkout_message_hides_the_bookkeeping_markers():
    out = "fatal: invalid reference: nope\nCHECKOUT_FAIL"
    with _Ctx(FakeRepo(), fetch=f"PREV:abc1234\nPREVREF:main\nTARGET:{TARGET}\nREQS:no", checkout=out):
        with pytest.raises(HTTPException) as exc:
            await _do_deploy(RUNTIME_ID, "nope", _user())
    assert exc.value.status_code == 400
    assert "PREV" not in exc.value.detail
    assert "invalid reference: nope" in exc.value.detail
