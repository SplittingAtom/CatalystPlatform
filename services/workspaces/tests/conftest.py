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
        self.admin_calls = []
        self.basic_calls = []
        self.sudo_calls = []
        self.shadow_users = {}   # username -> {"active": bool, "prohibit_login": bool}
        self.orgs = []
        self.teams = []
        self.keys = []
        self.tokens = {}         # username -> list of {"id","name"}
        self._token_seq = 0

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
            return 200, [{"sha": "abc123", "author": {"login": "alice"},
                          "commit": {"message": "init",
                                     "author": {"name": "Alice Git"},
                                     "committer": {"date": "2026-08-01T00:00:00Z"}}}]
        if path.endswith(".diff"):
            return 200, "diff --git a/hello.txt b/hello.txt"
        if "/raw/" in path:
            return 200, "raw-bytes"
        return 404, {"message": f"unhandled {path}"}


class FakeStream:
    """Tiny Valkey stand-in: xadd/xread streams + get/setex KV (revocation)."""

    def __init__(self):
        self.entries = []
        self.kv = {}

    async def setex(self, key, ttl, value):
        self.kv[key] = value

    async def get(self, key):
        return self.kv.get(key)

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
def session_refusals():
    """subject or GoTrue session id -> refusal reason (FakeIdentityDB.session_refusal)."""
    return {}


@pytest.fixture
def app(settings, fake_forgejo, fake_stream, session_refusals, monkeypatch):
    application = create_app(settings=settings, stream=fake_stream,
                             identity_db=FakeIdentityDB([], refusals=session_refusals))

    from app import forgejo

    async def fake_request(self, method, path, sudo=None, params=None, **kwargs):
        status, body = await fake_forgejo.handle(method, path, sudo, params)
        return forgejo.ForgejoResponse(status_code=status, body=body)

    monkeypatch.setattr(forgejo.ForgejoClient, "_request", fake_request)
    monkeypatch.setattr(forgejo.ForgejoClient, "admin",
                        lambda self, m, p, json=None, params=None: _fake_admin(fake_forgejo, m, p, json, params))
    fake_forgejo.shadow_users["alice"] = {"active": True, "prohibit_login": False}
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


class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body


async def _fake_admin(fake, method, path, json=None, params=None):
    fake.admin_calls.append((method, path))
    parts = path.strip("/").split("/")
    if method == "GET" and parts[0] == "users" and len(parts) == 2:
        u = fake.shadow_users.get(parts[1])
        if u is None:
            return _Resp(404, {"message": "no user"})
        return _Resp(200, {"email": f"{parts[1]}@example.com", **u})
    if method == "POST" and path == "/admin/users":
        fake.shadow_users[json["username"]] = {"active": True, "prohibit_login": False,
                                               "email": json["email"]}
        return _Resp(201, {"username": json["username"]})
    if method == "PATCH" and parts[:2] == ["admin", "users"]:
        u = fake.shadow_users.setdefault(parts[2], {"active": True, "prohibit_login": False})
        u["active"] = json["active"]; u["prohibit_login"] = json["prohibit_login"]
        return _Resp(200, {})
    if method == "POST" and parts[:2] == ["admin", "users"] and parts[-1] == "keys":
        fake.keys.append((parts[2], json["title"]))
        return _Resp(201, {"id": len(fake.keys)})
    if method == "GET" and parts[0] == "orgs" and parts[2:3] == ["members"]:
        return _Resp(204 if parts[1] == f"org-of-{parts[3]}" else 404, None)
    return _Resp(404, {"message": f"unhandled admin {path}"})


async def _fake_basic(fake, method, path, json=None):
    fake.basic_calls.append((method, path))
    parts = path.strip("/").split("/")
    if method == "POST" and parts[0] == "users" and parts[-1] == "tokens":
        fake._token_seq += 1
        tok = {"id": fake._token_seq, "name": json["name"]}
        fake.tokens.setdefault(parts[1], []).append(tok)
        return _Resp(201, {"sha1": f"fjt_{fake._token_seq}", **tok})
    if method == "GET" and parts[0] == "users" and parts[-1] == "tokens":
        return _Resp(200, fake.tokens.get(parts[1], []))
    if method == "DELETE" and parts[0] == "users" and parts[2] == "tokens":
        toks = fake.tokens.get(parts[1], [])
        fake.tokens[parts[1]] = [t for t in toks if parts[3] not in (str(t["id"]), t["name"])]
        return _Resp(204, {})
    return _Resp(404, {"message": f"unhandled basic {path}"})


async def _fake_sudo(fake, method, path, sudo, json=None, params=None):
    fake.sudo_calls.append((method, path, sudo))
    if method == "POST" and path == "/orgs":
        if json["username"] in fake.orgs:
            return _Resp(422, {"message": "taken"})
        fake.orgs.append(json["username"])
        return _Resp(201, {"username": json["username"]})
    if method == "POST" and path.endswith("/teams"):
        fake.teams.append((path.split("/")[2], json["name"], sudo))
        return _Resp(201, {"name": json["name"]})
    return _Resp(404, {"message": f"unhandled sudo {path}"})


class FakeIdentityDB:
    def __init__(self, users, refusals=None):
        self.users = users
        self.refusals = refusals if refusals is not None else {}
        self.session_checks = []

    async def session_refusal(self, subject, gotrue_session_id, sso_enabled=True):
        self.session_checks.append((subject, gotrue_session_id))
        self.sso_enabled_seen = sso_enabled
        if isinstance(self.refusals, Exception):
            raise self.refusals
        return self.refusals.get(gotrue_session_id) or self.refusals.get(subject)

    async def list_users(self):
        return self.users

    async def get_user_by_email(self, email):
        return next((u for u in self.users if u.email.lower() == email.lower()), None)


@pytest.fixture
def fake_identity_users():
    from app.identity_db import IdentityUser
    return [
        IdentityUser(id="u1", email="alice@example.com", display_name="Alice",
                     is_active=True, is_super_admin=True),
        IdentityUser(id="u2", email="mallory@example.com", display_name="Mallory",
                     is_active=False, is_super_admin=False),
    ]


@pytest.fixture
def identity_app(settings, fake_forgejo, fake_stream, fake_identity_users, monkeypatch):
    from app import forgejo
    from app.main import create_app

    application = create_app(settings=settings, stream=fake_stream,
                             identity_db=FakeIdentityDB(fake_identity_users))

    async def fake_request(self, method, path, sudo=None, params=None, **kwargs):
        status, body = await fake_forgejo.handle(method, path, sudo, params)
        return forgejo.ForgejoResponse(status_code=status, body=body)

    monkeypatch.setattr(forgejo.ForgejoClient, "_request", fake_request)
    monkeypatch.setattr(forgejo.ForgejoClient, "admin",
                        lambda self, m, p, json=None, params=None: _fake_admin(fake_forgejo, m, p, json, params))
    monkeypatch.setattr(forgejo.ForgejoClient, "admin_basic",
                        lambda self, m, p, json=None: _fake_basic(fake_forgejo, m, p, json))
    monkeypatch.setattr(forgejo.ForgejoClient, "sudo",
                        lambda self, m, p, sudo, json=None, params=None: _fake_sudo(fake_forgejo, m, p, sudo, json, params))
    return application
