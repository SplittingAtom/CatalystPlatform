"""CAT-287: STS credential minting, settings and per-scope cache."""

import json

import pytest

from core.sts_credentials import (
    DEFAULT_DURATION_SECONDS,
    FLIGHT_RENEWAL_MARGIN_SECONDS,
    MIN_EFFECTIVE_DURATION_SECONDS,
    StsCredentials,
    StsCredentialVendor,
    StsSettings,
    StsUnavailable,
)
from core.sts_session_policy import AccessMode, table_scope

LOC = "s3://catalyst/warehouse/mlb/batting"
ENDPOINT = "http://minio:9000"
SA_ID = "a947cfa9-dc92-4148-9de4-89c8dcabbe61"
SA_ID2 = "11111111-2222-3333-4444-555555555555"


class FakeSts:
    """Records assume_role calls; returns credentials expiring at now + duration."""

    def __init__(self, clock, error=None):
        self.clock = clock
        self.error = error
        self.calls = []

    def assume_role(self, *, endpoint, region, access_key, secret_key, policy_json, duration_seconds):
        self.calls.append(dict(endpoint=endpoint, region=region, access_key=access_key,
                               policy=json.loads(policy_json), duration=duration_seconds))
        if self.error:
            raise self.error
        n = len(self.calls)
        return StsCredentials(
            access_key_id=f"AK{n}", secret_access_key=f"SK{n}", session_token=f"TOK{n}",
            expires_at_ms=int((self.clock() + duration_seconds) * 1000),
        )


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _settings(**over):
    base = dict(enabled=True, access_key="sts-user", secret_key="sts-secret",
                endpoint=None, region="us-east-1", duration_seconds=3600,
                static_service_account_ids=frozenset())
    base.update(over)
    return StsSettings(**base)


def _vendor(settings=None, error=None, max_entries=1024):
    clock = Clock()
    fake = FakeSts(clock, error=error)
    vendor = StsCredentialVendor(settings or _settings(), fake, clock=clock, max_entries=max_entries)
    return vendor, fake, clock


def _mint(vendor, loc=LOC, mode=AccessMode.READ, endpoint=ENDPOINT):
    return vendor.credentials_for(endpoint=endpoint, region="us-east-1",
                                  scope=table_scope(loc), mode=mode)


class TestSettings:
    def test_default_off(self):
        assert StsSettings.from_env({}).enabled is False

    def test_enabled_parsing(self):
        s = StsSettings.from_env({
            "ICEBERG_STS_ENABLED": "true", "ICEBERG_STS_ACCESS_KEY": "a",
            "ICEBERG_STS_SECRET_KEY": "b", "ICEBERG_STS_DURATION_SECONDS": "1800",
            "ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS": f"{SA_ID.upper()}, {SA_ID2} ,",
            "ICEBERG_STS_ENDPOINT": "http://minio:9000/",
        })
        assert s.enabled and s.duration_seconds == 1800
        assert s.static_service_account_ids == frozenset({SA_ID, SA_ID2})
        assert s.endpoint == "http://minio:9000"

    def test_exemption_ignores_display_names(self):
        """L3: names are user_management-editable; only account ids exempt."""
        s = StsSettings.from_env({
            "ICEBERG_STS_STATIC_SERVICE_ACCOUNTS": "flight-rust-catalog",
            "ICEBERG_STS_STATIC_SERVICE_ACCOUNT_IDS": "flight-rust-catalog,not-a-uuid",
        })
        assert s.static_service_account_ids == frozenset()

    @pytest.mark.parametrize("raw", ["abc", "100", "999999", "-5", ""])
    def test_bad_duration_falls_back_to_default(self, raw):
        s = StsSettings.from_env({"ICEBERG_STS_DURATION_SECONDS": raw})
        assert s.duration_seconds == DEFAULT_DURATION_SECONDS

    @pytest.mark.parametrize("raw", ["900", "1200", "1799"])
    def test_short_duration_raised_to_minimum(self, raw):
        """L4: below 30 min, flight's 10 min renewal window could see stale creds."""
        s = StsSettings.from_env({"ICEBERG_STS_DURATION_SECONDS": raw})
        assert s.duration_seconds == MIN_EFFECTIVE_DURATION_SECONDS == 1800

    def test_repr_hides_secret(self):
        assert "sts-secret" not in repr(_settings())

    def test_credentials_repr_hides_secrets(self):
        c = StsCredentials("AK", "SECRETVALUE", "TOKENVALUE", 1)
        assert "SECRETVALUE" not in repr(c) and "TOKENVALUE" not in repr(c)


class TestMinting:
    def test_mints_with_scoped_policy_and_signer(self):
        vendor, fake, _ = _vendor()
        creds = _mint(vendor)
        assert creds.session_token == "TOK1"
        call = fake.calls[0]
        assert call["access_key"] == "sts-user" and call["endpoint"] == ENDPOINT
        assert call["duration"] == 3600
        assert call["policy"]["Statement"][0]["Resource"] == [
            "arn:aws:s3:::catalyst/warehouse/mlb/batting/*"]

    def test_write_mode_policy_has_put(self):
        vendor, fake, _ = _vendor()
        _mint(vendor, mode=AccessMode.WRITE)
        actions = {a for st in fake.calls[0]["policy"]["Statement"] for a in st["Action"]}
        assert "s3:PutObject" in actions

    def test_endpoint_override(self):
        vendor, fake, _ = _vendor(_settings(endpoint="http://sts:9000"))
        _mint(vendor)
        assert fake.calls[0]["endpoint"] == "http://sts:9000"

    def test_missing_signer_is_unavailable(self):
        vendor, fake, _ = _vendor(_settings(access_key=None))
        with pytest.raises(StsUnavailable):
            _mint(vendor)
        assert fake.calls == []

    def test_client_error_becomes_unavailable_without_secret(self):
        vendor, _, _ = _vendor(error=RuntimeError("boom sts-secret"))
        with pytest.raises(StsUnavailable) as exc:
            _mint(vendor)
        assert "sts-secret" not in str(exc.value)

    def test_already_expired_answer_rejected(self):
        vendor, fake, clock = _vendor()
        fake.assume_role = lambda **kw: StsCredentials("a", "b", "c", int(clock() * 1000))
        with pytest.raises(StsUnavailable):
            _mint(vendor)


class TestCache:
    def test_same_scope_and_mode_reuses(self):
        vendor, fake, _ = _vendor()
        assert _mint(vendor) is _mint(vendor)
        assert len(fake.calls) == 1

    def test_mode_and_prefix_are_part_of_key(self):
        vendor, fake, _ = _vendor()
        _mint(vendor)
        _mint(vendor, mode=AccessMode.WRITE)
        _mint(vendor, loc="s3://catalyst/warehouse/mlb/pitching")
        _mint(vendor, endpoint="http://other:9000")
        assert len(fake.calls) == 4

    def test_refreshes_inside_margin(self):
        vendor, fake, clock = _vendor()
        _mint(vendor)
        clock.t += 3600 - vendor.refresh_margin_seconds + 1
        second = _mint(vendor)
        assert len(fake.calls) == 2 and second.session_token == "TOK2"

    def test_reused_until_margin(self):
        vendor, fake, clock = _vendor()
        _mint(vendor)
        clock.t += 3600 - vendor.refresh_margin_seconds - 1
        _mint(vendor)
        assert len(fake.calls) == 1

    def test_margin_leaves_usable_lifetime(self):
        vendor, _, _ = _vendor(_settings(duration_seconds=1800))
        assert vendor.refresh_margin_seconds < 1800

    @pytest.mark.parametrize("duration", [1800, 3600, 43200])
    def test_margin_covers_flight_renewal_window(self, duration):
        """L4: every vended credential outlives flight's 600 s renewal margin
        plus its catalog re-check interval, so a renewal always finds new creds."""
        vendor, _, _ = _vendor(_settings(duration_seconds=duration))
        assert vendor.refresh_margin_seconds >= FLIGHT_RENEWAL_MARGIN_SECONDS + 300

    def test_bounded_size(self):
        vendor, _, _ = _vendor(max_entries=2)
        for name in ("a", "b", "c", "d"):
            _mint(vendor, loc=f"s3://catalyst/w/{name}")
        assert vendor.cache_size() <= 2

    def test_failure_not_cached(self):
        vendor, fake, _ = _vendor(error=RuntimeError("down"))
        for _ in range(2):
            with pytest.raises(StsUnavailable):
                _mint(vendor)
        assert len(fake.calls) == 2
