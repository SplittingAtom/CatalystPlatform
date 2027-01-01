"""CAT-426: the login check in front of a development Runtime. Its image runs
without a login, so everything here that is not a 200 keeps a shell closed."""

import time

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.routes import identity

from .conftest import JWT_SECRET

HOST = "ws-0a1b2c3d4e.example.com"


def _token(exp=3600, secret=JWT_SECRET, **claims):
    return jwt.encode({"sub": "s-1", "email": "a@example.com", "aud": "authenticated",
                       "exp": int(time.time()) + exp, **claims}, secret, algorithm="HS256")


@pytest.fixture
def ask(app, monkeypatch):
    """(run, compute, calls): ``compute["answer"]`` is a status or an exception."""
    identity._runtime_ok.clear()
    compute, calls = {"answer": 200}, []

    async def get(self, url, **kw):
        calls.append((str(url), kw["params"], kw["headers"]))
        if isinstance(compute["answer"], Exception):
            raise compute["answer"]
        return httpx.Response(compute["answer"], json={})
    monkeypatch.setattr(httpx.AsyncClient, "get", get)

    def run(**headers):
        return TestClient(app).get("/auth/forward-runtime", headers={
            "X-Forwarded-Host": HOST, **{k.replace("_", "-"): v for k, v in headers.items()}})
    return run, compute, calls


def test_who_may_open_it_gets_in_and_compute_is_asked_as_them(ask):
    run, _, calls = ask
    token = _token()
    assert run(Cookie=f"catalyst_token={token}").status_code == 200
    url, params, headers = calls[0]
    assert url.endswith("/dev-runtimes/access") and params == {"slug": "0a1b2c3d4e"}
    assert headers == {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("headers", [
    {}, {"Cookie": "other=1"}, {"Cookie": "catalyst_token=junk"},
    {"Cookie": f"catalyst_token={_token(exp=-10)}"},
    {"Cookie": f"catalyst_token={_token(secret='x' * 40)}"},
    {"Authorization": "token abc"},
], ids=["nothing", "other-cookie", "junk", "expired", "forged", "jupyter-token"])
def test_no_valid_session_is_refused_without_asking(ask, headers):
    run, _, calls = ask
    assert run(**headers).status_code == 401 and calls == []


@pytest.mark.parametrize("answer,status", [
    (404, 403), (403, 403), (401, 403), (500, 403), (httpx.ConnectError("down"), 502)])
def test_anything_but_a_yes_is_refused_and_not_remembered(ask, answer, status):
    run, compute, calls = ask
    compute["answer"] = answer
    cookie = f"catalyst_token={_token()}"
    assert [run(Cookie=cookie).status_code for _ in range(2)] == [status, status]
    assert len(calls) == 2


@pytest.mark.parametrize("origin", [
    "https://demo.app.foundry.example.com", "null", "https://evil.example",
    f"https://{HOST}.evil.example", f"https://x@{HOST}", ""])
def test_another_sites_page_is_refused(ask, origin):
    """A published application is same-site: the browser sends it the cookie."""
    run, _, calls = ask
    assert run(Cookie=f"catalyst_token={_token()}", Origin=origin).status_code == 403
    assert calls == []


def test_its_own_page_is_not(ask):
    run, _, _ = ask
    assert run(Cookie=f"catalyst_token={_token()}", Origin=f"https://{HOST}").status_code == 200


def test_the_session_is_kept_from_the_runtime(ask):
    run, _, _ = ask
    t = _token()
    r = run(Cookie=f"_xsrf=2|ab==; catalyst_token={t}; username-ws=x", Authorization="token j")
    assert r.headers["Cookie"] == "_xsrf=2|ab==; username-ws=x"
    assert r.headers["Authorization"] == "token j"
    r = run(Cookie=f"catalyst_token={t}", Authorization=f"Bearer {t}")
    assert "Cookie" not in r.headers and "Authorization" not in r.headers


def test_a_yes_is_kept_briefly_for_that_person_and_runtime_only(ask, monkeypatch):
    run, compute, calls = ask
    mine, now = f"catalyst_token={_token()}", [1000.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: now[0])
    assert run(Cookie=mine).status_code == run(Cookie=mine).status_code == 200
    assert len(calls) == 1
    compute["answer"] = 404
    assert run(Cookie=f"catalyst_token={_token(sub='s-2')}").status_code == 403
    assert run(Cookie=mine, X_Forwarded_Host="ws-ffffffffff.example.com").status_code == 403
    assert run(Cookie=mine).status_code == 200
    now[0] += identity._RUNTIME_OK_SECONDS + 1
    assert run(Cookie=mine).status_code == 403


@pytest.mark.parametrize("host", ["demo.app.foundry.example.com", "ws-.example.com", "ws-a_b.example.com"])
def test_another_host_is_refused(ask, host):
    run, _, calls = ask
    assert run(Cookie=f"catalyst_token={_token()}", X_Forwarded_Host=host).status_code == 400
    assert calls == []
