"""AES-256-GCM envelope encryption for compute env-var secrets.

Per-value random-nonce AES-256-GCM. The wrapping key is provisioned via a
Helm-managed k8s Secret (see deploy/catalyst) and delivered to the compute
service as ``COMPUTE_ENV_WRAPPING_KEY``. App-level encryption is the real
at-rest protection — k3s Secrets are only base64 on a single node, so the
ciphertext, not the k8s Secret, is what protects secret material at rest.

Ciphertext token format (versioned, self-describing so we can rotate the
scheme later):

    gcm1:<base64url(nonce(12) || ciphertext+tag)>

Secret plaintext is reconstructed ONLY inside the compute service at
spin-up; it is never returned by any API.
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_SCHEME = "gcm1"
_NONCE_BYTES = 12
_KEY_BYTES = 32  # AES-256


class EnvCryptoError(Exception):
    """Base class for env-var crypto failures."""


class WrappingKeyUnset(EnvCryptoError):
    """Raised when no wrapping key is configured (secret storage disabled)."""


class DecryptionError(EnvCryptoError):
    """Raised when a token cannot be decrypted (wrong key / tampering / bad
    format). Never leaks why beyond the category."""


def normalize_key(raw: "str | bytes") -> bytes:
    """Coerce a configured wrapping key into 32 raw bytes.

    Accepts raw 32 bytes, base64 (standard or urlsafe), or hex. Raises
    :class:`WrappingKeyUnset` when empty and :class:`EnvCryptoError` when the
    decoded key is not exactly 256 bits.
    """
    if raw is None:
        raise WrappingKeyUnset("no wrapping key configured")

    if isinstance(raw, (bytes, bytearray)):
        key = bytes(raw)
    else:
        text = raw.strip()
        if not text:
            raise WrappingKeyUnset("no wrapping key configured")
        key = _decode_text_key(text)

    if len(key) != _KEY_BYTES:
        raise EnvCryptoError(
            f"wrapping key must be {_KEY_BYTES} bytes (got {len(key)})"
        )
    return key


def _decode_text_key(text: str) -> bytes:
    """Best-effort decode of a text-encoded key (base64 / hex / raw)."""
    # Hex first (unambiguous length + charset for a 32-byte key).
    if len(text) == _KEY_BYTES * 2:
        try:
            return bytes.fromhex(text)
        except ValueError:
            pass
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            decoded = decoder(_pad_b64(text))
            if len(decoded) == _KEY_BYTES:
                return decoded
        except (binascii.Error, ValueError):
            continue
    # Fall back to raw UTF-8 bytes (e.g. a 32-char passphrase).
    return text.encode("utf-8")


def _pad_b64(text: str) -> str:
    return text + "=" * (-len(text) % 4)


def encrypt(plaintext: str, key: bytes) -> str:
    """Encrypt ``plaintext`` under ``key`` and return a self-describing
    token. A fresh random nonce is used for every call."""
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    blob = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_SCHEME}:{blob}"


def decrypt(token: str, key: bytes) -> str:
    """Inverse of :func:`encrypt`. Raises :class:`DecryptionError` on any
    failure (bad scheme, wrong key, tampering)."""
    if not token or ":" not in token:
        raise DecryptionError("malformed token")
    scheme, blob = token.split(":", 1)
    if scheme != _SCHEME:
        raise DecryptionError(f"unsupported token scheme: {scheme!r}")
    try:
        raw = base64.urlsafe_b64decode(blob.encode("ascii"))
    except (binascii.Error, ValueError) as e:
        raise DecryptionError("undecodable token") from e
    if len(raw) < _NONCE_BYTES + 1:
        raise DecryptionError("truncated token")
    nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8")
    except (InvalidTag, ValueError) as e:
        raise DecryptionError("decryption failed") from e
