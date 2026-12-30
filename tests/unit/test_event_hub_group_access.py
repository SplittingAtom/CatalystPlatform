"""Access is checked again on every consumer-group call and on open SSE
connections (CAT-397 ac-3). Delivery itself is tested against a real Valkey
in tests/integration/test_event_hub_delivery_valkey.py."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import event_hub as routes
from core.event_scope import ReaderScope, ScopeUnavailable
from core.permissions import ANONYMOUS_USER
from models.event_subscriptions import DeliveryMethod

OWNER = uuid4()


def _user(uid=OWNER, *, super_admin=False, allowed=True):
    return SimpleNamespace(
        id=uid, email="kai@example.com", is_super_admin=super_admin, is_service_account=False,
        is_active=True,
        effective_permissions=MagicMock(has_access=MagicMock(return_value=allowed)))


def _sub(stream="events:catalog"):
    return SimpleNamespace(id=uuid4(), user_id=OWNER, delivery=DeliveryMethod.CONSUMER_GROUP,
                           streams=[stream], event_types=None, filters={}, consumer_group="g")


class _Hub:
    def __init__(self):
        self.read = False
        self.acked = []

    def note_expired_unread(self, *a):
        return 0

    def pending_idle(self, *a, **k):
        return []

    def has_test_events(self, *a):
        return False

    def subscribe(self, *a, **k):
        self.read = True
        return []

    def ack(self, stream, group, *ids):
        self.acked.extend(ids)
        return len(ids)

    def group_stats(self, *a):
        return {}

    def group_info(self, stream, group):
        return {"name": group, "pending": 0, "consumers": 0, "lag": 0,
                "last-delivered-id": "0-0", "entries-read": 0}

    def stream_info(self, stream):
        return {"length": 0}

    def oldest_pending(self, *a):
        return None

    def dead_letter_info(self, *a):
        return {"count": 0, "total": 0}

    def dead_letter_read(self, *a):
        return []

    def dead_letter_remove(self, *a):
        return 0


class _World:
    def __init__(self, caller, *, access=True, stream="events:catalog", owner_row="same"):
        self.hub = _Hub()
        self.stream = stream
        app = FastAPI()
        app.include_router(routes.router)

        @app.middleware("http")
        async def inject(request, call_next):
            request.state.user = caller
            return await call_next(request)

        self.client = TestClient(app)
        repo = MagicMock()
        repo.get_subscription_by_group.return_value = _sub(stream)
        self.auth_repo = MagicMock()
        self.auth_repo.get_user.return_value = _user() if owner_row == "same" else owner_row
        self._patches = [
            patch("api.routes.event_hub.is_feature_enabled", return_value=True),
            patch("core.event_stream_access.has_access",
                  side_effect=lambda user, module, level: access(user) if callable(access) else access),
            patch("core.event_hub.get_event_hub", return_value=self.hub),
            patch("api.routes.event_hub._get_subscription_repo", return_value=repo),
            patch("core.auth_repository.AuthRepository", return_value=self.auth_repo),
            patch("api.routes.event_hub.get_app_db_uri", return_value="postgresql://t"),
        ]

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()

    def url(self, tail):
        return f"/event-hub/streams/{self.stream}/groups/g/{tail}"


class TestOwnerAccessIsCheckedOnEveryCall:
    def test_owner_who_lost_the_module_grant_stops_receiving(self):
        """The subscription was made while they had access. It does not matter."""
        with _World(_user(), access=False) as w:
            assert w.client.post(w.url("read")).status_code == 403
            assert w.client.post(w.url("ack"), json={"entry_ids": ["1-0"]}).status_code == 403
            assert w.client.get(w.url("status")).status_code == 403
            assert w.client.get(w.url("dead-letter")).status_code == 403
            assert w.client.post(w.url("dead-letter/ack"),
                                 json={"entry_ids": ["1-0"]}).status_code == 403
        assert w.hub.read is False and w.hub.acked == []

    def test_owner_with_access_reads(self):
        with _World(_user()) as w:
            resp = w.client.post(w.url("read"))
        assert resp.status_code == 200 and w.hub.read is True
        # The owner is the caller: the request itself was the check.
        w.auth_repo.get_user.assert_not_called()

    def test_somebody_else_is_refused(self):
        with _World(_user(uid=uuid4())) as w:
            for call in (lambda: w.client.post(w.url("read")),
                         lambda: w.client.get(w.url("status")),
                         lambda: w.client.get(w.url("dead-letter"))):
                assert call().status_code == 403
        assert w.hub.read is False

    @pytest.mark.parametrize("owner_row", [
        None,                                             # account deleted
        SimpleNamespace(is_active=False, is_super_admin=False),   # deactivated
    ])
    def test_admin_cannot_drain_a_group_whose_owner_is_gone(self, owner_row):
        with _World(_user(uid=uuid4(), super_admin=True), owner_row=owner_row) as w:
            assert w.client.post(w.url("read")).status_code == 403
            assert w.client.post(w.url("ack"), json={"entry_ids": ["1-0"]}).status_code == 403
        assert w.hub.read is False and w.hub.acked == []

    def test_admin_cannot_drain_a_group_whose_owner_lost_the_grant(self):
        admin = _user(uid=uuid4(), super_admin=True)
        with _World(admin, access=lambda user: user is admin) as w:
            assert w.client.post(w.url("read")).status_code == 403
        assert w.hub.read is False

    def test_owner_lookup_error_fails_closed(self):
        with _World(_user(uid=uuid4(), super_admin=True)) as w:
            w.auth_repo.get_user.side_effect = RuntimeError("db down")
            assert w.client.post(w.url("read")).status_code == 403
        assert w.hub.read is False

    def test_admin_reads_an_active_owners_group_on_an_unscoped_stream(self):
        with _World(_user(uid=uuid4(), super_admin=True)) as w:
            assert w.client.post(w.url("read")).status_code == 200
        w.auth_repo.get_user.assert_called_once_with(OWNER)

    def test_admin_may_look_at_any_groups_status_but_not_its_dead_letters(self):
        with _World(_user(uid=uuid4(), super_admin=True), stream="events:serving") as w:
            status = w.client.get(w.url("status"))
            assert status.status_code == 200 and status.json()["undelivered"] == 0
            assert w.client.get(w.url("dead-letter")).status_code == 403
            assert w.client.post(w.url("read")).status_code == 403

    def test_status_of_a_group_missing_from_the_stream_is_404(self):
        with _World(_user()) as w:
            w.hub.group_info = lambda *a: None
            assert w.client.get(w.url("status")).status_code == 404


class TestSseRecheck:
    def _request(self, *, auth_enabled=True, headers=None, token=None):
        from starlette.datastructures import Headers

        return SimpleNamespace(
            headers=Headers(headers if headers is not None else {"authorization": "Bearer jwt"}),
            cookies={}, query_params={"token": token} if token else {},
            state=SimpleNamespace(auth_enabled=auth_enabled))

    def _run(self, request, user, streams, *, resolved="same", access=True, scope=None):
        resolver = SimpleNamespace(resolve_credential=AsyncMock(
            return_value=user if resolved == "same" else resolved))
        scope_patch = (patch("core.event_scope.resolve_reader_scope", side_effect=scope)
                       if isinstance(scope, Exception) else
                       patch("core.event_scope.resolve_reader_scope", return_value=scope))
        with patch("api.middleware.auth.get_credential_resolver", return_value=resolver), \
             patch("core.event_stream_access.has_access",
                   side_effect=lambda u, module, level: access(module) if callable(access) else access), \
             scope_patch:
            return asyncio.run(routes._sse_recheck(request, user, streams)), resolver

    def test_revoked_key_or_deactivated_user_ends_the_stream(self):
        result, resolver = self._run(self._request(), _user(), ["events:catalog"], resolved=None)
        assert result is None
        resolver.resolve_credential.assert_awaited_once_with("jwt")

    def test_token_from_the_query_string_is_rechecked_too(self):
        request = self._request(headers={}, token="sse-token")
        result, resolver = self._run(request, _user(), ["events:catalog"], resolved=None)
        assert result is None
        resolver.resolve_credential.assert_awaited_once_with("sse-token")

    def test_resolver_error_ends_the_stream(self):
        resolver = SimpleNamespace(resolve_credential=AsyncMock(side_effect=RuntimeError("db")))
        with patch("api.middleware.auth.get_credential_resolver", return_value=resolver):
            assert asyncio.run(routes._sse_recheck(
                self._request(), _user(), ["events:catalog"])) is None

    def test_losing_every_stream_ends_it(self):
        result, _ = self._run(self._request(), _user(), ["events:catalog"], access=False)
        assert result is None

    def test_losing_one_stream_keeps_the_others(self):
        result, _ = self._run(self._request(), _user(), ["events:catalog", "events:query"],
                              access=lambda module: module == "catalog")
        assert result == (["events:catalog"], None)

    def test_membership_is_looked_up_again(self):
        fresh = ReaderScope(user_id=str(OWNER), workspaces=frozenset({"acme"}))
        result, _ = self._run(self._request(), _user(), ["events:serving"], scope=fresh)
        assert result == (["events:serving"], fresh)

    def test_unknown_membership_withholds_scoped_events(self):
        from api.routes.event_hub import _sse_frame

        result, _ = self._run(self._request(), _user(), ["events:serving"],
                              scope=ScopeUnavailable("down"))
        streams, scope = result
        assert streams == ["events:serving"] and scope is None
        message = {"type": "message", "channel": "pubsub:events:serving",
                   "data": '{"event_type": "x", "metadata": "{\\"workspace\\": \\"acme\\", '
                           '\\"visibility\\": \\"workspace\\"}"}'}
        assert _sse_frame(message, scope, None) is None

    def test_auth_disabled_has_no_credential_to_recheck(self):
        result, resolver = self._run(self._request(auth_enabled=False), ANONYMOUS_USER,
                                     ["events:catalog"])
        assert result == (["events:catalog"], None)
        resolver.resolve_credential.assert_not_awaited()
