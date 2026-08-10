"""SSH public-key parsing, validation, and authorized_keys assembly.

Pure helpers (stdlib only) backing the workspace SSH-access feature. Keys are
validated server-side before storage: the base64 blob must decode and its
embedded algorithm name (first length-prefixed field of the OpenSSH wire
format) must match the declared type prefix, so a pasted private key or
garbage line can never reach an authorized_keys file.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import struct
from dataclasses import dataclass

# Key types accepted for workspace SSH. ssh-dss is deliberately absent
# (disabled by default in modern OpenSSH).
ALLOWED_KEY_TYPES = frozenset({
    "ssh-ed25519",
    "ssh-rsa",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
})

MAX_KEY_LENGTH = 16 * 1024


@dataclass(frozen=True)
class ParsedKey:
    """A validated public key, normalized to "type blob comment"."""

    key_type: str
    blob: bytes
    comment: str

    @property
    def normalized(self) -> str:
        b64 = base64.b64encode(self.blob).decode("ascii")
        if self.comment:
            return f"{self.key_type} {b64} {self.comment}"
        return f"{self.key_type} {b64}"


def parse_public_key(raw: str) -> ParsedKey:
    """Parse one OpenSSH public-key line; raise ValueError if invalid.

    Accepts the plain "type blob [comment]" form. Lines carrying
    authorized_keys options (``command=...``, ``from=...``) are rejected —
    options are an injection surface and the platform writes the file.
    """
    if not isinstance(raw, str):
        raise ValueError("public key must be a string")
    line = raw.strip()
    if not line or "\n" in line or "\r" in line:
        raise ValueError("public key must be a single non-empty line")
    if len(line) > MAX_KEY_LENGTH:
        raise ValueError("public key is too long")

    parts = line.split(None, 2)
    if parts[0] not in ALLOWED_KEY_TYPES:
        raise ValueError(
            "unsupported key type (accepted: "
            + ", ".join(sorted(ALLOWED_KEY_TYPES)) + ")"
        )
    if len(parts) < 2:
        raise ValueError("public key is missing its base64 data")

    key_type, b64 = parts[0], parts[1]
    comment = parts[2].strip() if len(parts) == 3 else ""

    try:
        blob = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("public key data is not valid base64") from exc

    if _embedded_algorithm(blob) != key_type:
        raise ValueError("public key data does not match its declared type")

    return ParsedKey(key_type=key_type, blob=blob, comment=comment)


def _embedded_algorithm(blob: bytes) -> str:
    """Return the algorithm name embedded in an OpenSSH key blob.

    Wire format starts with a 4-byte big-endian length followed by the
    algorithm string (RFC 4253 §6.6).
    """
    if len(blob) < 4:
        raise ValueError("public key data is truncated")
    (name_len,) = struct.unpack(">I", blob[:4])
    if name_len <= 0 or name_len > 64 or len(blob) < 4 + name_len:
        raise ValueError("public key data is malformed")
    try:
        return blob[4:4 + name_len].decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("public key data is malformed") from exc


def fingerprint_sha256(blob: bytes) -> str:
    """SHA256 fingerprint in OpenSSH display form (``ssh-keygen -lf``)."""
    digest = hashlib.sha256(blob).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def build_authorized_keys(public_keys: list[str]) -> str:
    """Assemble authorized_keys content; empty list -> "" (revokes access)."""
    lines = [k.strip() for k in public_keys if k and k.strip()]
    if not lines:
        return ""
    return "\n".join(lines) + "\n"
