"""The New Workload preflight and the multiplexed project stream
(spec e9523fa8 D5 + D13, WS 1b700721 / 2889b4f4).

Two things worth pinning down:

* the quota response is the ONLY thing standing between a user and a 429 —
  a wrong shape turns a disabled button with a reason back into a failed POST;
* the project stream must drop ids the caller cannot see rather than failing
  the whole request, because a shared Project legitimately lists a teammate's
  Workloads — while a caller who can see none of them is a non-member and
  still gets the 403.
"""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from models.auth import CurrentUser, PermissionMatrix
from services.compute.metrics_proxy import MAX_STREAM_RUNTIMES, project_runtime_stream
from services.compute.runtimes import runtime_quota

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
MINE = UUID("22222222-2222-2222-2222-222222222222")
THEIRS = UUID("33333333-3333-3333-3333-333333333333")


def _user(is_super_admin: bool = False) -> CurrentUser:
    return CurrentUser(
        id=USER_ID, supabase_id=None, email="dev@example.com", display_name="Dev",
        role=None, groups=[], is_super_admin=is_super_admin,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


SETTINGS = SimpleNamespace(
    max_running_per_user=3, max_application_runtimes=5, max_agent_runtimes=5,
    max_model_runtimes=12, pause_max_minutes=60,
)


class TestQuotaPreflight:
    async def test_reports_limits_usage_and_pause_policy(self):
        repo = SimpleNamespace(
            count_running_workspaces_for_owner=lambda _uid, rtype: {"development": 2}.get(rtype, 0))
        with patch("core.compute.config.get_compute_settings", return_value=SETTINGS), \
             patch("services.compute.runtimes.get_repository", return_value=repo), \
             patch("config.settings.is_feature_enabled", return_value=False):
            result = await runtime_quota(_user())

        assert result["limits"] == {"development": 3, "application": 5,
                                    "agent": 5, "model": 12}
        assert result["running"]["development"] == 2
        # The dialog needs both halves: what may I do, and what does it cost.
        assert result["pause"] == {"enabled": False, "max_minutes": 60}

    async def test_super_admin_is_uncapped(self):
        repo = SimpleNamespace(count_running_workspaces_for_owner=lambda _uid, _rtype: 9)
        with patch("core.compute.config.get_compute_settings", return_value=SETTINGS), \
             patch("services.compute.runtimes.get_repository", return_value=repo), \
             patch("config.settings.is_feature_enabled", return_value=False):
            result = await runtime_quota(_user(is_super_admin=True))

        assert result["unlimited"] is True
        # 0 means unlimited — the client must not draw "9 of 3 slots used".
        assert set(result["limits"].values()) == {0}
        assert result["running"]["development"] == 9

    async def test_pause_flag_flows_through(self):
        repo = SimpleNamespace(count_running_workspaces_for_owner=lambda _uid, _rtype: 0)
        with patch("core.compute.config.get_compute_settings", return_value=SETTINGS), \
             patch("services.compute.runtimes.get_repository", return_value=repo), \
             patch("config.settings.is_feature_enabled", return_value=True):
            result = await runtime_quota(_user())
        assert result["pause"]["enabled"] is True


def _stream_ctx(visible_ids, *, cpu=None, memory=None):
    """Patch the stream's seams: authz, Prometheus, the DB and the SSE wrapper."""
    def fake_or_403(rid, _user):
        if rid not in visible_ids:
            raise HTTPException(status_code=403, detail="not a member")
        return SimpleNamespace(namespace=f"ns-{str(rid)[:8]}")

    repo = SimpleNamespace(get_workspace=lambda rid: SimpleNamespace(
        id=rid, status="ready", status_message=None, cpus=2.0, memory_mb=4096))

    async def fake_by_namespace(promql):
        return (cpu if "cpu" in promql else memory) or {}

    return (
        patch("services.compute.metrics_proxy._runtime_or_403", side_effect=fake_or_403),
        patch("services.compute.metrics_proxy._by_namespace", side_effect=fake_by_namespace),
        patch("services.compute.metrics_proxy.get_repository", return_value=repo),
    )


async def _run_stream(ids: str, visible, **kw):
    """Call the route with _sse stubbed out, and return one tick's payload."""
    captured = {}

    async def fake_sse(_request, tick):
        captured["payload"] = await tick()
        return "streaming-response"

    a, b, c = _stream_ctx(visible, **kw)
    with a, b, c, patch("services.compute.metrics_proxy._sse", side_effect=fake_sse):
        await project_runtime_stream(None, ids, _user())
    return captured["payload"]


class TestProjectStreamScoping:
    async def test_unauthorized_ids_are_dropped_not_fatal(self):
        # A shared Project lists a teammate's Workloads; failing the whole
        # stream on the first one would kill metrics for the entire page.
        payload = await _run_stream(f"{MINE},{THEIRS}", visible={MINE})
        assert set(payload["workloads"]) == {str(MINE)}

    async def test_no_visible_ids_is_a_403(self):
        a, b, c = _stream_ctx(set())
        with a, b, c:
            with pytest.raises(HTTPException) as e:
                await project_runtime_stream(None, f"{MINE},{THEIRS}", _user())
        assert e.value.status_code == 403

    async def test_empty_ids_is_rejected(self):
        with pytest.raises(HTTPException) as e:
            await project_runtime_stream(None, "", _user())
        assert e.value.status_code == 400

    async def test_non_uuid_ids_are_rejected(self):
        with pytest.raises(HTTPException) as e:
            await project_runtime_stream(None, "not-a-uuid", _user())
        assert e.value.status_code == 400

    async def test_too_many_ids_is_rejected_rather_than_truncated(self):
        # Silently dropping the tail would look like the stream was working.
        ids = ",".join(str(uuid4()) for _ in range(MAX_STREAM_RUNTIMES + 1))
        with pytest.raises(HTTPException) as e:
            await project_runtime_stream(None, ids, _user())
        assert e.value.status_code == 400
        assert str(MAX_STREAM_RUNTIMES) in e.value.detail


class TestProjectStreamPayload:
    async def test_tick_carries_status_usage_and_the_workloads_own_limits(self):
        ns = f"ns-{str(MINE)[:8]}"
        payload = await _run_stream(
            str(MINE), visible={MINE}, cpu={ns: 0.42}, memory={ns: 5_368_709_120})
        row = payload["workloads"][str(MINE)]
        assert row["status"] == "ready"
        assert row["cpu_cores"] == 0.42
        assert row["memory_bytes"] == 5_368_709_120
        # Limits travel with the sample so the client computes percentages
        # without a second source of truth.
        assert row["cpu_limit"] == 2.0
        assert row["memory_limit_bytes"] == 4096 * 2 ** 20

    async def test_missing_prometheus_data_reads_as_zero_not_absent(self):
        # A tile must render a number; a missing key would blank the band.
        payload = await _run_stream(str(MINE), visible={MINE}, cpu={}, memory={})
        row = payload["workloads"][str(MINE)]
        assert row["cpu_cores"] == 0.0
        assert row["memory_bytes"] == 0

    async def test_one_tick_covers_every_workload(self):
        second = uuid4()
        payload = await _run_stream(f"{MINE},{second}", visible={MINE, second})
        assert len(payload["workloads"]) == 2
        assert "t" in payload
