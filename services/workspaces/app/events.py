import asyncio
import json
from typing import Any, AsyncIterator


class ForgeEventBus:
    """Publishes Forgejo webhook events to a Valkey stream and reads them
    back for SSE delivery. The stream client only needs xadd/xread."""

    def __init__(self, stream_client: Any, stream_name: str, maxlen: int = 10_000):
        self._client = stream_client
        self._stream = stream_name
        self._maxlen = maxlen

    async def publish(self, event: str, delivery: str, payload: dict) -> str:
        return await self._client.xadd(
            self._stream,
            {"event": event, "delivery": delivery, "payload": json.dumps(payload)},
            maxlen=self._maxlen,
            approximate=True,
        )

    async def sse_frames(self, from_start: bool = False,
                         once: bool = False) -> AsyncIterator[str]:
        """Yield SSE frames for stream entries as they arrive.

        With once=True the stream ends after the first data frame — a
        single-shot fetch (also lets tests consume the response to natural
        completion, since ASGI test transports cannot early-close streams).
        """
        last_id = "0-0" if from_start else "$"
        while True:
            batches = await self._client.xread({self._stream: last_id}, count=64, block=15_000)
            if not batches:
                # Real Valkey blocks in xread; a non-blocking client (tests)
                # would otherwise spin without ever hitting a suspension
                # point, which also blocks task cancellation on disconnect.
                await asyncio.sleep(0.05)
                yield ": keepalive\n\n"
                continue
            for _, entries in batches:
                for entry_id, fields in entries:
                    last_id = entry_id if isinstance(entry_id, str) else entry_id.decode()
                    data = {
                        "id": last_id,
                        "event": _text(fields.get("event") or fields.get(b"event")),
                        "delivery": _text(fields.get("delivery") or fields.get(b"delivery")),
                        "payload": json.loads(_text(fields.get("payload") or fields.get(b"payload")) or "{}"),
                    }
                    yield f"id: {last_id}\ndata: {json.dumps(data)}\n\n"
                    if once:
                        return


def _text(value: Any) -> str:
    if value is None:
        return ""
    return value.decode() if isinstance(value, bytes) else str(value)
