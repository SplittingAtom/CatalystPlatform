"""WS 29c90b93: provisioner Model Gateway key helpers (mint/revoke/env)."""

import dataclasses
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from core.compute.config import get_compute_settings
from core.compute.provisioner import WorkspaceProvisioner


def _provisioner(**overrides):
    base = get_compute_settings()
    settings = dataclasses.replace(
        base,
        models_adapter_url=overrides.get("models_adapter_url", "http://models:8000"),
        models_internal_token=overrides.get("models_internal_token", "tok"),
        models_gateway_url=overrides.get(
            "models_gateway_url", "http://catalyst-models.catalyst.svc.cluster.local"),
    )
    return WorkspaceProvisioner(repository=object(), k8s=object(), settings=settings)


def test_model_env_has_all_five_vars():
    p = _provisioner()
    env = p._model_env("sk-abc")
    assert set(env) == {
        "CATALYST_MODELS_URL", "OPENAI_BASE_URL", "OPENAI_API_KEY",
        "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN"}
    assert env["OPENAI_BASE_URL"].endswith("/v1")
    assert env["OPENAI_API_KEY"] == "sk-abc" == env["ANTHROPIC_AUTH_TOKEN"]
    assert env["ANTHROPIC_BASE_URL"] == "http://catalyst-models.catalyst.svc.cluster.local"


def test_model_env_empty_when_no_key():
    assert _provisioner()._model_env("") == {}


def test_models_disabled_without_token():
    assert _provisioner(models_internal_token="")._models_enabled() is False


@pytest.mark.asyncio
async def test_mint_posts_and_returns_key_and_id():
    p = _provisioner()
    fake_resp = AsyncMock()
    fake_resp.raise_for_status = lambda: None
    fake_resp.json = lambda: {"key": "sk-live", "key_id": "kid-1"}
    with patch("httpx.AsyncClient") as C:
        client = C.return_value.__aenter__.return_value
        client.post = AsyncMock(return_value=fake_resp)
        key, kid = await p._mint_model_key(
            owner_id=uuid4(), owner_name="Al", slug="ws-1", workspace_id=uuid4())
    assert (key, kid) == ("sk-live", "kid-1")
    # correct endpoint + internal token header + instance key_type
    _, kwargs = client.post.call_args
    assert kwargs["headers"]["X-Internal-Token"] == "tok"
    assert kwargs["json"]["key_type"] == "instance"


@pytest.mark.asyncio
async def test_mint_failsoft_on_error():
    p = _provisioner()
    with patch("httpx.AsyncClient") as C:
        client = C.return_value.__aenter__.return_value
        client.post = AsyncMock(side_effect=RuntimeError("adapter down"))
        assert await p._mint_model_key(
            owner_id=uuid4(), owner_name="", slug="ws", workspace_id=uuid4()) == ("", None)


@pytest.mark.asyncio
async def test_mint_skipped_when_disabled():
    p = _provisioner(models_internal_token="")
    assert await p._mint_model_key(
        owner_id=uuid4(), owner_name="", slug="ws", workspace_id=uuid4()) == ("", None)


@pytest.mark.asyncio
async def test_revoke_calls_delete():
    p = _provisioner()
    fake_resp = AsyncMock()
    fake_resp.status_code = 204
    with patch("httpx.AsyncClient") as C:
        client = C.return_value.__aenter__.return_value
        client.delete = AsyncMock(return_value=fake_resp)
        await p._revoke_model_key("kid-9")
    assert client.delete.call_args[0][0].endswith("/keys/kid-9")


@pytest.mark.asyncio
async def test_revoke_noop_without_id():
    p = _provisioner()
    with patch("httpx.AsyncClient") as C:
        await p._revoke_model_key(None)
        C.assert_not_called()
