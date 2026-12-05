import os

from pydantic import BaseModel


class Settings(BaseModel):
    """BFF runtime configuration. All secrets arrive via environment."""

    forgejo_url: str = "http://forgejo-http.catalyst.svc.cluster.local:3000"
    forgejo_admin_token: str = ""
    # Basic-auth credential for the endpoints that reject token auth
    # (PAT minting — see spike/FINDINGS.md §3)
    forgejo_admin_user: str = ""
    forgejo_admin_password: str = ""
    # Read-only identity source (public.users) for the sync/reconcile job
    app_db_dsn: str = ""
    # Cookie carrying the GoTrue JWT for forward-auth (set by the Catalyst UI)
    auth_cookie_name: str = "catalyst_token"
    # Foundry session (BFF-issued refresh capability — see session_tokens.py)
    session_cookie_name: str = "foundry_session"
    session_ttl_seconds: int = 7 * 24 * 3600   # sliding: extended on refresh
    session_max_lifetime_seconds: int = 30 * 24 * 3600  # absolute cap per login
    access_ttl_seconds: int = 3600             # matches GOTRUE_JWT_EXP
    # Parent domain for the refreshed catalyst_token cookie (forward-auth on
    # sibling hosts reads it); empty = host-only (local dev).
    cookie_domain: str = "atom.splittingatom.io"
    cookie_secure: bool = True
    managed_pat_prefix: str = "catalyst-managed-"
    managed_pat_max_age_days: int = 30
    supabase_jwt_secret: str = ""
    forge_webhook_secret: str = ""
    valkey_url: str = "redis://valkey:6379/0"
    events_stream: str = "events:forge"
    events_maxlen: int = 10_000
    cache_max_entries: int = 1024
    raw_max_bytes: int = 5 * 1024 * 1024
    # Entra SSO kill switch, same env as the API (SSO_ENABLED=false): sessions
    # backed by an SSO session are refused at establish/refresh.
    sso_enabled: bool = True


def _dsn_from_parts() -> str:
    """Compose the identity DSN from the platform-standard APP_DB_* env."""
    host = os.getenv("APP_DB_HOST", "")
    if not host:
        return ""
    port = os.getenv("APP_DB_PORT", "5432")
    database = os.getenv("APP_DB_DATABASE", "supabase")
    user = os.getenv("APP_DB_USER", "supabase")
    password = os.getenv("APP_DB_PASSWORD", "")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def settings_from_env() -> Settings:
    settings = Settings(
        forgejo_url=os.getenv("FORGEJO_URL", Settings().forgejo_url),
        forgejo_admin_token=os.getenv("FORGEJO_ADMIN_TOKEN", ""),
        supabase_jwt_secret=os.getenv("SUPABASE_JWT_SECRET", ""),
        forge_webhook_secret=os.getenv("FORGE_WEBHOOK_SECRET", ""),
        valkey_url=os.getenv("VALKEY_URL", Settings().valkey_url),
        forgejo_admin_user=os.getenv("FORGEJO_ADMIN_USER", ""),
        forgejo_admin_password=os.getenv("FORGEJO_ADMIN_PASSWORD", ""),
        app_db_dsn=os.getenv("APP_DB_DSN", "") or _dsn_from_parts(),
        session_ttl_seconds=int(
            os.getenv("FOUNDRY_SESSION_TTL_SECONDS", Settings().session_ttl_seconds)),
        session_max_lifetime_seconds=int(
            os.getenv("FOUNDRY_SESSION_MAX_LIFETIME_SECONDS",
                      Settings().session_max_lifetime_seconds)),
        access_ttl_seconds=int(
            os.getenv("FOUNDRY_ACCESS_TTL_SECONDS", Settings().access_ttl_seconds)),
        cookie_domain=os.getenv("FOUNDRY_COOKIE_DOMAIN", Settings().cookie_domain),
        cookie_secure=os.getenv("FOUNDRY_COOKIE_SECURE", "true").lower() != "false",
        sso_enabled=os.getenv("SSO_ENABLED", "true").strip().lower() not in ("false", "0", "no", "off"),
    )
    missing = [
        name for name, value in (
            ("FORGEJO_ADMIN_TOKEN", settings.forgejo_admin_token),
            ("SUPABASE_JWT_SECRET", settings.supabase_jwt_secret),
        ) if not value
    ]
    if missing:
        raise RuntimeError(f"missing required environment variables: {', '.join(missing)}")
    return settings
