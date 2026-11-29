"""Connector-token encryption for scheduled ingestion (spec §3.2, D9).

One key for everything: ``STORAGE_ENCRYPTION_KEY`` (AES-GCM via
core/compute/env_crypto). Ciphertext carries a ``v1:`` version prefix — the
escape hatch for future rotation or a dedicated key (re-encrypt migration,
not a guess). The same envelope is generic: any config value can be stored
as ``{"__enc__": "v1:..."}`` (dlt credentials in Phase 6 reuse this).
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from core.compute.env_crypto import DecryptionError, decrypt, encrypt, normalize_key

logger = logging.getLogger(__name__)

ENC_VERSION_PREFIX = "v1:"
MASK = "***"
# Config keys whose values are secrets (masked in API responses)
SECRET_CONFIG_KEYS = ("app_token", "app_token_enc")
# Config keys holding a name -> value map where every value is a secret
# (source-API request headers, typically ``Authorization: Bearer ...``)
SECRET_MAP_KEYS = ("headers",)


def get_ingestion_key() -> Optional[bytes]:
    """The normalized STORAGE_ENCRYPTION_KEY, or None when unset."""
    raw = os.environ.get("STORAGE_ENCRYPTION_KEY")
    if not raw or not raw.strip():
        return None
    return normalize_key(raw)


def is_encrypted(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(ENC_VERSION_PREFIX)


def encrypt_token(plaintext: str) -> str:
    """Encrypt a connector token; falls back to plaintext with a loud
    warning when no key is configured (matching the storage-credential
    behavior — startup separately fails if encrypted tokens exist without
    the key)."""
    key = get_ingestion_key()
    if key is None:
        logger.warning(
            "STORAGE_ENCRYPTION_KEY not set — connector token stored in "
            "PLAINTEXT. Configure the key to encrypt at rest."
        )
        return plaintext
    return f"{ENC_VERSION_PREFIX}{encrypt(plaintext, key)}"


def decrypt_token(value: str) -> str:
    """Decrypt a ``v1:``-prefixed token; plaintext passes through with a
    deprecation warning (transition support — one release only)."""
    if not is_encrypted(value):
        logger.warning(
            "Connector token is stored in plaintext — run "
            "scripts/encrypt_connector_tokens.py to encrypt it "
            "(plaintext support is transitional)."
        )
        return value
    key = get_ingestion_key()
    if key is None:
        raise DecryptionError(
            "Encrypted connector token present but STORAGE_ENCRYPTION_KEY "
            "is not configured"
        )
    return decrypt(value[len(ENC_VERSION_PREFIX):], key)


def resolve_app_token(config: dict) -> Optional[str]:
    """The effective connector token from a job config.

    Prefers app_token_enc (ciphertext); accepts legacy plaintext app_token
    with a warning during the transition.
    """
    enc = config.get("app_token_enc")
    if enc:
        return decrypt_token(enc)
    plain = config.get("app_token")
    if plain:
        logger.warning(
            "Job config carries a PLAINTEXT app_token — run "
            "scripts/encrypt_connector_tokens.py (transitional support)."
        )
        return plain
    return None


def encrypt_config_tokens(config: Optional[dict]) -> Optional[dict]:
    """A copy of a job config with plaintext app_token moved to
    app_token_enc — applied wherever configs persist, so plaintext never
    reaches the database regardless of the entry point."""
    if not config:
        return config
    updated = dict(config)
    if updated.get("app_token"):
        updated.pop("app_token")
        updated["app_token_enc"] = encrypt_token(config["app_token"])
    for key in SECRET_MAP_KEYS:
        if isinstance(updated.get(key), dict):
            updated[key] = {
                name: _wrap_if_plain(value) for name, value in updated[key].items()
            }
    return updated


def _wrap_if_plain(value: Any) -> Any:
    if isinstance(value, str) and value:
        return wrap_secret(value)
    return value


def resolve_headers(config: Optional[dict]) -> dict:
    """The effective request headers of a job config, envelopes decrypted.

    Legacy plaintext values pass through (existing rows keep working until
    the re-encrypt follow-up runs)."""
    headers = (config or {}).get("headers") or {}
    resolved = {}
    for name, value in headers.items():
        if isinstance(value, dict) and "__enc__" in value:
            resolved[name] = decrypt_token(value["__enc__"])
        else:
            resolved[name] = value
    return resolved


def merge_masked_secrets(new_config: Optional[dict], existing: Optional[dict]) -> Optional[dict]:
    """Replace ``***`` placeholders a client echoed back (it only ever sees
    masked configs) with the stored value, so an edit never overwrites a
    secret with the mask."""
    if not new_config or not existing:
        return new_config
    merged = dict(new_config)
    for key in SECRET_MAP_KEYS:
        incoming, stored = merged.get(key), existing.get(key)
        if isinstance(incoming, dict) and isinstance(stored, dict):
            merged[key] = {
                name: stored.get(name, value) if value == MASK else value
                for name, value in incoming.items()
            }
    return merged


def mask_job_config(config: Optional[dict]) -> Optional[dict]:
    """A copy of a job config safe for API responses: every secret value
    (token fields and ``{"__enc__": ...}`` envelopes) becomes ``***`` —
    ciphertext is never returned either."""
    if not config:
        return config
    masked = {}
    for key, value in config.items():
        if key in SECRET_CONFIG_KEYS and value:
            masked[key] = MASK
        elif key in SECRET_MAP_KEYS and isinstance(value, dict):
            masked[key] = {name: MASK for name in value}
        elif isinstance(value, dict) and "__enc__" in value:
            masked[key] = MASK
        elif isinstance(value, dict):
            masked[key] = mask_job_config(value)
        else:
            masked[key] = value
    return masked


def wrap_secret(plaintext: str) -> dict:
    """Generic envelope for secret config values: {"__enc__": "v1:..."}."""
    return {"__enc__": encrypt_token(plaintext)}


def resolve_secrets(config: dict) -> dict:
    """A copy of config with every {"__enc__": ...} envelope decrypted."""
    resolved = {}
    for key, value in config.items():
        if isinstance(value, dict) and "__enc__" in value:
            resolved[key] = decrypt_token(value["__enc__"])
        elif isinstance(value, dict):
            resolved[key] = resolve_secrets(value)
        else:
            resolved[key] = value
    return resolved


def verify_startup_key_presence(conn_string: Optional[str]) -> None:
    """Fail startup when encrypted tokens exist but no key is configured.

    A missing key with ciphertext in the DB means every scheduled connector
    run would fail at decrypt time — surfacing it at boot is kinder. DB
    errors are swallowed (never block boot on a DB hiccup).
    """
    if get_ingestion_key() is not None or not conn_string:
        return
    try:
        import psycopg2

        conn = psycopg2.connect(conn_string)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT count(*) FROM scheduled_jobs
                    WHERE config->>'app_token_enc' IS NOT NULL
                       OR config::text LIKE '%"__enc__"%'
                    """
                )
                encrypted_count = cur.fetchone()[0]
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Startup token-key check skipped (DB error): %s", exc)
        return
    if encrypted_count:
        raise RuntimeError(
            f"{encrypted_count} scheduled job(s) hold encrypted connector "
            "tokens but STORAGE_ENCRYPTION_KEY is not configured — refusing "
            "to start (their runs would all fail at decrypt time). "
            "Restore the key or re-provision the tokens."
        )
