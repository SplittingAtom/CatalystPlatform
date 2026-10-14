"""CAT-196: config-selected identity provider factory and legacy adapter."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import core.identity.factory as factory
from core.identity import (
    IdentityProvider,
    TokenStatus,
    TokenValidation,
    UnknownIdentityProviderError,
    available_identity_providers,
    create_identity_provider,
    get_identity_provider,
    reset_identity_provider,
    set_identity_provider,
    validate_token_with,
)
from core.identity.supabase_provider import SupabaseIdentityProvider
from tests.unit.identity_fakes import FakeIdentityProvider


@pytest.fixture(autouse=True)
def _clean_provider():
    reset_identity_provider()
    yield
    reset_identity_provider()


def _config(name):
    return lambda: SimpleNamespace(identity_provider=name, webhook_secret="")


class TestFactory:
    def test_supabase_is_registered(self):
        assert "supabase" in available_identity_providers()

    def test_default_is_supabase(self, monkeypatch):
        monkeypatch.setattr(factory, "get_auth_config", _config("supabase"))
        assert isinstance(get_identity_provider(), SupabaseIdentityProvider)

    def test_config_name_is_normalised(self, monkeypatch):
        monkeypatch.setattr(factory, "get_auth_config", _config("  SupaBase "))
        assert isinstance(get_identity_provider(), SupabaseIdentityProvider)

    def test_unset_config_falls_back_to_default(self, monkeypatch):
        monkeypatch.setattr(factory, "get_auth_config", _config(""))
        assert isinstance(get_identity_provider(), SupabaseIdentityProvider)

    def test_unknown_provider_raises_clear_error(self, monkeypatch):
        monkeypatch.setattr(factory, "get_auth_config", _config("keycloak"))
        with pytest.raises(UnknownIdentityProviderError) as exc:
            get_identity_provider()
        message = str(exc.value)
        assert "keycloak" in message and "supabase" in message and "IDENTITY_PROVIDER" in message

    def test_create_identity_provider_by_name(self):
        assert isinstance(create_identity_provider("supabase"), SupabaseIdentityProvider)
        with pytest.raises(UnknownIdentityProviderError):
            create_identity_provider("nope")

    def test_provider_is_cached_per_process(self, monkeypatch):
        monkeypatch.setattr(factory, "get_auth_config", _config("supabase"))
        assert get_identity_provider() is get_identity_provider()

    def test_override_and_reset(self):
        fake = FakeIdentityProvider()
        set_identity_provider(fake)
        assert get_identity_provider() is fake
        reset_identity_provider()
        assert get_identity_provider() is not fake

    def test_override_rejects_non_providers(self):
        with pytest.raises(TypeError):
            set_identity_provider(object())  # type: ignore[arg-type]

    def test_settings_expose_identity_provider_default(self):
        from config.settings import AuthConfig

        assert AuthConfig().identity_provider == "supabase"


class TestValidateTokenWith:
    def test_delegates_to_identity_provider(self):
        fake = FakeIdentityProvider()
        account = fake.add_account("a@b.c", "pw")
        result = validate_token_with(fake, fake.token_for(account))
        assert result.active and result.subject == account.external_id

    def test_provider_exception_fails_closed(self):
        class Exploding(FakeIdentityProvider):
            def validate_token(self, token):
                raise RuntimeError("boom")

        assert validate_token_with(Exploding(), "t").status is TokenStatus.INVALID

    def test_provider_returning_wrong_type_fails_closed(self):
        class Wrong(FakeIdentityProvider):
            def validate_token(self, token):
                return {"sub": "x"}

        assert validate_token_with(Wrong(), "t").active is False

    def test_legacy_client_shape_is_adapted(self):
        legacy = SimpleNamespace(validate_token_sync=lambda t: {
            "sub": "abc", "email": "a@b.c", "exp": 99, "user_metadata": {"name": "A"}})
        result = validate_token_with(legacy, "t")
        assert isinstance(result, TokenValidation)
        assert result.active and result.subject == "abc" and result.email == "a@b.c"
        assert result.display_name == "A" and result.expires_at == 99

    @pytest.mark.parametrize("claims", [None, {}, "not-a-mapping"])
    def test_legacy_falsy_or_bad_claims_are_invalid(self, claims):
        legacy = SimpleNamespace(validate_token_sync=lambda t: claims)
        assert validate_token_with(legacy, "t").active is False

    def test_legacy_mock_object_is_adapted_not_treated_as_provider(self):
        mock = MagicMock()
        mock.validate_token_sync.return_value = {"sub": "abc"}
        assert validate_token_with(mock, "t").subject == "abc"

    def test_object_without_any_validator_fails_closed(self):
        assert validate_token_with(object(), "t").active is False

    def test_fake_is_an_identity_provider(self):
        assert isinstance(FakeIdentityProvider(), IdentityProvider)
