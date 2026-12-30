"""API key generation and verification utilities for Catalyst AI Datalake."""

import secrets
from typing import Optional, Tuple

import bcrypt

from config.settings import get_auth_config

# Key prefixes for different key types
SERVICE_KEY_PREFIX = "sk_live_"
PERSONAL_KEY_PREFIX = "pk_live_"
# A Foundry application's key: reads its declared tables and nothing else (CAT-384).
APP_KEY_PREFIX = "ak_live_"


def generate_api_key(prefix: Optional[str] = None) -> Tuple[str, str, str]:
    """
    Generate a new API key.

    Args:
        prefix: Optional prefix override. If not provided, uses service key prefix.

    Returns:
        Tuple of (full_key, prefix, bcrypt_hash)
        - full_key: The complete API key to give to the user (e.g., "sk_live_abc123...")
        - prefix: The prefix portion for identification (e.g., "sk_live_abc123")
        - bcrypt_hash: The bcrypt hash of the full key for storage
    """
    config = get_auth_config()
    key_prefix = prefix or config.api_key_prefix

    # Generate a secure random key (32 bytes = 256 bits)
    random_part = secrets.token_urlsafe(32)

    # Full key: prefix + random part
    full_key = f"{key_prefix}{random_part}"

    # Prefix for identification (first 12 chars after the prefix)
    display_prefix = f"{key_prefix}{random_part[:12]}"

    # Hash the full key with bcrypt for storage
    key_hash = bcrypt.hashpw(full_key.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    return full_key, display_prefix, key_hash


def generate_personal_api_key() -> Tuple[str, str, str]:
    """
    Generate a new personal API key with pk_live_ prefix.

    Returns:
        Tuple of (full_key, prefix, bcrypt_hash)
    """
    return generate_api_key(prefix=PERSONAL_KEY_PREFIX)


def verify_api_key(key: str, stored_hash: str) -> bool:
    """
    Verify an API key against its stored hash.

    Args:
        key: The API key to verify
        stored_hash: The bcrypt hash stored in the database

    Returns:
        True if the key is valid, False otherwise
    """
    try:
        return bcrypt.checkpw(key.encode("utf-8"), stored_hash.encode("utf-8"))
    except Exception:
        return False


def extract_key_prefix(key: str) -> str:
    """
    Extract the prefix portion from an API key for lookup.

    The prefix is used to find the service account or user API key in the database
    before verifying the full key.

    Args:
        key: Full API key

    Returns:
        Prefix portion of the key
    """
    if key.startswith(APP_KEY_PREFIX):
        return key[:len(APP_KEY_PREFIX) + 12]

    # Check for personal key prefix first
    if key.startswith(PERSONAL_KEY_PREFIX):
        random_part = key[len(PERSONAL_KEY_PREFIX):]
        return f"{PERSONAL_KEY_PREFIX}{random_part[:12]}"

    # Check for service key prefix
    if key.startswith(SERVICE_KEY_PREFIX):
        random_part = key[len(SERVICE_KEY_PREFIX):]
        return f"{SERVICE_KEY_PREFIX}{random_part[:12]}"

    # Fall back to config prefix
    config = get_auth_config()
    base_prefix = config.api_key_prefix

    if key.startswith(base_prefix):
        random_part = key[len(base_prefix):]
        return f"{base_prefix}{random_part[:12]}"

    # If key doesn't match expected format, return first 20 chars
    return key[:20]


def is_valid_key_format(key: str) -> bool:
    """
    Check if an API key has a valid format.

    Supports both service keys (sk_live_) and personal keys (pk_live_).

    Args:
        key: API key to validate

    Returns:
        True if format is valid, False otherwise
    """
    # Check for personal key prefix
    if key.startswith(PERSONAL_KEY_PREFIX):
        min_length = len(PERSONAL_KEY_PREFIX) + 32
        return len(key) >= min_length

    # Check for service key prefix
    if key.startswith(SERVICE_KEY_PREFIX):
        min_length = len(SERVICE_KEY_PREFIX) + 32
        return len(key) >= min_length

    # Fall back to config prefix for backwards compatibility
    config = get_auth_config()
    if key.startswith(config.api_key_prefix):
        min_length = len(config.api_key_prefix) + 32
        return len(key) >= min_length

    return False


def is_personal_key(key: str) -> bool:
    """
    Check if an API key is a personal key (pk_live_ prefix).

    Args:
        key: API key to check

    Returns:
        True if personal key, False otherwise
    """
    return key.startswith(PERSONAL_KEY_PREFIX)


def is_app_key(key: str) -> bool:
    """Whether this is an application key (ak_live_ prefix)."""
    return key.startswith(APP_KEY_PREFIX)


def is_service_key(key: str) -> bool:
    """
    Check if an API key is a service account key (sk_live_ prefix).

    Args:
        key: API key to check

    Returns:
        True if service key, False otherwise
    """
    return key.startswith(SERVICE_KEY_PREFIX)


def mask_api_key(key: str) -> str:
    """
    Mask an API key for display, showing only prefix and last 4 chars.

    Args:
        key: Full API key

    Returns:
        Masked key like "sk_live_abc1...xyz9" or "pk_live_abc1...xyz9"
    """
    if len(key) <= 16:
        return key[:4] + "..." + key[-4:]

    # Determine prefix length based on key type
    if key.startswith(PERSONAL_KEY_PREFIX):
        prefix_len = len(PERSONAL_KEY_PREFIX) + 4
    elif key.startswith(SERVICE_KEY_PREFIX):
        prefix_len = len(SERVICE_KEY_PREFIX) + 4
    else:
        config = get_auth_config()
        prefix_len = len(config.api_key_prefix) + 4

    return key[:prefix_len] + "..." + key[-4:]
