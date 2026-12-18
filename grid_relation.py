"""Describe how the saved beat grids of two duplicates differ.

A grid hash says only whether two grids are identical. Duplicates often carry grids that
differ in a way that matters for the merge rule (#255, #263): the same beats with bar 1 on
another beat, a constant offset such as half a beat, or half or double tempo. Constant and
Dynamic (variable-tempo) grids are compared beat by beat where both have beats.
"""

from native_grid import pair_mirror, xml_grid_beats

# Beat times are stored in whole milliseconds, so two copies of one grid can differ by 1 ms.
CLOSE_MS = 1.0
# Each beat of a constant offset may differ by this much from the average offset.
STEADY_MS = 2.0
MIN_SHARED_BEATS = 8


def grid_beats(data, ext=None, min_beats=MIN_SHARED_BEATS):
    """Return the effective beat times in milliseconds and bar numbers of a DAT, or None.

    When the EXT's sub-millisecond table matches the DAT, each time includes its fraction.
    """
    import numpy as np

    try:
        records = list(xml_grid_beats(data))
    except ValueError:
        return None
    if len(records) < min_beats:
        return None
    values = np.array(records, dtype=np.int64)
    times = values[:, 2].astype(float)
    fractions = pair_mirror(data, ext)['fractions'] if ext is not None else None
    if fractions is not None and len(fractions) == len(times):
        times = times + np.array(fractions) / 1000
    return times, values[:, 0]


def relate(a, b):
    """Return how grid b differs from grid a, or None when it cannot be described simply."""
    import numpy as np

    if a is None or b is None:
        return None
    (times_a, bars_a), (times_b, bars_b) = a, b
    beat_a, beat_b = float(np.median(np.diff(times_a))), float(np.median(np.diff(times_b)))
    ratio = beat_b / beat_a
    if abs(ratio - 2) <= 0.04 or abs(ratio - 0.5) <= 0.01:
        return {'kind': 'tempo_octave'}
    if abs(ratio - 1) > 0.02:
        return None
    shared = (times_b > times_a[0]) & (times_b < times_a[-1])
    if shared.sum() < MIN_SHARED_BEATS:
        return None
    times, bars = times_b[shared], bars_b[shared]
    following = np.searchsorted(times_a, times, side='right')
    before, after = times - times_a[following - 1], times_a[following] - times
    nearest = np.where(before <= after, following - 1, following)
    offsets = times - times_a[nearest]
    if np.abs(offsets).max() <= CLOSE_MS:
        rotations = np.unique((bars - bars_a[nearest]) % 4)
        if len(rotations) != 1:
            return None
        rotation = int(rotations[0])
        return {'kind': 'bar_start', 'beats': rotation} if rotation else {'kind': 'close'}
    # A steady offset keeps the same distance after (or before) each beat of grid a, also when
    # its tempo varies. A constant-tempo pair is steady both ways; report the nearer beat.
    steady = []
    for distances, sign in ((before, 1), (after, -1)):
        centre = float(np.median(distances))
        if np.abs(distances - centre).max() <= STEADY_MS:
            steady.append(sign * centre)
    if not steady:
        return None
    offset = min(steady, key=abs)
    if abs(offset) <= CLOSE_MS:  # Mostly the same beats, but some lie further apart.
        return None
    return {'kind': 'offset', 'ms': round(offset), 'percent': round(100 * offset / beat_a)}
