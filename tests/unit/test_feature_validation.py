"""Error-vs-warning matrix for feature-view registration (CAT-133, D2/D3).

Hard errors: missing table, missing key/event-time/feature columns,
non-timestamp event time. Warnings: static event time, TTL on a static
table, features overlapping keys.
"""

from unittest.mock import patch

import pytest
from pyiceberg.exceptions import NoSuchTableError
from pyiceberg.types import DoubleType, LongType, StringType, TimestampType

from core.feature_validation import FeatureValidationError, validate_feature_view
from models.features import FeatureColumn


class _Field:
    def __init__(self, name, field_type):
        self.name = name
        self.field_type = field_type


class _Schema:
    def __init__(self, fields):
        self.fields = fields


class _Table:
    def __init__(self, fields):
        self._schema = _Schema(fields)

    def schema(self):
        return self._schema

    def name(self):
        return ("test", "table")


class _Catalog:
    def __init__(self, table=None, error=None):
        self._table = table
        self._error = error

    def get_table(self, identifier, use_cache=False):
        if self._error:
            raise self._error
        return self._table


TAXI_FIELDS = [
    _Field("vendor_id", LongType()),
    _Field("pickup_ts", TimestampType()),
    _Field("fare", DoubleType()),
    _Field("tip", DoubleType()),
    _Field("flag", StringType()),
]


def _validate(catalog, keys=("vendor_id",), event_time="pickup_ts",
              features=("fare", "tip"), ttl=None):
    return validate_feature_view(
        catalog=catalog,
        table_identifier="nyc.taxi.trips",
        key_columns=list(keys),
        event_time_column=event_time,
        feature_columns=[FeatureColumn(name=f) for f in features],
        ttl_seconds=ttl,
    )


@pytest.fixture(autouse=True)
def _no_bounds():
    """Default: non-static event time (distinct min/max)."""
    with patch("core.feature_validation.column_bounds", return_value=(1, 2)):
        yield


def test_happy_path_no_warnings():
    warnings = _validate(_Catalog(_Table(TAXI_FIELDS)))
    assert warnings == []


def test_missing_table_is_error():
    with pytest.raises(FeatureValidationError) as exc:
        _validate(_Catalog(error=NoSuchTableError("nope")))
    assert "does not exist" in exc.value.errors[0]


def test_missing_key_column_is_error():
    with pytest.raises(FeatureValidationError) as exc:
        _validate(_Catalog(_Table(TAXI_FIELDS)), keys=["customer_id"])
    assert any("key column 'customer_id'" in e for e in exc.value.errors)


def test_missing_event_time_is_error():
    with pytest.raises(FeatureValidationError) as exc:
        _validate(_Catalog(_Table(TAXI_FIELDS)), event_time="nope_ts")
    assert any("event_time_column 'nope_ts'" in e for e in exc.value.errors)


def test_non_timestamp_event_time_is_error():
    with pytest.raises(FeatureValidationError) as exc:
        _validate(_Catalog(_Table(TAXI_FIELDS)), event_time="fare")
    assert any("must be a timestamp" in e for e in exc.value.errors)


def test_missing_feature_column_is_error():
    with pytest.raises(FeatureValidationError) as exc:
        _validate(_Catalog(_Table(TAXI_FIELDS)), features=["fare", "ghost"])
    assert any("feature column 'ghost'" in e for e in exc.value.errors)


def test_all_errors_accumulate():
    with pytest.raises(FeatureValidationError) as exc:
        _validate(
            _Catalog(_Table(TAXI_FIELDS)),
            keys=["missing_key"],
            event_time="missing_ts",
            features=["missing_feature"],
        )
    assert len(exc.value.errors) == 3


def test_composite_keys_validated():
    warnings = _validate(_Catalog(_Table(TAXI_FIELDS)), keys=["vendor_id", "flag"])
    assert warnings == []
    with pytest.raises(FeatureValidationError):
        _validate(_Catalog(_Table(TAXI_FIELDS)), keys=["vendor_id", "ghost"])


def test_static_event_time_warns_not_blocks():
    with patch("core.feature_validation.column_bounds", return_value=(5, 5)):
        warnings = _validate(_Catalog(_Table(TAXI_FIELDS)))
    assert [w.code for w in warnings] == ["static_event_time"]


def test_ttl_on_static_table_adds_second_warning():
    with patch("core.feature_validation.column_bounds", return_value=(5, 5)):
        warnings = _validate(_Catalog(_Table(TAXI_FIELDS)), ttl=86_400)
    assert {w.code for w in warnings} == {"static_event_time", "ttl_on_static_table"}


def test_feature_overlapping_key_warns():
    warnings = _validate(_Catalog(_Table(TAXI_FIELDS)), features=["fare", "vendor_id"])
    assert [w.code for w in warnings] == ["feature_overlaps_key"]


def test_bounds_failure_does_not_block():
    with patch("core.feature_validation.column_bounds", side_effect=RuntimeError("s3 down")):
        warnings = _validate(_Catalog(_Table(TAXI_FIELDS)))
    assert warnings == []
