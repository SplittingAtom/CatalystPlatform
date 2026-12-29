"""Tenant checks, returnTo allowlist, config parsing, sealing."""

import pytest
from cryptography.fernet import Fernet

from core.sso.config import load_sso_config
from core.sso.errors import SsoConfigError, browser_code
from core.sso.issuer import build_issuer, check_tenant_id
from core.sso.return_to import safe_return_to
from core.sso.sealing import Sealer, constant_time_equal, sealer_from_key, state_for_cookie

from .helpers import FERNET_KEY, TENANT, make_config


class TestTenant:
    def test_guid_accepted_and_lowercased(self):
        assert check_tenant_id(TENANT.upper()) == TENANT

    @pytest.mark.parametrize("value", ["common", "organizations", "consumers", "COMMON", " common "])
    def test_multi_tenant_refused(self, value):
        with pytest.raises(SsoConfigError) as exc:
            check_tenant_id(value)
        assert exc.value.code == "multi_tenant_issuer"

    @pytest.mark.parametrize("value", ["{tenantid}", "%7Btenantid%7D"])
    def test_placeholder_refused(self, value):
        with pytest.raises(SsoConfigError) as exc:
            check_tenant_id(value)
        assert exc.value.code == "multi_tenant_issuer"

    @pytest.mark.parametrize("value", ["contoso.onmicrosoft.com", "1234", "", None, 42,
                                       "11111111-2222-4333-8444-55555555555z"])
    def test_non_guid_refused(self, value):
        with pytest.raises(SsoConfigError) as exc:
            check_tenant_id(value)
        assert exc.value.code == "invalid_tenant"

    def test_issuer_is_built(self):
        assert build_issuer("https://login.microsoftonline.com/", TENANT.upper()) == \
            f"https://login.microsoftonline.com/{TENANT}/v2.0"


class TestReturnTo:
    config = make_config()

    @pytest.mark.parametrize("raw", [
        "//evil.example", "/\\evil.example", "https://evil.example/x", "http://catalyst.atom.splittingatom.io/",
        "javascript:alert(1)", "/%2f%2fevil", "/a\\b", "/a\nb", "https://user@catalyst.atom.splittingatom.io/",
        "https://catalyst.atom.splittingatom.io.evil.com/", "", None, "x" * 3000, "evil.example",
    ])
    def test_unsafe_becomes_root(self, raw):
        assert safe_return_to(raw, self.config) == "/"

    @pytest.mark.parametrize("raw", [
        "/", "/catalog?x=1#y", "https://catalyst.atom.splittingatom.io/query",
        "https://foundry.atom.splittingatom.io/projects/a",
    ])
    def test_safe_kept(self, raw):
        assert safe_return_to(raw, self.config) == raw

    def test_localhost_http_only_when_not_secure(self):
        insecure = make_config(SSO_PUBLIC_API_URL="http://localhost:8000")
        assert safe_return_to("http://localhost:3000/x", insecure) == "http://localhost:3000/x"
        assert safe_return_to("http://localhost:3000/x", self.config) == "/"


class TestConfig:
    def test_defaults(self):
        config = load_sso_config({})
        assert config.enabled and config.secure and config.authority_is_default
        assert config.encryption_key is None and config.secret_providers == ()
        assert config.redirect_uri("entra") == \
            "https://catalyst-api.atom.splittingatom.io/auth/sso/callback/entra"

    def test_kill_switch(self):
        assert load_sso_config({"SSO_ENABLED": "false"}).enabled is False

    def test_secret_provider_parsed_and_secret_hidden(self):
        config = make_config()
        [provider] = config.secret_providers
        assert provider.slug == "entra" and provider.display_name == "Microsoft"
        assert "s3cr3t" not in repr(provider) and FERNET_KEY not in repr(config)

    def test_incomplete_secret_provider_ignored(self):
        assert load_sso_config({"SSO_PROVIDERS_FROM_SECRET": "entra"}).secret_providers == ()


class TestSealing:
    def test_round_trip_and_tamper(self):
        sealer = Sealer(FERNET_KEY)
        token = sealer.seal({"a": 1})
        assert sealer.open(token, 60) == {"a": 1}
        assert sealer.open(token[:-2] + "AA", 60) is None
        assert Sealer(Fernet.generate_key().decode()).open(token) is None  # foreign key

    def test_missing_key_is_409(self):
        with pytest.raises(SsoConfigError) as exc:
            sealer_from_key(None)
        assert exc.value.code == "encryption_key_missing" and exc.value.status == 409

    def test_state_and_compare(self):
        assert state_for_cookie("a") != state_for_cookie("b")
        assert constant_time_equal("x", "x") and not constant_time_equal("x", None)


def test_browser_codes_hide_precise_reasons():
    assert browser_code("no_access") == "not_allowed"
    assert browser_code("link_required") == "not_allowed"
    assert browser_code("break_glass_account") == "not_allowed"
    assert browser_code("mfa_missing") == "mfa_missing"
    assert browser_code("something_else") == "provider_unavailable"
