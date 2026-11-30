"""M3: loud startup signal when hash masks use the public default salt."""

import logging

import pytest

from core import masking_salt_check as msc
from core.data_policies import enforcement


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("MASKING_HASH_SALT", raising=False)


def test_default_matches_enforcement_default():
    assert msc.DEFAULT_SALT == enforcement._DEFAULT_SALT


def test_unset_salt_logs_error_and_sets_gauge(caplog):
    with caplog.at_level(logging.ERROR):
        assert msc.check_masking_salt() is True
    assert any("MASKING_HASH_SALT" in r.message and r.levelno == logging.ERROR for r in caplog.records)
    assert msc.masking_default_salt_in_use._value.get() == 1


@pytest.mark.parametrize("value", ["", "   ", msc.DEFAULT_SALT])
def test_blank_or_default_value_counts_as_default(monkeypatch, value):
    monkeypatch.setenv("MASKING_HASH_SALT", value)
    assert msc.check_masking_salt() is True


def test_custom_salt_is_quiet_and_never_logged(monkeypatch, caplog):
    monkeypatch.setenv("MASKING_HASH_SALT", "super-secret-salt-value")
    with caplog.at_level(logging.DEBUG):
        assert msc.check_masking_salt() is False
    assert msc.masking_default_salt_in_use._value.get() == 0
    assert "super-secret-salt-value" not in caplog.text
