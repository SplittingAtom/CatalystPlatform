"""CAT-196: provider-neutral identity value types and webhook verification."""

import dataclasses
import hashlib
import hmac

import pytest

from core.identity import (
    ExternalIdentity,
    OperationResult,
    SessionResult,
    TokenStatus,
    TokenValidation,
    WEBHOOK_SIGNATURE_HEADER,
    compute_hmac_signature,
    verify_hmac_signature,
)

SECRET = "whsec-test-secret"
BODY = b'{"user_id": "00000000-0000-0000-0000-000000000001"}'


def _sig(secret: str = SECRET, body: bytes = BODY) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class TestTokenValidation:
    def test_active_only_for_active_status(self):
        assert TokenValidation(status=TokenStatus.ACTIVE, subject="s").active is True
        assert TokenValidation.invalid().active is False
        assert TokenValidation.expired().active is False

    def test_inactive_results_carry_no_identity(self):
        for result in (TokenValidation.invalid(), TokenValidation.expired()):
            assert result.subject is None
            assert result.email is None
            assert result.expires_at is None
            assert dict(result.claims) == {}

    def test_expired_is_distinguishable_from_invalid(self):
        assert TokenValidation.expired().status is TokenStatus.EXPIRED
        assert TokenValidation.invalid().status is TokenStatus.INVALID

    def test_is_frozen_and_claims_are_read_only(self):
        result = TokenValidation(status=TokenStatus.ACTIVE, subject="s", claims={"sub": "s"})
        with pytest.raises(dataclasses.FrozenInstanceError):
            result.subject = "other"  # type: ignore[misc]
        with pytest.raises(TypeError):
            result.claims["sub"] = "other"  # type: ignore[index]

    def test_claims_are_copied_not_aliased(self):
        source = {"sub": "s"}
        result = TokenValidation(status=TokenStatus.ACTIVE, subject="s", claims=source)
        source["sub"] = "mutated"
        assert result.claims["sub"] == "s"

    def test_repr_never_contains_claims(self):
        result = TokenValidation(
            status=TokenStatus.ACTIVE, subject="s", claims={"secret_claim": "do-not-log"}
        )
        assert "do-not-log" not in repr(result)


class TestResultTypes:
    def test_session_result_ok_tracks_2xx(self):
        assert SessionResult(status_code=200, body={}).ok is True
        assert SessionResult(status_code=400, body={}).ok is False

    def test_session_result_repr_hides_body(self):
        result = SessionResult(status_code=200, body={"access_token": "tok-secret"})
        assert "tok-secret" not in repr(result)

    def test_session_body_is_read_only(self):
        result = SessionResult(status_code=200, body={"a": 1})
        with pytest.raises(TypeError):
            result.body["a"] = 2  # type: ignore[index]

    def test_operation_result_and_identity_are_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            OperationResult(ok=True).ok = False  # type: ignore[misc]
        with pytest.raises(dataclasses.FrozenInstanceError):
            ExternalIdentity("id", "e", None).email = "x"  # type: ignore[misc]


class TestHmacWebhookVerification:
    def test_valid_signature_accepted(self):
        assert verify_hmac_signature(SECRET, {WEBHOOK_SIGNATURE_HEADER: _sig()}, BODY) is True

    def test_header_lookup_is_case_insensitive_for_plain_dicts(self):
        assert verify_hmac_signature(SECRET, {"x-webhook-signature": _sig()}, BODY) is True

    def test_compute_matches_reference_hmac(self):
        assert compute_hmac_signature(SECRET, BODY) == _sig()

    def test_wrong_signature_rejected(self):
        assert verify_hmac_signature(SECRET, {WEBHOOK_SIGNATURE_HEADER: "0" * 64}, BODY) is False

    def test_signature_for_other_body_rejected(self):
        headers = {WEBHOOK_SIGNATURE_HEADER: _sig(body=b"{}")}
        assert verify_hmac_signature(SECRET, headers, BODY) is False

    def test_missing_header_rejected(self):
        assert verify_hmac_signature(SECRET, {}, BODY) is False

    @pytest.mark.parametrize("secret", [None, ""])
    def test_no_secret_fails_closed(self, secret):
        # Even a signature computed with an empty key must not pass.
        headers = {WEBHOOK_SIGNATURE_HEADER: hmac.new(b"", BODY, hashlib.sha256).hexdigest()}
        assert verify_hmac_signature(secret, headers, BODY) is False

    def test_non_ascii_signature_rejected_without_raising(self):
        assert verify_hmac_signature(SECRET, {WEBHOOK_SIGNATURE_HEADER: "é" * 64}, BODY) is False

    def test_non_bytes_body_rejected(self):
        assert verify_hmac_signature(SECRET, {WEBHOOK_SIGNATURE_HEADER: _sig()}, None) is False  # type: ignore[arg-type]

    def test_uses_timing_safe_comparison(self, monkeypatch):
        import core.identity.webhooks as webhooks

        seen = []
        real = hmac.compare_digest

        def spy(a, b):
            seen.append(True)
            return real(a, b)

        monkeypatch.setattr(webhooks.hmac, "compare_digest", spy)
        verify_hmac_signature(SECRET, {WEBHOOK_SIGNATURE_HEADER: _sig()}, BODY)
        assert seen, "signature comparison must go through hmac.compare_digest"
