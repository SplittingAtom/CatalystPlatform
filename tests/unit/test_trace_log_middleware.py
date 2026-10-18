"""CAT-226: the API logs the W3C trace id of requests that carry one, so an
MCP (and so a Kobe run's) trace id can be found in the API logs."""

from __future__ import annotations

import logging

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from api.middleware.trace_log import TraceLogMiddleware

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACEPARENT = f"00-{TRACE_ID}-00f067aa0ba902b7-01"


async def ok(request):
    return JSONResponse({"ok": True}, status_code=201)


async def stream(request):
    async def body():
        yield b"a"
        yield b"b"
    return StreamingResponse(body(), media_type="text/event-stream")


@pytest.fixture
def client():
    app = Starlette(routes=[Route("/tables/{x}", ok, methods=["GET", "POST"]), Route("/stream", stream)])
    app.add_middleware(TraceLogMiddleware)
    return TestClient(app)


def _trace_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "catalyst.trace"]


def test_traced_request_logs_trace_id_method_path_status(client, caplog):
    caplog.set_level(logging.INFO, logger="catalyst.trace")
    resp = client.post(
        "/tables/0f8e2c1a-5b3d-4e6f-9a7b-1c2d3e4f5a6b",
        headers={"traceparent": TRACEPARENT, "X-API-Key": "pk_live_never_logged"},
        json={"sql": "SENTINEL_BODY"},
    )
    assert resp.status_code == 201
    lines = _trace_lines(caplog)
    assert lines == [f"trace_id={TRACE_ID} method=POST path=/tables/{{id}} status=201"]
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "pk_live_never_logged" not in joined and "SENTINEL_BODY" not in joined


def test_untraced_request_logs_nothing(client, caplog):
    caplog.set_level(logging.INFO, logger="catalyst.trace")
    client.get("/tables/x")
    assert _trace_lines(caplog) == []


@pytest.mark.parametrize("bad", [
    "garbage",
    f"00-{'0' * 32}-00f067aa0ba902b7-01",  # all-zero trace id is invalid
    f"00-{TRACE_ID}-{'0' * 16}-01",         # all-zero span id is invalid
    f"00-{TRACE_ID.upper()}-00f067aa0ba902b7-01",
    f"00-{TRACE_ID}-00f067aa0ba902b7-01\nINJECTED",
])
def test_malformed_traceparent_is_ignored(client, caplog, bad):
    caplog.set_level(logging.INFO, logger="catalyst.trace")
    try:
        client.get("/tables/x", headers={"traceparent": bad})
    except Exception:  # an invalid header value may be refused by the client itself
        return
    assert _trace_lines(caplog) == []


def test_streaming_responses_still_stream_and_log(client, caplog):
    caplog.set_level(logging.INFO, logger="catalyst.trace")
    resp = client.get("/stream", headers={"traceparent": TRACEPARENT})
    assert resp.content == b"ab"
    assert _trace_lines(caplog) == [f"trace_id={TRACE_ID} method=GET path=/stream status=200"]
