"""Workspace SSH key helpers — parse, fingerprint, authorized_keys assembly.

Fixture keys were generated with ``ssh-keygen``; the expected fingerprints
are the exact ``ssh-keygen -lf`` outputs, so ``fingerprint_sha256`` is pinned
to OpenSSH's display format.
"""

import pytest

from core.compute.ssh_keys import (
    build_authorized_keys,
    fingerprint_sha256,
    parse_public_key,
)

ED25519 = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINYt4F0YjdXx74tch4gp9wTmQC1bYo"
           "rsTT63Wtz7gPYg fixture@ed25519")
ED25519_FP = "SHA256:I3W8+b216SjUbEa+CSGnAoiUOL8wF7qkoW3pPkoa/zA"

RSA = ("ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQDd5cAf0yDyC1s3ZPNfBkOO4ilv7NEpDO"
       "yYluz1cBZvzrk4O4RDHovaz4nNpkQJdjW/piBUQmFcmv7U6YPsRhCUza6W+12P0V63OO77"
       "jv/jZ851m/Uf/7/9T+SGvp+eaz6hJrUukjNQ0AElhHV257D5Y5LvIh3+13ykumAJMNOAZn"
       "TFvYgVENdT9zo1/Vd875scS4j66Sja5C5ztDvgpZJuSAho8Vf9rqe7nrREeeWU8hRM2Ype"
       "ZCJRe93QE8lpTvbrgSnafgUvsf8KuJN3XcOKf51syb+IpJ5MBReBDA5NAiqVuuCKxaXTjm"
       "vJ8yCe1+KtXsr6tRRWYo7vcj0eESZbPyzolFWIUwr7mQhMYiak9iknPK8AtLYQ4gJhhY+C"
       "nHwkVtHMwvhfLXAkpsCSK83FHfgAYMQnf5iL6kAAE2fTEtetfeunehf3ai0tptAm5xpnhA"
       "dinpFOvJ5xWgdvn7r36y608MGM6NCpe4V1c2akw/Wyb+1oLkZRiIngVwbVPG0= fixture@rsa")
RSA_FP = "SHA256:OO3OP8tV4vIAJlHSS03a0EuQCZdZk9uDgruzpSe3Rb0"

ECDSA = ("ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYA"
         "AABBBCJiQG9Bcst5KwSF4tuqt+/UMX7MpLhIu7E4rtladCdMfLEdAVUEe5ZE382/BBaI"
         "WTia1DLOxP7DOh1LimFSccM= fixture@ecdsa")
ECDSA_FP = "SHA256:nxxFMvDYLNsknxAjkE516rtIAXqMzpliVbp7eSlM508"


class TestParse:
    @pytest.mark.parametrize("raw,key_type,comment", [
        (ED25519, "ssh-ed25519", "fixture@ed25519"),
        (RSA, "ssh-rsa", "fixture@rsa"),
        (ECDSA, "ecdsa-sha2-nistp256", "fixture@ecdsa"),
    ])
    def test_valid_keys_parse(self, raw, key_type, comment):
        parsed = parse_public_key(raw)
        assert parsed.key_type == key_type
        assert parsed.comment == comment
        assert parsed.normalized == raw

    def test_whitespace_is_stripped_and_comment_optional(self):
        no_comment = " ".join(ED25519.split()[:2])
        parsed = parse_public_key(f"  {no_comment}  ")
        assert parsed.comment == ""
        assert parsed.normalized == no_comment

    def test_rejects_dss(self):
        with pytest.raises(ValueError, match="unsupported key type"):
            parse_public_key("ssh-dss AAAAB3NzaC1kc3M= x")

    def test_rejects_garbage(self):
        with pytest.raises(ValueError):
            parse_public_key("this is not a key")

    def test_rejects_bad_base64(self):
        with pytest.raises(ValueError, match="base64"):
            parse_public_key("ssh-ed25519 not!!valid@@base64")

    def test_rejects_type_blob_mismatch(self):
        # ed25519 blob declared as ssh-rsa: the embedded algorithm must match.
        blob = ED25519.split()[1]
        with pytest.raises(ValueError, match="does not match"):
            parse_public_key(f"ssh-rsa {blob}")

    def test_rejects_multiline_input(self):
        with pytest.raises(ValueError, match="single non-empty line"):
            parse_public_key(f"{ED25519}\n{ED25519}")

    def test_rejects_empty(self):
        with pytest.raises(ValueError):
            parse_public_key("   ")

    def test_rejects_private_key_material(self):
        with pytest.raises(ValueError):
            parse_public_key("-----BEGIN OPENSSH PRIVATE KEY-----")

    def test_rejects_options_prefix(self):
        # authorized_keys options (command=, from=) are an injection surface;
        # the plain "type blob comment" form is the only accepted shape.
        with pytest.raises(ValueError, match="unsupported key type"):
            parse_public_key(f'command="rm -rf /" {ED25519}')


class TestFingerprint:
    @pytest.mark.parametrize("raw,expected", [
        (ED25519, ED25519_FP), (RSA, RSA_FP), (ECDSA, ECDSA_FP),
    ])
    def test_matches_ssh_keygen(self, raw, expected):
        parsed = parse_public_key(raw)
        assert fingerprint_sha256(parsed.blob) == expected


class TestBuildAuthorizedKeys:
    def test_empty_list_revokes(self):
        assert build_authorized_keys([]) == ""

    def test_blank_entries_dropped(self):
        assert build_authorized_keys(["", "  "]) == ""

    def test_joined_with_trailing_newline(self):
        out = build_authorized_keys([ED25519, ECDSA])
        assert out == f"{ED25519}\n{ECDSA}\n"
