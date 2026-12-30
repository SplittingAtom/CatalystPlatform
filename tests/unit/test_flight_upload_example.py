"""examples/flight_upload.py: one commit per upload, and none when the source fails (CAT-166)."""
import importlib.util
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.flight as flight
import pytest

SPEC = importlib.util.spec_from_file_location(
    "flight_upload", Path(__file__).resolve().parents[2] / "examples" / "flight_upload.py")
example = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(example)

SCHEMA = pa.schema([("id", pa.int64()), ("name", pa.string())])


class Server(flight.FlightServerBase):
    """Commits when the stream ends; refuses a message without data, as flight-rust does."""

    def __init__(self):
        super().__init__("grpc://127.0.0.1:0")
        self.commits, self.messages, self.refused = [], 0, 0

    def do_put(self, context, descriptor, reader, writer):
        rows = 0
        while True:
            try:
                chunk = reader.read_chunk()
            except StopIteration:
                break
            if chunk.data is None:
                self.refused += 1
                raise pa.ArrowInvalid("message without data")
            self.messages += 1
            rows += chunk.data.num_rows
        self.commits.append((json.loads(descriptor.command), rows))
        writer.write(json.dumps({"rows": rows}).encode())


@pytest.fixture
def server():
    with Server() as s:
        yield s


def batch(n):
    return pa.record_batch([list(range(n)), ["x" * 100] * n], schema=SCHEMA)


def send(server, batches):
    with flight.connect(f"grpc://127.0.0.1:{server.port}") as client:
        reader = pa.RecordBatchReader.from_batches(SCHEMA, batches)
        return example.upload(client, "key", "sales.raw.orders", reader, timeout=20)


def test_uploads_in_one_commit(server):
    assert send(server, [batch(10), batch(5)]) == {"rows": 15}
    assert server.commits == [
        ({"namespace": "sales.raw", "table": "orders", "mode": "append"}, 15)]


def test_large_batches_are_split(server, monkeypatch):
    monkeypatch.setattr(example, "MAX_BATCH_BYTES", 10_000)
    assert send(server, [batch(1000)]) == {"rows": 1000}
    assert server.messages > 5


def test_a_failing_source_commits_nothing(server):
    def source():
        yield batch(10)
        raise RuntimeError("the source went away")

    with pytest.raises(RuntimeError, match="went away"):
        send(server, source())
    server.shutdown()
    server.wait()
    assert server.commits == [] and server.refused == 1
