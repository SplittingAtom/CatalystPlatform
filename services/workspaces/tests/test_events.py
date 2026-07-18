import json

import pytest
from httpx import ASGITransport, AsyncClient

from .conftest import sign_webhook, webhook_body

pytestmark = pytest.mark.asyncio


async def client_for(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://bff.test")


async def test_webhook_publishes_to_stream(app, fake_stream):
    body = webhook_body(action="push")
    async with await client_for(app) as client:
        resp = await client.post(
            "/webhooks/forgejo", content=body,
            headers={
                "X-Forgejo-Event": "push",
                "X-Forgejo-Delivery": "d-1",
                "X-Forgejo-Signature": sign_webhook(body),
                "Content-Type": "application/json",
            },
        )
    assert resp.status_code == 202
    assert len(fake_stream.entries) == 1
    _, fields = fake_stream.entries[0]
    assert fields["event"] == "push"
    payload = json.loads(fields["payload"])
    assert payload["repository"]["full_name"] == "alice/proj1"


async def test_webhook_bad_signature_rejected(app, fake_stream):
    body = webhook_body()
    async with await client_for(app) as client:
        resp = await client.post(
            "/webhooks/forgejo", content=body,
            headers={"X-Forgejo-Event": "push", "X-Forgejo-Signature": "bad"},
        )
    assert resp.status_code == 401
    assert fake_stream.entries == []


async def test_sse_stream_delivers_webhook_event(app, fake_stream, auth_headers):
    body = webhook_body(action="push")
    async with await client_for(app) as client:
        await client.post(
            "/webhooks/forgejo", content=body,
            headers={"X-Forgejo-Event": "push", "X-Forgejo-Signature": sign_webhook(body)},
        )
        # once=1: server ends the stream after the first data frame, so the
        # response can be consumed to completion (ASGI transport can't
        # early-close a streaming response)
        async with client.stream("GET", "/events/stream?from_start=1&once=1",
                                 headers=auth_headers) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            event = None
            async for line in resp.aiter_lines():
                if line.startswith("data:"):
                    event = json.loads(line[5:].strip())
    assert event["event"] == "push"
    assert event["payload"]["repository"]["full_name"] == "alice/proj1"


async def test_sse_requires_jwt(app):
    async with await client_for(app) as client:
        resp = await client.get("/events/stream")
    assert resp.status_code == 401
