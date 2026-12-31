"""PyIceberg's deletes work on an S3 store that asks for Content-MD5 (CAT-295)."""

from __future__ import annotations

import base64
import hashlib
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("s3fs")

from core import s3_compat
from core.iceberg_read_cache import CachingFsspecFileIO  # noqa: F401  importing it installs the handler


class Store(BaseHTTPRequestHandler):
    """What our MinIO does with DeleteObjects: no valid Content-MD5, no delete."""

    protocol_version = "HTTP/1.1"
    deleted: list[str] = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        want = base64.b64encode(hashlib.md5(body).digest()).decode()
        ok = self.headers.get("Content-MD5") == want and "content-md5" in self.headers["Authorization"].lower()
        if ok:
            keys = re.findall(rb"<Key>(.*?)</Key>", body)
            self.deleted.extend(k.decode() for k in keys)
            answer = b"<DeleteResult></DeleteResult>"
        else:
            answer = b"<Error><Code>MissingContentMD5</Code><Message>Missing required header</Message></Error>"
        self._answer(200 if ok else 400, answer)

    def do_HEAD(self):  # noqa: N802
        self._answer(200, b"")

    def do_GET(self):  # noqa: N802
        self._answer(200, b"<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>")

    def _answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


@pytest.fixture
def file_io():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Store.deleted = []
    yield CachingFsspecFileIO({
        "s3.endpoint": f"http://127.0.0.1:{server.server_port}", "s3.region": "us-east-1",
        "s3.access-key-id": "test", "s3.secret-access-key": "test"})
    server.shutdown()


def test_a_file_io_delete_reaches_the_store(file_io):
    file_io.delete("s3://bucket/warehouse/t/metadata/uncommitted.avro")
    assert Store.deleted == ["warehouse/t/metadata/uncommitted.avro"]


def test_it_still_works_after_s3fs_makes_its_client_again(file_io):
    file_io.get_fs("s3").connect(refresh=True)
    file_io.delete("s3://bucket/a")
    assert Store.deleted == ["a"]


def test_installed_once_and_for_this_call_only():
    from botocore import handlers

    s3_compat.install()
    s3_compat.install()
    ours = [spec for spec in handlers.BUILTIN_HANDLERS if spec[1] is s3_compat.add_content_md5]
    assert ours == [("before-call.s3.DeleteObjects", s3_compat.add_content_md5)]
