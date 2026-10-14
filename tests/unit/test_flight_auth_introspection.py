"""CAT-197 AC-3: the Python Arrow Flight auth handler validates through introspection.

The handler no longer carries its own JWT/API-key validation; it calls the
in-process introspection service, which shares the auth middleware's
resolution cache (TTL = AUTH_RESOLVED_CACHE_TTL, 30 s default).
"""

import ast
from pathlib import Path
from uuid import uuid4

import pyarrow.flight as flight
import pytest

import api.middleware.auth as authmod
import api.services.flight_auth as flight_auth
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

SK = "sk_live_" + "c" * 40
HANDLER_SRC = Path(flight_auth.__file__)


def _svc():
    return CurrentUser(
        id=uuid4(), email="svc@x.test", is_super_admin=False,
        effective_permissions=PermissionMatrix({"query": AccessLevel.READER}),
        is_service_account=True,
    )


@pytest.fixture
def auth_on(monkeypatch):
    monkeypatch.setattr(flight_auth, "is_auth_enabled", lambda: True)
    handler = flight_auth.CatalystFlightAuthHandler()
    monkeypatch.setattr(handler._settings.flight, "require_auth", True, raising=False)
    return handler


class TestHandlerUsesIntrospection:
    def test_active_credential_returns_subject(self, auth_on, monkeypatch):
        seen = []
        monkeypatch.setattr(flight_auth, "introspect_credential_sync",
                            lambda c: seen.append(c) or {"active": True, "sub": "u-1"})
        assert auth_on.is_valid(SK.encode()) == "u-1"
        assert seen == [SK]

    def test_bearer_prefix_is_stripped(self, auth_on, monkeypatch):
        seen = []
        monkeypatch.setattr(flight_auth, "introspect_credential_sync",
                            lambda c: seen.append(c) or {"active": True, "sub": "u-2"})
        assert auth_on.is_valid(b"Bearer eyJ.jwt.token") == "u-2"
        assert seen == ["eyJ.jwt.token"]

    def test_inactive_credential_is_rejected_generically(self, auth_on, monkeypatch):
        monkeypatch.setattr(flight_auth, "introspect_credential_sync", lambda c: {"active": False})
        with pytest.raises(flight.FlightUnauthenticatedError, match="Invalid credentials"):
            auth_on.is_valid(SK.encode())

    def test_introspection_error_fails_closed(self, auth_on, monkeypatch):
        def boom(c):
            raise RuntimeError("boom")

        monkeypatch.setattr(flight_auth, "introspect_credential_sync", boom)
        with pytest.raises(flight.FlightUnauthenticatedError):
            auth_on.is_valid(SK.encode())

    def test_empty_token_rejected_without_introspection(self, auth_on, monkeypatch):
        monkeypatch.setattr(flight_auth, "introspect_credential_sync",
                            lambda c: pytest.fail("must not introspect"))
        with pytest.raises(flight.FlightUnauthenticatedError):
            auth_on.is_valid(b"")

    def test_handshake_returns_subject(self, auth_on, monkeypatch):
        monkeypatch.setattr(flight_auth, "introspect_credential_sync",
                            lambda c: {"active": True, "sub": "u-3"})

        class Incoming:
            def read(self):
                return SK.encode()

        written = []

        class Outgoing:
            def write(self, b):
                written.append(b)

        assert auth_on.authenticate(Outgoing(), Incoming()) == b"u-3"
        assert written == [b"u-3"]

    def test_auth_disabled_is_anonymous_without_introspection(self, monkeypatch):
        monkeypatch.setattr(flight_auth, "is_auth_enabled", lambda: False)
        monkeypatch.setattr(flight_auth, "introspect_credential_sync",
                            lambda c: pytest.fail("must not introspect"))
        assert flight_auth.CatalystFlightAuthHandler().is_valid(b"anything") == "anonymous"


class TestNoDuplicatedValidation:
    def test_handler_imports_no_validation_backends(self):
        tree = ast.parse(HANDLER_SRC.read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        forbidden = {"core.supabase_client", "core.identity", "core.auth_repository",
                     "core.user_api_keys_repository", "jwt"}
        assert not imported & forbidden, imported & forbidden


class TestSharedCacheEndToEnd:
    """Real introspection service + real resolver, fake repository."""

    @pytest.fixture
    def repo(self, auth_on, monkeypatch):
        class Repo:
            keys = {SK: _svc()}
            calls = 0

            def validate_api_key(self, key):
                Repo.calls += 1
                return Repo.keys.get(key)

        r = Repo()
        monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: r)
        monkeypatch.setattr(authmod, "_credential_resolver", None)
        return r

    def test_cache_hit_then_expiry(self, auth_on, repo):
        sub = auth_on.is_valid(SK.encode())
        assert auth_on.is_valid(SK.encode()) == sub
        assert repo.calls == 1  # second call served from the shared resolution cache

        repo.keys.clear()  # key revoked
        authmod.get_credential_resolver()._auth_cache_advance_for_test(3600)
        with pytest.raises(flight.FlightUnauthenticatedError):
            auth_on.is_valid(SK.encode())
        assert repo.calls == 2
