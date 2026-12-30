"""Decoded libraries that requests share: frozen once, kept while their evidence is unchanged.

Decoding a saved library costs time in proportion to its size, and most views
only read it. Requests may share one decoded copy only if nothing can change
it, so every dict and list of a shared library refuses changes. Code that
needs to change a library resolves a private copy instead.

The refusal covers the methods and operators of a container, which is how
application code changes one. It is a guard against mistakes, not a seal: a
base-class method called on the container (``dict.update(d, ...)``,
``list.sort(v)``), a second call of ``__init__`` and C functions that write
into a list (``heapq.heappush``) still change it.
"""

from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
import gc
import json
from threading import Lock
from weakref import WeakSet

REFUSAL = 'This library is shared between requests and is read-only; resolve a private copy to change it'


def _refuse(self, *args, **kwargs):
    raise TypeError(REFUSAL)


class FrozenDict(dict):
    """A dict whose methods and operators refuse changes.

    ``dict(d)``, ``{**d}``, ``d.copy()``, ``deepcopy(d)`` and a pickled copy are ordinary dicts.
    """

    __slots__ = ()
    __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse

    def __copy__(self):
        return dict(self)

    def __deepcopy__(self, memo):
        return {deepcopy(key, memo): deepcopy(item, memo) for key, item in self.items()}

    def __reduce__(self):
        return dict, (dict(self),)


class FrozenList(list):
    """A list whose methods and operators refuse changes.

    ``list(v)``, slices, ``sorted(v)``, ``deepcopy(v)`` and a pickled copy are ordinary lists.
    """

    __slots__ = ()
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = clear = extend = insert = pop = remove = reverse = sort = _refuse

    def __copy__(self):
        return list(self)

    def __deepcopy__(self, memo):
        return [deepcopy(item, memo) for item in self]

    def __reduce__(self):
        return list, (list(self),)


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


_collector = Lock()
_pauses = 0
_resume = False


@contextmanager
def collector_paused():
    """Pause the cycle collector while a large structure is built from a library.

    A decode or the first view of a library allocates hundreds of thousands of
    containers that stay alive until the work ends and form no cycle. The
    collector would walk them, and every library already kept, again and
    again as they accumulate. Pauses may overlap between threads and nest: the
    first one switches the collector off and the last one to end restores the
    state the first one found. Use it around bounded work only, because cyclic
    garbage of every thread waits until the last pause ends.
    """
    global _pauses, _resume
    with _collector:
        if not _pauses:
            _resume = gc.isenabled()
            gc.disable()
        _pauses += 1
    try:
        yield
    finally:
        with _collector:
            _pauses -= 1
            if not _pauses and _resume:
                gc.enable()


def loads(text):
    """Decode JSON text straight into frozen containers.

    The decoder hands over each object once, as it completes it, so no second
    pass over the document is needed. The cycle collector is paused for the
    decode. Freezing then adds about 0.2 s to the decode of a 100,000-track
    library.
    """
    with collector_paused():
        value = json.loads(text, object_hook=_object)
        return _array(value) if type(value) is list else value


_caches = WeakSet()


def estimate_bytes(value):
    """The approximate memory of a decoded library, from its track count and the cues and markers on its tracks."""
    import resource_policy

    tracks = value.get('tracks') if isinstance(value, dict) else None
    if not tracks:
        return 0
    if value.get('scope') == 'xml':
        # Includes raw tags, grid evidence, playback cues and track attributes.
        return len(tracks) * resource_policy.XML_BYTES_PER_TRACK
    total = resource_policy.library_bytes(len(tracks))
    for track in tracks:
        for field in ('cues', 'tempo_markers'):
            marks = track.get(field) if isinstance(track, dict) else None
            # A track may carry a list of marks, or only a count of them.
            if isinstance(marks, (list, tuple)) and marks:
                total += len(marks) * resource_policy.BYTES_PER_MARK
    return total


class _Entry:
    def __init__(self, mark, value, size=0):
        self.mark, self.value, self.size = mark, value, size
        self.derived = {}
        self.derive_lock = Lock()

    def get(self, derive):
        if derive is None:
            return self.value
        name, build = derive
        # Index construction never holds the cache's global load lock.
        with self.derive_lock:
            if name not in self.derived:
                self.derived[name] = build(self.value)
            return self.derived[name]


class Recent:
    """A few recently used values, each kept while the mark of its evidence is unchanged."""

    def __init__(self, limit, budget=None, size=None):
        # ``budget`` returns the bytes the kept values may use together; ``size`` estimates one value.
        self.limit = limit
        self._budget = budget
        self._size = size
        self._entries = OrderedDict()
        self._lock = Lock()
        self._loading = Lock()
        _caches.add(self)

    def _kept(self, key, mark):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry.mark != mark:
                return None
            self._entries.move_to_end(key)
            return entry

    def _make_room(self, key):
        """Free what the value about to be loaded replaces, so that both are never alive at once."""
        with self._lock:
            if self._entries.pop(key, None) is None:
                while len(self._entries) >= self.limit:
                    self._entries.popitem(last=False)
            if self._budget is not None:
                # A capture and a snapshot saved from it have different metadata. Avoid
                # decoding a second large copy while the cache still owns the first.
                half = self._budget() // 2
                for name in [name for name, entry in self._entries.items() if entry.size > half]:
                    del self._entries[name]

    def fetch(self, key, mark, load, current=None, *, derive=None):
        """Return the value kept for ``key`` under ``mark``, loading it first when it is absent.

        One load runs at a time, so overlapping requests for a missing value
        wait for the first and reuse its result. ``current`` reads the mark of
        the evidence as it is now. A caller whose mark is already outdated, or
        whose evidence changes during the load, gets its value and leaves the
        kept ones as they are. Otherwise the value it replaces, or the least
        recently used one when there is no room, is freed before the load.
        An optional derive=(name, build) view is kept only with this entry.
        """
        entry = self._kept(key, mark)
        if entry is not None:
            return entry.get(derive)
        with self._loading:
            entry = self._kept(key, mark)
            if entry is None:
                keep = current is None or current() == mark
                if keep:
                    self._make_room(key)
                value = load()
                entry = _Entry(mark, value, self._measure(value))
                if keep and (current is None or current() == mark):
                    with self._lock:
                        self._entries[key] = entry
                        self._entries.move_to_end(key)
                        while len(self._entries) > self.limit:
                            self._entries.popitem(last=False)
                        self._fit()
        return entry.get(derive)

    def _measure(self, value):
        """The estimated bytes of ``value``; an estimate that cannot be made never fails the request."""
        if self._size is None:
            return 0
        try:
            return int(self._size(value))
        except (TypeError, ValueError, AttributeError):
            return 0

    def _fit(self):
        """Free the least recently used values while the kept ones exceed the memory budget.

        The value just used stays even when it alone is larger than the budget: a request must be answered."""
        if self._budget is None:
            return
        allowed = self._budget()
        while len(self._entries) > 1 and sum(e.size for e in self._entries.values()) > allowed:
            self._entries.popitem(last=False)

    def kept_bytes(self):
        with self._lock:
            return sum(e.size for e in self._entries.values())

    def clear(self):
        with self._lock:
            self._entries.clear()


# Decoded libraries, by data directory and source. A 100,000-track library takes about 155 MB before cues;
# the memory budget in resource_policy limits how many are kept (the last one used always stays).
import resource_policy  # noqa: E402

LIBRARIES = Recent(2, budget=lambda: resource_policy.share('libraries'), size=estimate_bytes)


def clear():
    """Forget every kept value; the next reader loads again."""
    for cache in list(_caches):
        cache.clear()
