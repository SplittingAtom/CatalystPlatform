"""API start-up: secret-managed providers and the kill-switch purge (spec §4, §9)."""

from __future__ import annotations

import logging
from typing import Any, Optional

from core.sso.config import SsoConfig, get_sso_config, log_config_warnings
from core.sso.errors import SsoConfigError
from core.sso.issuer import check_tenant_id
from core.sso.mapping import seed_default_mappings
from core.sso.sessions import purge_all_for_kill_switch

logger = logging.getLogger(__name__)


def upsert_secret_providers(store: Any, config: SsoConfig) -> int:
    """Upsert each Secret-defined provider (secret kept in memory only)."""
    count = 0
    for spec in config.secret_providers:
        try:
            tenant = check_tenant_id(spec.tenant_id)
        except SsoConfigError as exc:
            logger.error("SSO provider %s from secret refused: %s", spec.slug, exc.code)
            continue
        first = store.count_providers() == 0
        provider = store.upsert_secret_provider(slug=spec.slug, display_name=spec.display_name,
                                                tenant_id=tenant, client_id=spec.client_id)
        if first:
            seed_default_mappings(store, provider.id, None)
        count += 1
    return count


def _end_sso_only_connections() -> None:
    """With SSO switched off, people who can only sign in through SSO lose
    their MCP connections as well as their sessions (MCP sign-in spec 4.5).
    Its own guard: a failure here must not skip the provider upsert below."""
    try:
        from core.oauth.hooks import end_sso_only_connections_for_kill_switch

        end_sso_only_connections_for_kill_switch()
    except Exception as exc:
        logger.error("SSO kill switch: MCP connections could not be ended: %s", type(exc).__name__)


def run_startup(store: Optional[Any] = None, config: Optional[SsoConfig] = None) -> None:
    """Never raises: SSO trouble must not stop the API (password sign-in is break-glass)."""
    config = config or get_sso_config()
    log_config_warnings(config)
    try:
        if store is None:
            from config.settings import get_app_db_uri
            from core.sso.repository import SsoRepository

            uri = get_app_db_uri()
            if not uri:
                return
            store = SsoRepository(uri)
        if not config.enabled:
            purge_all_for_kill_switch(store)
            _end_sso_only_connections()
        upsert_secret_providers(store, config)
    except Exception as exc:
        logger.error("SSO start-up tasks failed: %s", type(exc).__name__)
