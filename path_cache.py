"""A bounded cache of results that depend on one text value and nothing else (#187).

A least-recently-used cache loses every entry in a pass over more values than it holds: each lookup evicts the
entry the next pass needs. This cache keeps what it has once it is full, so a library larger than the limit
still gets hits for the share that fits. The limit follows the memory budget in ``resource_policy``.
"""
from collections import namedtuple
from threading import Lock

CacheInfo = namedtuple('CacheInfo', 'hits misses maxsize currsize')


class PathCache:
    def __init__(self, compute, limit):
        self._compute = compute
        self._limit = limit
        self._values = {}
        self._lock = Lock()
        self.hits = 0
        self.misses = 0

    def limit(self):
        return self._limit() if callable(self._limit) else self._limit

    def __call__(self, key):
        values = self._values
        try:
            value = values[key]
        except KeyError:
            pass
        else:
            self.hits += 1
            return value
        value = self._compute(key)
        self.misses += 1
        with self._lock:
            if len(values) < self.limit():
                values[key] = value
        return value

    def clear(self):
        with self._lock:
            self._values.clear()
            self.hits = self.misses = 0

    def info(self):
        total = self.hits + self.misses
        return {'entries': len(self._values), 'limit': self.limit(), 'hits': self.hits, 'misses': self.misses,
                'hit_rate': self.hits / total if total else None}

    # The names functools.lru_cache gives its wrapper, so callers and tests read both alike.
    def cache_clear(self):
        self.clear()

    def cache_info(self):
        return CacheInfo(self.hits, self.misses, self.limit(), len(self._values))
