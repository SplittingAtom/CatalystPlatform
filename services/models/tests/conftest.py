"""Authz test harness for the models adapter.

Exercises the REAL AuthMiddleware dispatch (auth on, no dev bypass) with
the external edges faked: GoTrue token validation, the auth repository
(app DB), and the endpoint-security module lookup. The gateway client is
replaced so no HTTP leaves the test process.
"""

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import api.middleware.auth as auth_mw
from models.auth import CurrentUser, PermissionMatrix
from services.models.main import create_app

USER_ID = uuid.uuid4()
SUPABASE_ID = uuid.uuid4()
SERVICE_ACCOUNT_ID = uuid.uuid4()
VALID_JWT = "valid-jwt-token"
VALID_SK = "sk_live_valid_service_key"


class FakeGateway:
    base_url = "http://catalyst-models"

    async def alive(self) -> bool:
        return True

    async def model_info(self) -> list[dict]:
        return [
            {"model_name": "catalyst/fast", "backing_model": "ollama_chat/gpt-oss:20b-cloud"},
            {"model_name": "catalyst/reasoning", "backing_model": "ollama_chat/deepseek-v4-pro:cloud"},
            {"model_name": "catalyst/code", "backing_model": "ollama_chat/kimi-k2.7-code:cloud"},
            {"model_name": "*", "backing_model": "ollama_chat/*"},
        ]


def _repo_user():
    return SimpleNamespace(
        id=USER_ID,
        supabase_id=SUPABASE_ID,
        email="user@splittingatom.com",
        display_name="Test User",
        role=None,
        groups=[],
        is_super_admin=False,
        effective_permissions=PermissionMatrix(),
        is_active=True,
    )


class FakeAuthRepo:
    def get_user_by_supabase_id(self, supabase_id):
        return _repo_user() if supabase_id == SUPABASE_ID else None

    def validate_api_key(self, api_key):
        if api_key != VALID_SK:
            return None
        return CurrentUser(
            id=SERVICE_ACCOUNT_ID,
            email="svc@splittingatom.com",
            display_name="test service account",
            is_super_admin=False,
            effective_permissions=PermissionMatrix(),
            is_service_account=True,
        )

    def update_last_login(self, user_id):
        pass


class FakeSupabase:
    def validate_token_sync(self, token):
        if token != VALID_JWT:
            return None
        return {"sub": str(SUPABASE_ID), "email": "user@splittingatom.com"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth_mw, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_mw, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(auth_mw, "get_supabase_client", lambda: FakeSupabase())
    monkeypatch.setattr(
        auth_mw.AuthMiddleware, "_get_auth_repository", lambda self: FakeAuthRepo())
    # No endpoint-security DB in unit tests: no module is public.
    async def no_mode(self, module):
        return None
    monkeypatch.setattr(auth_mw.AuthMiddleware, "_get_module_auth_mode", no_mode)

    return TestClient(create_app(gateway=FakeGateway()))
