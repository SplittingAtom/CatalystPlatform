import json
import time

import jwt
import pytest

from app.config import Settings
from app.main import create_app

JWT_SECRET = "test-jwt-secret-which-is-long-enough-123456"
ADMIN_TOKEN = "fjt_admin_token_never_leaks"
WEBHOOK_SECRET = "hook-secret"


class FakeForgejoAPI:
    """Minimal stand-in for the Forgejo REST API used by the BFF client.

    Records every (method, path, sudo) call so tests can assert Sudo headers
    and cache behavior (call counts).
    """

    def __init__(self):
        self.calls = []
        self.tree_serves = 0

    async def handle(self, method, path, sudo, params):
        self.calls.append((method, path, sudo))
        if "/repos/secret/hidden" in path:
            return 404, {"message": "not found"}
        if path == "/user/orgs":
            return 200, [{"name": f"org-of-{sudo}"}]
        if path.startswith("/orgs/") and path.endswith("/repos"):
            org = path.split("/")[2]
            return 200, [{"name": "proj1", "full_name": f"{org}/proj1", "private": True}]
        if path.endswith("/branches/main"):
            return 200, {"commit": {"id": "abc123"}}
        if "/git/trees/" in path:
            self.tree_serves += 1
            return 200, {"sha": "abc123", "tree": [{"path": "hello.txt", "type": "blob"}]}
        if path.endswith("/contents/README.md"):
            return 200, {"content": "aGVsbG8=", "encoding": "base64", "sha": "r1"}
        if path.endswith("/commits") or "/commits?" in path:
            return 200, [{"sha": "abc123", "commit": {"message": "init"}}]
        if path.endswith(".diff"):
            return 200, "diff --git a/hello.txt b/hello.txt"
        if "/raw/" in path:
            return 200, "raw-bytes"
        return 404, {"message": f"unhandled {path}"}


class FakeStream:
    """Tiny Valkey-stream stand-in: xadd + xread with the subset we use."""

    def __init__(self):
        self.entries = []

    async def xadd(self, stream, fields, maxlen=None, approximate=True):
        entry_id = f"{len(self.entries) + 1}-0"
        self.entries.append((entry_id, dict(fields)))
        return entry_id

    async def xread(self, streams, count=None, block=None):
        stream_name = next(iter(streams))
        last_id = streams[stream_name]
        idx = 0 if last_id in ("$", "0-0", "0") else int(last_id.split("-")[0])
        pending = self.entries[idx:]
        if not pending:
            return []
        return [[stream_name, [(eid, fields) for eid, fields in pending]]]

    async def aclose(self):
        pass


@pytest.fixture
def fake_forgejo():
    return FakeForgejoAPI()


@pytest.fixture
def fake_stream():
    return FakeStream()


@pytest.fixture
def settings():
    return Settings(
        forgejo_url="http://forgejo.test:3000",
        forgejo_admin_token=ADMIN_TOKEN,
        supabase_jwt_secret=JWT_SECRET,
        forge_webhook_secret=WEBHOOK_SECRET,
        valkey_url="redis://unused:6379/0",
    )


@pytest.fixture
def app(settings, fake_forgejo, fake_stream, monkeypatch):
    application = create_app(settings=settings, stream=fake_stream)

    from app import forgejo

    async def fake_request(self, method, path, sudo=None, params=None, **kwargs):
        status, body = await fake_forgejo.handle(method, path, sudo, params)
        return forgejo.ForgejoResponse(status_code=status, body=body)

    monkeypatch.setattr(forgejo.ForgejoClient, "_request", fake_request)
    return application


@pytest.fixture
def token():
    return jwt.encode(
        {"sub": "user-1", "email": "alice@example.com", "aud": "authenticated",
         "exp": int(time.time()) + 3600},
        JWT_SECRET, algorithm="HS256",
    )


@pytest.fixture
def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def sign_webhook(body: bytes, secret: str = WEBHOOK_SECRET) -> str:
    import hashlib
    import hmac
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def webhook_body(**extra):
    return json.dumps({"repository": {"full_name": "alice/proj1"}, **extra}).encode()
