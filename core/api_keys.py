"""API key generation and verification utilities for Catalyst Data Platform."""

import hashlib
import secrets
from typing import Optional, Tuple

import bcrypt

from config.settings import get_auth_config


def generate_api_key(prefix: Optional[str] = None) -> Tuple[str, str, str]:
    """
    Generate a new API key.

    Returns:
        Tuple of (full_key, prefix, bcrypt_hash)
        - full_key: The complete API key to give to the user (e.g., "sk_live_abc123...")
        - prefix: The prefix portion for identification (e.g., "sk_live_abc123")
        - bcrypt_hash: The bcrypt hash of the full key for storage
    """
    config = get_auth_config()
    key_prefix = prefix or config.api_key_prefix

    # Generate a secure random key (32 bytes = 256 bits)
    random_bytes = secrets.token_bytes(32)
    random_part = secrets.token_urlsafe(32)

    # Full key: prefix + random part
    full_key = f"{key_prefix}{random_part}"

    # Prefix for identification (first 20 chars after the prefix)
    display_prefix = f"{key_prefix}{random_part[:12]}"

    # Hash the full key with bcrypt for storage
    key_hash = bcrypt.hashpw(full_key.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    return full_key, display_prefix, key_hash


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

    The prefix is used to find the service account in the database
    before verifying the full key.

    Args:
        key: Full API key

    Returns:
        Prefix portion of the key
    """
    config = get_auth_config()
    base_prefix = config.api_key_prefix

    # Find where the random part starts
    if key.startswith(base_prefix):
        random_part = key[len(base_prefix):]
        return f"{base_prefix}{random_part[:12]}"

    # If key doesn't match expected format, return first 20 chars
    return key[:20]


def is_valid_key_format(key: str) -> bool:
    """
    Check if an API key has a valid format.

    Args:
        key: API key to validate

    Returns:
        True if format is valid, False otherwise
    """
    config = get_auth_config()

    # Must start with expected prefix
    if not key.startswith(config.api_key_prefix):
        return False

    # Must have sufficient length (prefix + at least 32 random chars)
    min_length = len(config.api_key_prefix) + 32
    if len(key) < min_length:
        return False

    return True


def mask_api_key(key: str) -> str:
    """
    Mask an API key for display, showing only prefix and last 4 chars.

    Args:
        key: Full API key

    Returns:
        Masked key like "sk_live_abc1...xyz9"
    """
    if len(key) <= 16:
        return key[:4] + "..." + key[-4:]

    config = get_auth_config()
    prefix_len = len(config.api_key_prefix) + 4
    return key[:prefix_len] + "..." + key[-4:]
