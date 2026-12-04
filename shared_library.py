"""Decoded libraries that requests share: frozen once, kept while their evidence is unchanged.

Decoding a saved library costs time in proportion to its size, and most views
only read it. Requests may share one decoded copy only if nothing can change
it, so every dict and list of a shared library refuses changes. Code that
needs to change a library resolves a private copy instead.
"""

from collections import OrderedDict
from copy import deepcopy
import gc
import json
from threading import Lock
from weakref import WeakSet

REFUSAL = 'This library is shared between requests and is read-only; resolve a private copy to change it'


def _refuse(self, *args, **kwargs):
    raise TypeError(REFUSAL)


class FrozenDict(dict):
    """A dict that refuses changes. ``dict(d)``, ``{**d}``, ``d.copy()`` and ``deepcopy(d)`` give ordinary dicts."""

    __slots__ = ()
    __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse

    def __copy__(self):
        return dict(self)

    def __deepcopy__(self, memo):
        return {deepcopy(key, memo): deepcopy(item, memo) for key, item in self.items()}


class FrozenList(list):
    """A list that refuses changes. ``list(v)``, slices, ``sorted(v)`` and ``deepcopy(v)`` give ordinary lists."""

    __slots__ = ()
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = clear = extend = insert = pop = remove = reverse = sort = _refuse

    def __copy__(self):
        return list(self)

    def __deepcopy__(self, memo):
        return [deepcopy(item, memo) for item in self]


def _array(items):
    for index, item in enumerate(items):
        if type(item) is list:
            items[index] = _array(item)
    return FrozenList(items)


def _object(value):
    for key, item in value.items():
        if type(item) is list:
            value[key] = _array(item)
    return FrozenDict(value)


def loads(text):
    """Decode JSON text straight into frozen containers.

    The decoder hands over each object once, as it completes it, so no second
    pass over the document is needed. Everything a decode allocates stays
    alive and none of it forms a cycle, so the cycle collector is paused: it
    would otherwise walk the growing document again and again. Freezing then
    adds about 0.2 s to the decode of a 100,000-track library.
    """
    collecting = gc.isenabled()
    gc.disable()
    try:
        value = json.loads(text, object_hook=_object)
        return _array(value) if type(value) is list else value
    finally:
        if collecting:
            gc.enable()


_caches = WeakSet()


class Recent:
    """A few recently used values, each kept while the mark of its evidence is unchanged."""

    def __init__(self, limit):
        self.limit = limit
        self._entries = OrderedDict()
        self._lock = Lock()
        self._loading = Lock()
        _caches.add(self)

    def _kept(self, key, mark):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry[0] != mark:
                # Its evidence changed: free it before the replacement is loaded.
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return entry

    def fetch(self, key, mark, load, current=None):
        """Return the value kept for ``key`` under ``mark``, loading it first when it is absent.

        One load runs at a time, so overlapping requests for a missing value
        wait for the first and reuse its result. ``current`` reads the mark
        again after the load; a value read while its evidence changed is
        returned to its caller and not kept.
        """
        entry = self._kept(key, mark)
        if entry is not None:
            return entry[1]
        with self._loading:
            entry = self._kept(key, mark)
            if entry is not None:
                return entry[1]
            value = load()
            if current is None or current() == mark:
                with self._lock:
                    self._entries[key] = (mark, value)
                    self._entries.move_to_end(key)
                    while len(self._entries) > self.limit:
                        self._entries.popitem(last=False)
            return value

    def clear(self):
        with self._lock:
            self._entries.clear()


# Decoded libraries, by data directory and source. A 100,000-track library takes about 160 MB.
LIBRARIES = Recent(2)


def clear():
    """Forget every kept value; the next reader loads again."""
    for cache in list(_caches):
        cache.clear()
