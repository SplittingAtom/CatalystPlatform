"""CAT-391: an owner check compares the Catalyst user id, never the sign-in
subject.

A person's session token carries the subject (``sub``). Owners are recorded
with the Catalyst user id (``users.id``), a different value. The test console
relay and the application forward-auth both compared the subject with a
recorded owner, so every owner was refused on their own private model and
their own private application. They now ask the api who the token belongs to.

Every failure of that lookup must leave the caller as nobody: these are the
refusal tests.
"""

import time

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.routes import serving_test

from .conftest import JWT_SECRET

# One person, two ids. The live test account's looked like these.
SUBJECT = "7b216730-0000-4000-8000-0000000000aa"     # token sub = users.supabase_id
USER_ID = "6d306325-0000-4000-8000-0000000000bb"     # users.id = every owner_id
OTHER_USER_ID = "99999999-0000-4000-8000-0000000000cc"
INTERNAL = "internal-token-for-tests"


def _token(sub=SUBJECT, email="owner@example.com"):
    return jwt.encode({"sub": sub, "email": email, "aud": "authenticated",
                       "exp": int(time.time()) + 3600}, JWT_SECRET, algorithm="HS256")


def _me(user_id=USER_ID, supabase_id=SUBJECT):
    """What the api's GET /auth/me answers (the fields used here)."""
    return {"id": user_id, "supabase_id": supabase_id, "email": "owner@example.com",
            "is_super_admin": False}


@pytest.fixture
def upstream(monkeypatch):
    """Answer the BFF's outbound calls by URL and record them. ``routes`` maps
    a URL fragment to (status, json) or to an exception to raise."""
    calls, routes = [], {}

    async def fake_request(self, method, url, **kwargs):
        url = str(url)
        calls.append({"method": method, "url": url,
                      "headers": dict(kwargs.get("headers") or {}),
                      "params": kwargs.get("params")})
        for fragment, answer in routes.items():
            if fragment in url:
                if isinstance(answer, Exception):
                    raise answer
                status, body = answer
                if isinstance(body, str):
                    return httpx.Response(status, text=body)
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={"detail": f"unhandled {url}"})

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    return calls, routes


def _sent_to(calls, fragment):
    return [c for c in calls if fragment in c["url"]]


# -- the test console relay --------------------------------------------------

@pytest.fixture
def console(app, upstream, monkeypatch):
    monkeypatch.setattr(serving_test, "SERVING_INTERNAL_TOKEN", INTERNAL)
    calls, routes = upstream
    routes["/infer"] = (200, {"predictions": [1]})

    def run(headers=None, token=None):
        r = TestClient(app).post(
            "/serving-test/acme/churn/model-a/infer", json={"inputs": [[1]]},
            headers={"Authorization": f"Bearer {token or _token()}", **(headers or {})})
        sent = _sent_to(calls, "/infer")
        return r, (sent[-1]["headers"] if sent else None)
    return run, routes, calls


def test_console_names_the_tester_by_catalyst_user_id_not_subject(console):
    run, routes, calls = console
    routes["/auth/me"] = (200, _me())
    r, sent = run()
    assert r.status_code == 200
    assert sent["X-Serving-User-Id"] == USER_ID
    assert SUBJECT not in sent.values()
    # The api was asked with the caller's own validated token.
    asked = _sent_to(calls, "/auth/me")[0]
    assert asked["headers"]["Authorization"].startswith("Bearer ")


@pytest.mark.parametrize("answer", [
    (401, {"detail": "invalid"}),
    (403, {"detail": "inactive"}),
    (500, {"detail": "boom"}),
    (200, "not json"),
    (200, ["a", "list"]),
    (200, {"email": "owner@example.com"}),                 # no id
    (200, _me(user_id="")),
    (200, _me(user_id=None)),
    (200, {"id": USER_ID}),                                # not said for whom
    (200, _me(supabase_id=None)),
    (200, _me(supabase_id="someone-else")),                # about another person
    httpx.ConnectError("api down"),
    httpx.ReadTimeout("api slow"),
], ids=["401", "403", "500", "not-json", "list", "no-id", "empty-id", "null-id",
        "no-subject", "null-subject", "other-subject", "unreachable", "timeout"])
def test_console_names_nobody_when_the_id_cannot_be_established(console, answer):
    """No header: the router refuses a private model, and a model open to the
    Workspace still answers."""
    run, routes, _ = console
    routes["/auth/me"] = answer
    r, sent = run()
    assert r.status_code == 200          # the relay itself still works
    assert "X-Serving-User-Id" not in sent
    assert USER_ID not in sent.values() and SUBJECT not in sent.values()


@pytest.mark.parametrize("header", ["X-Serving-User-Id", "x-serving-user-id",
                                    "X-Catalyst-User-Id", "X-User-Id"])
def test_console_never_takes_the_id_from_the_caller(console, header):
    """Someone else, claiming the owner's id in a header of their own."""
    run, routes, _ = console
    routes["/auth/me"] = (200, _me(user_id=OTHER_USER_ID))
    _, sent = run(headers={header: USER_ID})
    assert sent["X-Serving-User-Id"] == OTHER_USER_ID
    assert USER_ID not in sent.values()

    routes["/auth/me"] = (401, {"detail": "invalid"})
    _, sent = run(headers={header: USER_ID})
    assert "X-Serving-User-Id" not in sent and USER_ID not in sent.values()


def test_console_needs_a_session_before_anything_is_asked(console, app):
    run, _, calls = console
    r = TestClient(app).post("/serving-test/acme/churn/model-a/infer", json={})
    assert r.status_code == 401
    r = TestClient(app).post("/serving-test/acme/churn/model-a/infer", json={},
                             headers={"Authorization": "Bearer forged",
                                      "X-Serving-User-Id": USER_ID})
    assert r.status_code == 401
    assert calls == []


# -- the application forward-auth (private tier) -----------------------------

def _app_row(owner_id=USER_ID, tier="private"):
    return {"subdomain": "demo", "access_tier": tier, "owner_id": owner_id,
            "workspace": "acme", "status": "ready"}


@pytest.fixture
def forward(app, upstream):
    calls, routes = upstream

    def run(token=None, headers=None):
        return TestClient(app).get(
            "/auth/forward-app",
            headers={"Authorization": f"Bearer {token or _token()}",
                     "X-Forwarded-Host": "demo.app.foundry.example.com",
                     **(headers or {})})
    return run, routes, calls


def test_private_app_opens_for_its_owner(forward):
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row())
    routes["/auth/me"] = (200, _me())
    r = run()
    assert r.status_code == 200, r.text
    assert r.headers["X-Catalyst-Email"] == "owner@example.com"


def test_private_app_refuses_someone_else(forward):
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row())
    routes["/auth/me"] = (200, _me(user_id=OTHER_USER_ID))
    r = run()
    assert r.status_code == 403
    assert "X-Catalyst-User" not in r.headers


def test_private_app_refuses_a_subject_that_equals_the_owner_id(forward):
    """The old comparison. A token whose SUBJECT is the owner's user id is not
    the owner: only the Catalyst user id of that token counts."""
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row(owner_id=USER_ID))
    routes["/auth/me"] = (200, _me(user_id=OTHER_USER_ID, supabase_id=USER_ID))
    assert run(token=_token(sub=USER_ID)).status_code == 403


@pytest.mark.parametrize("me", [
    (401, {"detail": "invalid"}), (500, {}), (200, {"email": "x"}),
    (200, _me(supabase_id="someone-else")), httpx.ConnectError("api down"),
], ids=["401", "500", "no-id", "other-subject", "unreachable"])
def test_private_app_refuses_when_the_id_cannot_be_established(forward, me):
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row())
    routes["/auth/me"] = me
    assert run().status_code == 403


@pytest.mark.parametrize("owner_id", ["", None])
def test_private_app_without_a_recorded_owner_opens_for_nobody(forward, owner_id):
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row(owner_id=owner_id))
    routes["/auth/me"] = (200, _me())
    assert run().status_code == 403
    # ... not even for a caller whose id also came back empty.
    routes["/auth/me"] = (200, _me(user_id=""))
    assert run().status_code == 403


def test_private_app_never_takes_the_id_from_the_caller(forward):
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row())
    routes["/auth/me"] = (200, _me(user_id=OTHER_USER_ID))
    for header in ("X-Catalyst-User-Id", "X-Serving-User-Id", "X-User-Id"):
        assert run(headers={header: USER_ID}).status_code == 403


def test_private_app_needs_a_session(forward, app):
    _, routes, calls = forward
    routes["/apps/access"] = (200, _app_row())
    r = TestClient(app).get("/auth/forward-app",
                            headers={"X-Forwarded-Host": "demo.app.foundry.example.com"})
    assert r.status_code == 401 and calls == []


@pytest.mark.parametrize("email,status", [("owner@example.com", 200), ("owner@other.example", 403)])
def test_workspace_app_opens_for_the_members_own_account_only(
        forward, app, monkeypatch, fake_forgejo, email, status):
    """The git account ``owner`` is a member; two people can derive that name (CAT-421)."""
    run, routes, _ = forward
    routes["/apps/access"] = (200, _app_row(tier="workspace"))
    fake_forgejo.shadow_users["owner"] = {"active": True, "prohibit_login": False, "email": email}

    async def member(*_a, **_kw):
        return httpx.Response(204)
    monkeypatch.setattr(app.state.forgejo, "sudo", member)
    assert run().status_code == status


def test_authenticated_tier_does_not_ask_for_the_user_id(forward):
    """Unchanged: any valid session, with no extra call to the api."""
    run, routes, calls = forward
    routes["/apps/access"] = (200, _app_row(tier="authenticated"))
    assert run().status_code == 200
    assert _sent_to(calls, "/auth/me") == []
