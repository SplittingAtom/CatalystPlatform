"""Wave-2 L9: hash masks fail closed when only the public default salt is available."""

import pyarrow as pa
import pytest

from api.query_errors import classify
from core import masking_salt_check as msc
from core.data_policies.enforcement import PolicyApplicationError, TablePolicy, apply_policy
from core.data_policies.masking import apply_masking
from core.data_policies.models import MaskingDirective

RAW = pa.table({"ssn": ["111-11-1111"]})
HASH = MaskingDirective(table="c.n.t", column="ssn", function="hash", config={}, matched_policy="p1")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("MASKING_HASH_SALT", raising=False)
    monkeypatch.delenv(msc.ALLOW_DEFAULT_SALT_ENV, raising=False)


def test_staging_refuses_hash_with_default_salt():
    with pytest.raises(PolicyApplicationError) as exc:
        apply_policy("c.n.t", RAW, TablePolicy(masks=(HASH,)))
    status, code, detail = classify(exc.value)
    assert code == "POLICY_ERROR"
    assert "catalyst-masking-salt" in detail


def test_list_masking_refuses_hash_with_default_salt():
    with pytest.raises(PolicyApplicationError):
        apply_masking({"ssn": ["111-11-1111"]}, [HASH], ["ssn"])


def test_real_env_salt_allows_hash(monkeypatch):
    monkeypatch.setenv("MASKING_HASH_SALT", "a-real-secret-salt")
    out = apply_policy("c.n.t", RAW, TablePolicy(masks=(HASH,)))
    assert out.column("ssn")[0].as_py() not in ("111-11-1111", None)


def test_per_policy_salt_allows_hash():
    directive = MaskingDirective(table="c.n.t", column="ssn", function="hash", config={"hash_salt": "per-policy"}, matched_policy="p1")
    assert apply_policy("c.n.t", RAW, TablePolicy(masks=(directive,))).num_rows == 1


def test_explicit_default_literal_is_still_refused(monkeypatch):
    monkeypatch.setenv("MASKING_HASH_SALT", msc.DEFAULT_SALT)
    with pytest.raises(PolicyApplicationError):
        apply_policy("c.n.t", RAW, TablePolicy(masks=(HASH,)))


def test_dev_opt_in_allows_default(monkeypatch):
    monkeypatch.setenv(msc.ALLOW_DEFAULT_SALT_ENV, "true")
    assert apply_policy("c.n.t", RAW, TablePolicy(masks=(HASH,))).num_rows == 1


def test_other_masks_unaffected():
    redact = MaskingDirective(table="c.n.t", column="ssn", function="redact", config={}, matched_policy="p1")
    out = apply_policy("c.n.t", RAW, TablePolicy(masks=(redact,)))
    assert out.column("ssn")[0].as_py() == "***"
