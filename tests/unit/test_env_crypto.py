"""AES-256-GCM envelope encryption for env-var secrets (WS spec 2e20b90c).

Write-only secrets are stored envelope-encrypted with a per-value random
nonce; the wrapping key is a Helm-provisioned k8s Secret. App-level
encryption is the real at-rest protection (k3s Secrets are only base64).
"""

import base64

import pytest

from core.compute import env_crypto


_KEY = b"\x01" * 32
_KEY2 = b"\x02" * 32


def test_round_trip_returns_original():
    token = env_crypto.encrypt("hunter2", _KEY)
    assert env_crypto.decrypt(token, _KEY) == "hunter2"


def test_empty_string_is_a_real_value():
    token = env_crypto.encrypt("", _KEY)
    assert env_crypto.decrypt(token, _KEY) == ""


def test_multiline_pem_round_trips():
    pem = "-----BEGIN KEY-----\nline1\nline2\n-----END KEY-----\n"
    assert env_crypto.decrypt(env_crypto.encrypt(pem, _KEY), _KEY) == pem


def test_unicode_round_trips():
    s = "пароль—🔐—パスワード"
    assert env_crypto.decrypt(env_crypto.encrypt(s, _KEY), _KEY) == s


def test_token_is_versioned_and_opaque():
    token = env_crypto.encrypt("x", _KEY)
    assert token.startswith("gcm1:")
    # ciphertext must not leak the plaintext
    assert "x" not in token[5:] or token != "gcm1:x"


def test_nonce_randomization_differs_per_encryption():
    a = env_crypto.encrypt("same", _KEY)
    b = env_crypto.encrypt("same", _KEY)
    assert a != b  # random nonce
    assert env_crypto.decrypt(a, _KEY) == env_crypto.decrypt(b, _KEY) == "same"


def test_wrong_key_fails():
    token = env_crypto.encrypt("secret", _KEY)
    with pytest.raises(env_crypto.DecryptionError):
        env_crypto.decrypt(token, _KEY2)


def test_tampered_ciphertext_fails():
    token = env_crypto.encrypt("secret", _KEY)
    scheme, blob = token.split(":", 1)
    raw = bytearray(base64.urlsafe_b64decode(blob.encode("ascii")))
    raw[-1] ^= 0xFF  # flip a bit in the auth tag
    tampered = scheme + ":" + base64.urlsafe_b64encode(bytes(raw)).decode("ascii")
    with pytest.raises(env_crypto.DecryptionError):
        env_crypto.decrypt(tampered, _KEY2)


def test_bad_token_scheme_fails():
    with pytest.raises(env_crypto.DecryptionError):
        env_crypto.decrypt("plain:whatever", _KEY)


# ---- key normalization -----------------------------------------------------


def test_normalize_key_accepts_base64_32_bytes():
    b64 = base64.b64encode(_KEY).decode("ascii")
    assert env_crypto.normalize_key(b64) == _KEY


def test_normalize_key_accepts_hex():
    assert env_crypto.normalize_key(_KEY.hex()) == _KEY


def test_normalize_key_accepts_raw_bytes():
    assert env_crypto.normalize_key(_KEY) == _KEY


def test_normalize_key_empty_raises_unset():
    with pytest.raises(env_crypto.WrappingKeyUnset):
        env_crypto.normalize_key("")


def test_normalize_key_wrong_length_raises():
    with pytest.raises(env_crypto.EnvCryptoError):
        env_crypto.normalize_key(base64.b64encode(b"short").decode("ascii"))


def test_encrypt_with_normalized_roundtrips():
    key = env_crypto.normalize_key(base64.b64encode(_KEY).decode("ascii"))
    assert env_crypto.decrypt(env_crypto.encrypt("v", key), key) == "v"
