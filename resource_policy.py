"""How much memory the application may use for what it keeps between requests (#188).

The budget is a ceiling for caches and kept libraries, not a promise about total memory. The default is a
quarter of the machine's memory, between 1 and 2 GiB. A person can choose 1 to 16 GiB in the interface, or an
administrator can set ``LIBRARY_WORKBENCH_MEMORY_GIB``; the value never exceeds half of the physical memory or
of the container limit. Memory is read with the standard library only.
"""
import os
import sys
from pathlib import Path
from threading import RLock
from xml.parsers import expat

from user_message import UserText

GIB = 1024 ** 3
MIB = 1024 ** 2
MINIMUM_GIB = 1
MAXIMUM_GIB = 16
DEFAULT_CEILING_GIB = 2
ENVIRONMENT = 'LIBRARY_WORKBENCH_MEMORY_GIB'
# What each cache may take of the budget.
SHARES = {'libraries': .5, 'paths': .2, 'workspaces': .3}
# Measured footprints, used to turn a budget into entry counts. See docs/PERFORMANCE.md.
BYTES_PER_TRACK = 1_600
BYTES_PER_MARK = 250
BYTES_PER_PATH_ENTRY = 600
BYTES_PER_LEAF_ENTRY = 250
MINIMUM_PATH_ENTRIES = 131_072

# The owner's target for the whole server on a laptop (#188), which is also the largest default budget. Limits
# that depend on library size are derived from it, so they do not depend on the computer a run happens on.
MEMORY_TARGET = DEFAULT_CEILING_GIB * GIB
# Peak resident memory of reading one library, per track: the analysis of a collection XML, measured in a fresh
# process on synthetic XML with two tempo markers and three cues per track. 20,000, 60,000 and 120,000 tracks
# took 9.6, 9.5 and 10.0 KB per track above the idle process, and 10.5 KB between 60,000 and 120,000.
# test_memory_target.py measures it again and fails when it moves more than 15% up or 40% down.
ANALYSIS_PEAK_BYTES_PER_TRACK = 10_500
# The process before it reads a library: about 45 MiB measured, rounded up.
PROCESS_BASE_BYTES = 64 * MIB
# The file-status cache kept this many observations before its size followed the target.
FILE_STATUS_OBSERVATIONS_FLOOR = 100_000
# XML captures carry raw tags, cues and tempo evidence omitted from the bare benchmark.
XML_BYTES_PER_TRACK = 4_300
XML_HEADER_BYTES = 256 * 1024
XML_PEAK_MULTIPLE = 12


def analysis_peak_bytes(track_count):
    """The estimated peak memory of the server while it reads a library of ``track_count`` tracks."""
    return PROCESS_BASE_BYTES + max(0, int(track_count)) * ANALYSIS_PEAK_BYTES_PER_TRACK


def supported_tracks(target=MEMORY_TARGET):
    """The largest library, in steps of 10,000 tracks, whose reading stays within ``target`` bytes."""
    return max(0, (int(target) - PROCESS_BASE_BYTES) // ANALYSIS_PEAK_BYTES_PER_TRACK) // 10_000 * 10_000


# 190,000 tracks at the 2 GiB target.
SUPPORTED_TRACKS = supported_tracks()


def caps(target=MEMORY_TARGET):
    """Capacity planning and separate format or scan limits. See docs/PERFORMANCE.md."""
    tracks = supported_tracks(target)
    return {
        'supported_tracks': tracks,
        # On disk, not in memory: one pass over a supported library fits, so the next pass can reuse it.
        'file_status_observations': max(FILE_STATUS_OBSERVATIONS_FLOOR, tracks),
        'xml_warning_bytes': max(0, target - PROCESS_BASE_BYTES) // XML_PEAK_MULTIPLE,
        # These are existing compatibility, format and scan boundaries. Changing the memory
        # budget must not take away access to a library a user could previously review.
        'xml_input_bytes': 4 * GIB,
        'cleanup_tracks': 250_000,
        'serato_tracks': 100_000,
        'serato_bytes': 64 * MIB,
        'recovery_files': 50_000,
        'recovery_entries': 200_000,
        'recovery_seconds': 120,
        'inventory_files': 300_000,
    }

_lock = RLock()
_chosen = None


def _cgroup_limit():
    for name in ('/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory/memory.limit_in_bytes'):
        try:
            text = Path(name).read_text(encoding='ascii').strip()
        except (OSError, ValueError):
            continue
        if text.isdigit() and 0 < int(text) < 1 << 60:
            return int(text)
    return None


def _windows_memory():
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong), ('total', ctypes.c_ulonglong),
                    ('available', ctypes.c_ulonglong), ('page_total', ctypes.c_ulonglong),
                    ('page_available', ctypes.c_ulonglong), ('virtual_total', ctypes.c_ulonglong),
                    ('virtual_available', ctypes.c_ulonglong), ('extended', ctypes.c_ulonglong)]

    status = Status()
    status.length = ctypes.sizeof(Status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return int(status.total)
    return None


def physical_memory():
    """Bytes of memory this process may use at most, or None when the system does not say."""
    found = []
    try:
        if sys.platform == 'win32':
            found.append(_windows_memory())
        else:
            found.append(os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES'))
    except (AttributeError, OSError, ValueError):
        pass
    found.append(_cgroup_limit())
    found = [value for value in found if value]
    return min(found) if found else None


# Read once at start-up: the machine's memory does not change during a run.
PHYSICAL = physical_memory()


def ceiling(memory=None):
    """The largest budget allowed: 16 GiB, and never more than half of the memory the process can use."""
    memory = PHYSICAL if memory is None else memory
    limit = MAXIMUM_GIB * GIB
    return min(limit, memory // 2) if memory else limit


def default_budget(memory=None):
    memory = PHYSICAL if memory is None else memory
    if not memory:
        return DEFAULT_CEILING_GIB * GIB
    return max(MINIMUM_GIB * GIB, min(DEFAULT_CEILING_GIB * GIB, memory // 4))


def _clamp(value, memory=None):
    low = MINIMUM_GIB * GIB
    return max(low, min(int(value), max(low, ceiling(memory))))


def choose(gib):
    """Remember a budget chosen in whole GiB for this run; None returns to the default."""
    global _chosen
    with _lock:
        if gib is None:
            _chosen = None
            return budget()
        if isinstance(gib, bool) or not isinstance(gib, int) or not MINIMUM_GIB <= gib <= MAXIMUM_GIB:
            raise ValueError('Choose a memory budget from 1 to 16 GiB')
        _chosen = gib * GIB
        return budget()


def budget(memory=None):
    """The memory, in bytes, that caches and kept libraries may use together."""
    with _lock:
        chosen = _chosen
    if chosen is None:
        text = os.environ.get(ENVIRONMENT, '')
        if text.isdigit() and MINIMUM_GIB <= int(text) <= MAXIMUM_GIB:
            chosen = int(text) * GIB
    return _clamp(chosen, memory) if chosen is not None else default_budget(memory)


def share(name, memory=None):
    return int(budget(memory) * SHARES[name])


def library_bytes(track_count):
    """The estimated footprint of a decoded library of ``track_count`` tracks."""
    return max(0, int(track_count)) * BYTES_PER_TRACK


def path_entries(entry_bytes=BYTES_PER_PATH_ENTRY, memory=None):
    """How many parsed paths or file names the path caches may keep."""
    return max(MINIMUM_PATH_ENTRIES, share('paths', memory) // entry_bytes)


def describe():
    memory = PHYSICAL
    return {'budget_bytes': budget(memory), 'default_bytes': default_budget(memory), 'ceiling_bytes': ceiling(memory),
            'minimum_gib': MINIMUM_GIB, 'maximum_gib': MAXIMUM_GIB, 'physical_bytes': memory,
            'shares': {name: share(name, memory) for name in SHARES},
            'limits': caps(), 'process': process_memory(), 'available_bytes': available_memory()}


XML_MEMORY_WARNING = 'This XML analysis may need {estimate} MiB of memory. The current budget is {budget} MiB. You can cancel and try a smaller export.'


def _collection_count(path):
    """Look only at a bounded prefix. No DTD processing, full parse or trust in the declaration."""
    class Done(Exception):
        pass

    count = None
    parser = expat.ParserCreate()

    def stop(*args):
        raise Done

    def start(name, attrs):
        nonlocal count
        if name == 'COLLECTION':
            text = attrs.get('Entries', '').strip()
            if len(text) <= 12 and text.isascii() and text.isdigit():
                count = int(text)
            raise Done

    parser.StartElementHandler = start
    parser.StartDoctypeDeclHandler = stop
    try:
        with Path(path).open('rb') as stream:
            parser.Parse(stream.read(XML_HEADER_BYTES), False)
    except (Done, expat.ExpatError, LookupError, ValueError, OSError):
        pass  # The full parser owns validation and error reporting.
    return count


def xml_preflight(path, size, progress=None, amount=0):
    """Estimate memory after local availability checks. Never refuse a file on this estimate."""
    resident = max(PROCESS_BASE_BYTES, process_memory()['rss'])
    declared = _collection_count(path) or 0
    estimate = resident + max(declared * ANALYSIS_PEAK_BYTES_PER_TRACK, size * XML_PEAK_MULTIPLE)
    limit = budget()
    if estimate <= limit:
        return None
    warning = UserText(XML_MEMORY_WARNING, estimate=(estimate + MIB - 1) // MIB, budget=limit // MIB)
    if progress is not None:
        progress(amount, warning)
    return warning


def budget_source():
    """Where the budget comes from: a choice in Settings, the environment, or the default."""
    with _lock:
        if _chosen is not None:
            return 'chosen in Settings'
    text = os.environ.get(ENVIRONMENT, '')
    if text.isdigit() and MINIMUM_GIB <= int(text) <= MAXIMUM_GIB:
        return ENVIRONMENT
    return 'default'


def _windows_process_memory():
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD), ('peak', ctypes.c_size_t),
                    ('rss', ctypes.c_size_t), ('a', ctypes.c_size_t), ('b', ctypes.c_size_t),
                    ('c', ctypes.c_size_t), ('d', ctypes.c_size_t), ('commit', ctypes.c_size_t),
                    ('peak_commit', ctypes.c_size_t)]

    # A private library object, so these argument types never change ctypes.windll.kernel32 for other code.
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    if not kernel32.K32GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return None
    return {'rss': int(counters.rss), 'peak': int(counters.peak), 'commit': int(counters.commit)}


def _proc_status():
    values = {}
    with open('/proc/self/status', encoding='ascii') as status:
        for line in status:
            name, _, rest = line.partition(':')
            if name in ('VmRSS', 'VmHWM'):
                values[name] = int(rest.split()[0]) * 1024
    return {'rss': values['VmRSS'], 'peak': max(values.get('VmHWM', 0), values['VmRSS'])}


def process_memory():
    """This process's memory in bytes: ``rss`` (resident now) and ``peak``; read with the standard library (#282)."""
    try:
        if sys.platform == 'win32':
            found = _windows_process_memory()
            if found:
                return found
        elif Path('/proc/self/status').is_file():
            return _proc_status()
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS reports bytes and offers no resident figure in the standard library; Linux reports KiB.
        peak = peak if sys.platform == 'darwin' else peak * 1024
        return {'rss': peak, 'peak': peak}
    except Exception:  # Diagnostics only: a figure the system will not give must never fail a request.
        return {'rss': 0, 'peak': 0}


def available_memory():
    """Bytes of memory the system can still give, or None when it does not say."""
    try:
        if sys.platform == 'win32':
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong), ('total', ctypes.c_ulonglong),
                            ('available', ctypes.c_ulonglong), ('page_total', ctypes.c_ulonglong),
                            ('page_available', ctypes.c_ulonglong), ('virtual_total', ctypes.c_ulonglong),
                            ('virtual_available', ctypes.c_ulonglong), ('extended', ctypes.c_ulonglong)]

            status = Status()
            status.length = ctypes.sizeof(Status)
            return int(status.available) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        with open('/proc/meminfo', encoding='ascii') as info:
            for line in info:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) * 1024
    except (AttributeError, OSError, ValueError):
        pass
    return None


def _gib(value):
    return 'unknown' if not value else '%.1f GiB' % (value / GIB)


def summary():
    """One log line about memory: the budget and its source, the computer, and what is free now."""
    return 'memory budget %.1f GiB (%s); computer memory %s; available now %s; this process %s' % (
        budget() / GIB, budget_source(), _gib(PHYSICAL), _gib(available_memory()),
        '%.0f MiB' % (process_memory()['rss'] / MIB))
