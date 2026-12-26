"""SSO configuration, read from the environment in one place (spec §4, §9)."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Mapping, Optional

logger = logging.getLogger(__name__)

DEFAULT_AUTHORITY = "https://login.microsoftonline.com"
DEFAULT_RETURN_HOSTS = ("catalyst.atom.splittingatom.io", "foundry.atom.splittingatom.io")
DEFAULT_UI_BASE_URL = "https://catalyst.atom.splittingatom.io"
DEFAULT_PUBLIC_API_URL = "https://catalyst-api.atom.splittingatom.io"

STATE_TTL_SECONDS = 600
EXCHANGE_CODE_TTL_SECONDS = 60
LINK_TOKEN_TTL_SECONDS = 600

_SLUG = re.compile(r"^[a-z][a-z0-9-]{1,39}$")


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class SecretProvider:
    """A provider defined by a Kubernetes Secret (``managed_by='secret'``).

    The client secret lives only in process memory, never in the database.
    """

    slug: str
    tenant_id: str
    client_id: str
    client_secret: str
    display_name: str

    def __repr__(self) -> str:  # never print the secret
        return f"SecretProvider(slug={self.slug!r}, client_id={self.client_id!r})"


@dataclass(frozen=True)
class SsoConfig:
    enabled: bool
    encryption_key: Optional[str]
    secret_providers: tuple[SecretProvider, ...]
    return_hosts: tuple[str, ...]
    ui_base_url: str
    public_api_url: str
    authority: str
    allow_test_http: bool

    def __repr__(self) -> str:  # keep the key out of logs
        return (f"SsoConfig(enabled={self.enabled}, authority={self.authority!r}, "
                f"secret_providers={[p.slug for p in self.secret_providers]})")

    @property
    def secure(self) -> bool:
        """Cookies are Secure/__Host- when the public API is served over https."""
        return self.public_api_url.lower().startswith("https://")

    @property
    def authority_is_default(self) -> bool:
        return self.authority == DEFAULT_AUTHORITY

    def redirect_uri(self, slug: str) -> str:
        return f"{self.public_api_url}/auth/sso/callback/{slug}"

    def secret_provider(self, slug: str) -> Optional[SecretProvider]:
        return next((p for p in self.secret_providers if p.slug == slug), None)


def _env_key(slug: str) -> str:
    return "SSO_" + slug.upper().replace("-", "_")


def _secret_providers(env: Mapping[str, str]) -> tuple[SecretProvider, ...]:
    raw = env.get("SSO_PROVIDERS_FROM_SECRET", "")
    providers = []
    for slug in (s.strip().lower() for s in raw.split(",")):
        if not slug:
            continue
        if not _SLUG.match(slug):
            logger.error("SSO_PROVIDERS_FROM_SECRET: invalid slug %r ignored", slug)
            continue
        prefix = _env_key(slug)
        tenant = env.get(f"{prefix}_TENANT_ID", "").strip()
        client_id = env.get(f"{prefix}_CLIENT_ID", "").strip()
        secret = env.get(f"{prefix}_CLIENT_SECRET", "")
        if not (tenant and client_id and secret):
            logger.error("SSO provider %s from secret is missing tenant/client id/secret; ignored", slug)
            continue
        providers.append(SecretProvider(
            slug=slug, tenant_id=tenant, client_id=client_id, client_secret=secret,
            display_name=env.get(f"{prefix}_DISPLAY_NAME", "").strip() or "Microsoft",
        ))
    return tuple(providers)


def load_sso_config(env: Optional[Mapping[str, str]] = None) -> SsoConfig:
    env = os.environ if env is None else env
    public_api = (env.get("SSO_PUBLIC_API_URL") or DEFAULT_PUBLIC_API_URL).rstrip("/")
    secure = public_api.lower().startswith("https://")
    hosts_raw = env.get("SSO_RETURN_HOSTS")
    hosts = tuple(h.strip().lower() for h in (hosts_raw.split(",") if hosts_raw else DEFAULT_RETURN_HOSTS)
                  if h.strip())
    if not secure and "localhost" not in hosts:
        hosts = hosts + ("localhost",)
    return SsoConfig(
        enabled=_flag(env, "SSO_ENABLED", True),
        encryption_key=(env.get("SSO_ENCRYPTION_KEY") or "").strip() or None,
        secret_providers=_secret_providers(env),
        return_hosts=hosts,
        ui_base_url=(env.get("SSO_UI_BASE_URL") or DEFAULT_UI_BASE_URL).rstrip("/"),
        public_api_url=public_api,
        authority=(env.get("SSO_ENTRA_AUTHORITY") or DEFAULT_AUTHORITY).rstrip("/"),
        allow_test_http=_flag(env, "SSO_ALLOWED_TEST_HTTP", False),
    )


@lru_cache(maxsize=1)
def get_sso_config() -> SsoConfig:
    return load_sso_config()


def reset_sso_config() -> None:
    """Drop the cached configuration (tests)."""
    get_sso_config.cache_clear()


def log_config_warnings(config: SsoConfig) -> None:
    """Loud start-up warnings for test-only overrides (mock IdP)."""
    if not config.authority_is_default:
        logger.warning("SSO_ENTRA_AUTHORITY is overridden (%s): test/mock IdP only", config.authority)
    if config.allow_test_http:
        logger.warning("SSO_ALLOWED_TEST_HTTP is ON: plain-http IdP endpoints accepted (mock IdP only)")
    if not config.enabled:
        logger.warning("SSO_ENABLED=false: single sign-on is switched off (kill switch)")
