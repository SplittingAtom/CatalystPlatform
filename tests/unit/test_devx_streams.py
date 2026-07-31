"""Live telemetry + log streaming backend (spec 18a40ef3, WS cedfc56e/5518e19a).

Two contracts worth pinning:

* the per-Runtime metrics stream must keep the LEGACY single-query frame shape
  byte-compatible (the metrics modal parses it), while the new comma-separated
  form emits one keyed frame carrying the Runtime's limits — the top bar
  normalizes to percent from that frame alone;
* the log SSE generator must always terminate with an ``event: end`` carrying
  a reason — the client's reconnect/restart-divider logic keys off it — and
  must batch, not drop, lines that arrive while a batch is being drained.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import HTTPException

from models.auth import CurrentUser, PermissionMatrix
from services.compute.metrics_proxy import runtime_metric_stream
from services.compute.runtimes import runtime_logs_stream

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
RUNTIME = UUID("22222222-2222-2222-2222-222222222222")


def _user() -> CurrentUser:
    return CurrentUser(
        id=USER_ID, supabase_id=None, email="dev@example.com", display_name="Dev",
        role=None, groups=[], is_super_admin=False,
        effective_permissions=PermissionMatrix(), is_service_account=False,
    )


# ── metrics stream: single vs multi query ───────────────────────────────────

WS = SimpleNamespace(namespace="ns-dev", cpus=2.0, memory_mb=4096)

INSTANTS = {"runtime_cpu": 0.25, "runtime_memory": 1_073_741_824.0}


def _metrics_ctx():
    async def fake_instant(_ns, query):
        return INSTANTS[query]

    return (
        patch("services.compute.metrics_proxy._runtime_or_403", return_value=WS),
        patch("services.compute.metrics_proxy.runtime_instant",
              side_effect=fake_instant),
    )


async def _one_tick(query: str) -> dict:
    captured = {}

    async def fake_sse(_request, tick):
        captured["payload"] = await tick()
        return "streaming-response"

    a, b = _metrics_ctx()
    with a, b, patch("services.compute.metrics_proxy._sse", side_effect=fake_sse):
        await runtime_metric_stream(RUNTIME, None, query, "1h", _user())
    return captured["payload"]


class TestMultiQueryMetricsStream:
    async def test_single_query_keeps_the_legacy_frame_shape(self):
        # The metrics modal parses {query, unit, t, value} — regressing this
        # breaks a shipped consumer without a client change.
        payload = await _one_tick("runtime_cpu")
        assert payload["query"] == "runtime_cpu"
        assert payload["unit"] == "cores"
        assert payload["value"] == 0.25
        assert "series" not in payload

    async def test_multi_query_emits_keyed_frame_with_limits(self):
        payload = await _one_tick("runtime_cpu,runtime_memory")
        assert payload["series"]["runtime_cpu"] == {"value": 0.25, "unit": "cores"}
        assert payload["series"]["runtime_memory"] == {
            "value": 1_073_741_824.0, "unit": "bytes"}
        # Limits travel with the frame so the top bar computes percentages
        # without a second request.
        assert payload["limits"] == {"cpus": 2.0, "memory_mb": 4096}

    async def test_whitespace_and_empty_parts_are_tolerated(self):
        payload = await _one_tick(" runtime_cpu , runtime_memory ,")
        assert set(payload["series"]) == {"runtime_cpu", "runtime_memory"}

    async def test_unknown_query_in_the_list_is_a_400(self):
        a, b = _metrics_ctx()
        with a, b, pytest.raises(HTTPException) as e:
            await runtime_metric_stream(
                RUNTIME, None, "runtime_cpu,nope", "1h", _user())
        assert e.value.status_code == 400

    async def test_blank_query_is_a_400(self):
        a, b = _metrics_ctx()
        with a, b, pytest.raises(HTTPException) as e:
            await runtime_metric_stream(RUNTIME, None, " , ", "1h", _user())
        assert e.value.status_code == 400


# ── log stream: SSE framing ─────────────────────────────────────────────────

LOG_WS = SimpleNamespace(namespace="ns-dev", slug="dev-1", owner_id=USER_ID)


class _FakeRequest:
    async def is_disconnected(self) -> bool:
        return False


def _logs_ctx(fake_stream):
    k8s = SimpleNamespace(stream_workspace_logs=fake_stream)
    repo = SimpleNamespace(get_workspace=lambda _rid: LOG_WS)
    return (
        patch("api.routes.workspaces._require_module_read"),
        patch("api.routes.workspaces._require_workspace_access"),
        patch("services.compute.runtimes.get_repository", return_value=repo),
        patch("core.compute.k8s_client.get_k8s_client", return_value=k8s),
    )


async def _collect_frames(fake_stream) -> list[str]:
    a, b, c, d = _logs_ctx(fake_stream)
    with a, b, c, d:
        resp = await runtime_logs_stream(
            RUNTIME, _FakeRequest(), 200, False, _user())
        return [chunk async for chunk in resp.body_iterator]


def _events(frames):
    """(kind, payload) tuples: ('lines', [...]) or ('end', reason)."""
    out = []
    for frame in frames:
        if frame.startswith("event: end"):
            out.append(("end", json.loads(frame.split("data: ")[1])["reason"]))
        elif frame.startswith("data: "):
            out.append(("lines", json.loads(frame[len("data: "):])["lines"]))
    return out


class TestLogStreamFraming:
    async def test_lines_batch_then_end_on_stream_close(self):
        async def fake(_ns, _slug, tail_lines=200, timestamps=False):
            for i in range(3):
                yield f"line-{i}"

        events = _events(await _collect_frames(fake))
        lines = [ln for kind, batch in events if kind == "lines" for ln in batch]
        assert lines == ["line-0", "line-1", "line-2"]
        # The terminal event is the reconnect/restart-divider signal.
        assert events[-1] == ("end", "stream_closed")

    async def test_no_pod_maps_to_its_own_end_reason(self):
        async def fake(_ns, _slug, tail_lines=200, timestamps=False):
            raise LookupError("No pod running.")
            yield  # pragma: no cover — makes this an async generator

        assert _events(await _collect_frames(fake)) == [("end", "no_pod")]

    async def test_k8s_failure_ends_the_stream_instead_of_hanging(self):
        async def fake(_ns, _slug, tail_lines=200, timestamps=False):
            yield "one"
            raise RuntimeError("kubelet went away")

        events = _events(await _collect_frames(fake))
        assert ("lines", ["one"]) in events
        assert events[-1] == ("end", "error")

    async def test_slow_trickle_yields_separate_batches(self):
        async def fake(_ns, _slug, tail_lines=200, timestamps=False):
            yield "first"
            await asyncio.sleep(0.05)
            yield "second"

        events = _events(await _collect_frames(fake))
        batches = [batch for kind, batch in events if kind == "lines"]
        assert batches == [["first"], ["second"]]

    async def test_unknown_runtime_is_a_404(self):
        repo = SimpleNamespace(get_workspace=lambda _rid: None)
        with patch("api.routes.workspaces._require_module_read"), \
             patch("services.compute.runtimes.get_repository", return_value=repo):
            with pytest.raises(HTTPException) as e:
                await runtime_logs_stream(
                    RUNTIME, _FakeRequest(), 200, False, _user())
        assert e.value.status_code == 404
