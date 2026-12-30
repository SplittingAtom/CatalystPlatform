"""Administrator settings for sign-in through Catalyst, and the deployment's addresses.

Switches are feature flags and the two lifetimes are app_config rows, so the
existing configuration screens, history and audit apply to them:

* ``mcp_sign_in_enabled``              the off switch for the MCP servers (keys keep working)
* ``web_sign_in_enabled``              the off switch for web applications such as Hadron (CAT-369)
* ``mcp_dynamic_registration_enabled`` D3, off by default
* ``mcp_sign_in_refresh_days``         D6, 30: a connection unused this long ends
* ``mcp_sign_in_max_days``             D6, 90: a connection never outlives this

Everything fails closed: when the database cannot be read every switch reads
as off (``FEATURE_*`` environment fallback, default false).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Optional

from core.oauth.models import RESOURCE_MCP, RESOURCE_WEB

logger = logging.getLogger(__name__)

FLAG_ENABLED = "mcp_sign_in_enabled"
FLAG_WEB_ENABLED = "web_sign_in_enabled"
FLAG_DYNAMIC_REGISTRATION = "mcp_dynamic_registration_enabled"
KEY_REFRESH_DAYS = "mcp_sign_in_refresh_days"
KEY_MAX_DAYS = "mcp_sign_in_max_days"

ACCESS_TOKEN_TTL_SECONDS = 3600      # D6
CODE_TTL_SECONDS = 60
# D2: the internal token an MCP server calls Catalyst with. About five minutes.
INTERNAL_TOKEN_TTL_SECONDS = 300
PENDING_REQUEST_TTL_SECONDS = 600
DEFAULT_REFRESH_DAYS = 30
DEFAULT_MAX_DAYS = 90
MAX_DAYS_LIMIT = 365
SETTINGS_CACHE_SECONDS = 10.0
DAY = 86400

ALLOWED_HOSTS_ENV = "OAUTH_CLIENT_METADATA_ALLOWED_HOSTS"
TEST_INSECURE_ORIGINS_ENV = "OAUTH_TEST_INSECURE_CLIENT_ORIGINS"


@dataclass(frozen=True)
class OAuthSettings:
    enabled: bool                            # for the MCP servers
    dynamic_registration: bool
    refresh_days: int = DEFAULT_REFRESH_DAYS
    max_days: int = DEFAULT_MAX_DAYS
    access_ttl_seconds: int = ACCESS_TOKEN_TTL_SECONDS
    web_enabled: bool = False                # for web applications

    def allows(self, resource_kind: str) -> bool:
        """Whether sign-in is on for this kind of resource. An unknown kind is refused."""
        return {RESOURCE_MCP: self.enabled, RESOURCE_WEB: self.web_enabled}.get(resource_kind, False)

    @property
    def any_enabled(self) -> bool:
        return self.enabled or self.web_enabled

    @property
    def refresh_ttl_seconds(self) -> int:
        return self.refresh_days * DAY

    @property
    def grant_ttl_seconds(self) -> int:
        return self.max_days * DAY


def clamp_days(refresh_days: object, max_days: object) -> tuple[int, int]:
    """Valid lifetimes whatever is stored: 1 <= refresh <= max <= 365."""
    def as_int(value: object, default: int) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    maximum = min(max(as_int(max_days, DEFAULT_MAX_DAYS), 1), MAX_DAYS_LIMIT)
    refresh = min(max(as_int(refresh_days, DEFAULT_REFRESH_DAYS), 1), maximum)
    return refresh, maximum


def _read_config_value(key: str) -> object:
    from config.settings import get_hybrid_loader

    loader = get_hybrid_loader()
    if not (loader.is_db_available() and loader._repository):
        return None
    item = loader._repository.get(key)
    return item.config_value if item is not None else None


def read_settings() -> OAuthSettings:
    """Uncached read. Sign-in also needs authentication itself to be on."""
    from config.settings import is_auth_enabled, is_feature_enabled

    try:
        auth = bool(is_auth_enabled())
        enabled = auth and bool(is_feature_enabled(FLAG_ENABLED))
        web_enabled = auth and bool(is_feature_enabled(FLAG_WEB_ENABLED))
        dynamic = enabled and bool(is_feature_enabled(FLAG_DYNAMIC_REGISTRATION))
    except Exception as exc:
        logger.error("Sign-in switches unreadable, treating as off: %s", type(exc).__name__)
        return OAuthSettings(enabled=False, dynamic_registration=False)
    try:
        refresh, maximum = clamp_days(_read_config_value(KEY_REFRESH_DAYS), _read_config_value(KEY_MAX_DAYS))
    except Exception as exc:
        logger.warning("MCP sign-in lifetimes unreadable, using defaults: %s", type(exc).__name__)
        refresh, maximum = DEFAULT_REFRESH_DAYS, DEFAULT_MAX_DAYS
    return OAuthSettings(enabled=enabled, dynamic_registration=dynamic, refresh_days=refresh, max_days=maximum,
                         web_enabled=web_enabled)


class SettingsCache:
    """A few seconds of caching, so the token endpoint does not read four rows
    per request and a flipped switch still takes effect almost at once."""

    def __init__(self, reader: Callable[[], OAuthSettings] = read_settings,
                 ttl_seconds: float = SETTINGS_CACHE_SECONDS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._reader, self._ttl, self._clock = reader, ttl_seconds, clock
        self._lock = threading.Lock()
        self._value: Optional[tuple[float, OAuthSettings]] = None

    def get(self) -> OAuthSettings:
        now = self._clock()
        with self._lock:
            if self._value is not None and now - self._value[0] < self._ttl:
                return self._value[1]
        value = self._reader()
        with self._lock:
            self._value = (now, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._value = None


_cache = SettingsCache()


def get_settings() -> OAuthSettings:
    return _cache.get()


def clear_settings_cache() -> None:
    _cache.clear()


# -- deployment addresses and outbound policy (environment) ---------------------

@dataclass(frozen=True)
class Deployment:
    issuer: str                              # the API's public origin; no trailing slash
    ui_base_url: str
    allowed_hosts: tuple[str, ...]           # private-range exemptions for metadata documents
    test_insecure_origins: tuple[str, ...]   # test stacks only: http / loopback metadata documents

    @property
    def secure(self) -> bool:
        return self.issuer.lower().startswith("https://")


def load_deployment(env: Optional[Mapping[str, str]] = None) -> Deployment:
    """The issuer and console addresses are the ones Entra sign-in already uses
    (``SSO_PUBLIC_API_URL``, ``SSO_UI_BASE_URL``): one deployment, one answer."""
    from core.sso.config import load_sso_config

    env = os.environ if env is None else env
    sso = load_sso_config(env)

    def names(key: str) -> tuple[str, ...]:
        return tuple(p.strip().lower().rstrip("/") for p in env.get(key, "").split(",") if p.strip())

    return Deployment(issuer=sso.public_api_url, ui_base_url=sso.ui_base_url,
                      allowed_hosts=names(ALLOWED_HOSTS_ENV),
                      test_insecure_origins=names(TEST_INSECURE_ORIGINS_ENV))


def log_deployment_warnings(deployment: Deployment) -> None:
    if deployment.test_insecure_origins:
        logger.warning("%s is set (%d origin(s)): client metadata documents are fetched over plain http "
                       "or from loopback for them. Test stacks only.",
                       TEST_INSECURE_ORIGINS_ENV, len(deployment.test_insecure_origins))
