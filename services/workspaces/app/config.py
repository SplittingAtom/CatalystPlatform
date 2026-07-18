import os

from pydantic import BaseModel


class Settings(BaseModel):
    """BFF runtime configuration. All secrets arrive via environment."""

    forgejo_url: str = "http://forgejo-http.catalyst.svc.cluster.local:3000"
    forgejo_admin_token: str = ""
    supabase_jwt_secret: str = ""
    forge_webhook_secret: str = ""
    valkey_url: str = "redis://valkey:6379/0"
    events_stream: str = "events:forge"
    events_maxlen: int = 10_000
    cache_max_entries: int = 1024
    raw_max_bytes: int = 5 * 1024 * 1024


def settings_from_env() -> Settings:
    settings = Settings(
        forgejo_url=os.getenv("FORGEJO_URL", Settings().forgejo_url),
        forgejo_admin_token=os.getenv("FORGEJO_ADMIN_TOKEN", ""),
        supabase_jwt_secret=os.getenv("SUPABASE_JWT_SECRET", ""),
        forge_webhook_secret=os.getenv("FORGE_WEBHOOK_SECRET", ""),
        valkey_url=os.getenv("VALKEY_URL", Settings().valkey_url),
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
