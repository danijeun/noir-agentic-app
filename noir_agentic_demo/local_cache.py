"""Host-local, in-memory LRU for deterministic-ish router calls (mode
time-sensitivity, necessity, query minimization). These are stable functions of
their input text, so memoizing collapses repeat/rephrased demo traffic from a
full NOIR round-trip to a dict lookup.

Privacy (CLAUDE.md §2.3/§2.4): the cache lives only in process memory on the
trusted host, is never synced or logged, and holds nothing that was not already
in memory. It changes cost/latency only — no egress property is touched."""
from __future__ import annotations

from collections import OrderedDict
from typing import Callable, Generic, Hashable, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class BoundedCache(Generic[K, V]):
    def __init__(self, maxsize: int = 256) -> None:
        self._maxsize = maxsize
        self._data: "OrderedDict[K, V]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get_or_compute(self, key: K, compute: Callable[[], V]) -> V:
        if key in self._data:
            self._data.move_to_end(key)
            self.hits += 1
            return self._data[key]
        self.misses += 1
        value = compute()
        self._data[key] = value
        if len(self._data) > self._maxsize:
            self._data.popitem(last=False)
        return value

    def clear(self) -> None:
        self._data.clear()
