from collections import OrderedDict
from typing import Any, Hashable


class ShaCache:
    """LRU cache for immutable, commit-SHA-keyed responses (tree, README).

    Entries never expire — a (repo, sha, kind) key can only ever map to one
    value — so eviction is purely size-based.
    """

    def __init__(self, max_entries: int = 1024):
        self._max_entries = max_entries
        self._entries: OrderedDict[Hashable, Any] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: Hashable) -> Any | None:
        if key in self._entries:
            self._entries.move_to_end(key)
            self.hits += 1
            return self._entries[key]
        self.misses += 1
        return None

    def set(self, key: Hashable, value: Any) -> None:
        self._entries[key] = value
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
