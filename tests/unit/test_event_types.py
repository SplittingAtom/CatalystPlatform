"""Unit tests for core/event_types.py — canonical event-type constants."""

import re

from core.event_hub import STREAM_RETENTION
from core.event_types import EVENT_TYPES_BY_STREAM


class TestEventTypeRegistry:
    def test_every_stream_key_is_a_declared_stream(self):
        for stream in EVENT_TYPES_BY_STREAM:
            assert stream in STREAM_RETENTION, (
                f"{stream} in EVENT_TYPES_BY_STREAM is not a declared stream"
            )

    def test_every_constant_appears_in_the_stream_map(self):
        import core.event_types as et

        mapped = set().union(*EVENT_TYPES_BY_STREAM.values())
        constants = {
            value
            for name, value in vars(et).items()
            if name.isupper() and isinstance(value, str)
        }
        assert constants == mapped

    def test_naming_convention(self):
        """New event types follow <noun>.<verb-past-tense> dot notation.

        A handful of pre-existing auth types are grandfathered; everything
        must at minimum be lowercase dot-notation.
        """
        pattern = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
        for stream, types in EVENT_TYPES_BY_STREAM.items():
            for event_type in types:
                assert pattern.match(event_type), (
                    f"{event_type} on {stream} violates dot-notation convention"
                )

    def test_no_event_type_on_multiple_streams(self):
        seen: dict[str, str] = {}
        for stream, types in EVENT_TYPES_BY_STREAM.items():
            for event_type in types:
                assert event_type not in seen, (
                    f"{event_type} declared on both {seen[event_type]} and {stream}"
                )
                seen[event_type] = stream
