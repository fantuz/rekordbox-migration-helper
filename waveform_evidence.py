"""Confirm the same recording from saved overview waveforms within a tolerance (#268).

rekordbox's ``PWAV`` preview has 400 columns; the lower five bits of each byte are the
column height (0–31). Copies of one recording often differ slightly because they were
analysed separately, so the exact fingerprint misses them. On one real library, 50
candidate pairs stayed at or below a mean height difference of 2.09, while 4,801
unrelated pairs had a median of 7.36. The few unrelated pairs below 2.5 were clips of
a few seconds or tracks of very different length, which the length rules exclude.
"""

from asset_formats import anlz_sections
from duplicate_evidence import DURATION_TOLERANCE_SECONDS

PREVIEW_COLUMNS = 400
MAX_MEAN_DIFFERENCE = 2.5
MAX_SHIFT_COLUMNS = 3
MIN_SECONDS = 30
BPM_TOLERANCE = 2.0
# djmdContent.FileType of a Sampler drum capture (.rbsc).
SAMPLER_CAPTURE = 64


def preview_heights(data):
    """The 400 column heights of a PWAV section, or None when absent, resized or flat."""
    sections, state, _ = anlz_sections(data, len(data))
    if state != 'recognized':
        return None
    for section in sections:
        if section['tag'] == 'PWAV':
            start = section['offset'] + section['header_bytes']
            body = data[start : section['offset'] + section['bytes']]
            if len(body) != PREVIEW_COLUMNS:
                return None
            heights = bytes(value & 31 for value in body)
            return heights if len(set(heights)) > 1 else None
    return None


def mean_difference(a, b):
    """Mean absolute height difference, allowing a lead-in of up to three columns."""
    if not a or not b or len(a) != PREVIEW_COLUMNS or len(b) != PREVIEW_COLUMNS:
        return None
    best = None
    for shift in range(-MAX_SHIFT_COLUMNS, MAX_SHIFT_COLUMNS + 1):
        pairs = zip(
            a[max(0, -shift) : PREVIEW_COLUMNS - max(0, shift)], b[max(0, shift) : PREVIEW_COLUMNS - max(0, -shift)]
        )
        value = sum(abs(x - y) for x, y in pairs) / (PREVIEW_COLUMNS - abs(shift))
        best = value if best is None else min(best, value)
    return round(best, 3)


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def _tempo_agrees(a, b):
    a, b = _number(a), _number(b)
    if a is None or b is None:
        return True
    return any(abs(a * factor - b) <= BPM_TOLERANCE for factor in (0.5, 1, 2))


def tolerant_match(ta, tb, heights_a, heights_b):
    """The mean difference when two tracks pass every rule, otherwise None."""
    for t in (ta, tb):
        if t.get('file_type') == SAMPLER_CAPTURE or t.get('sampler_slots'):
            return None
    da, db = _number(ta.get('duration_seconds')), _number(tb.get('duration_seconds'))
    if da is None or db is None or min(da, db) < MIN_SECONDS or abs(da - db) > DURATION_TOLERANCE_SECONDS:
        return None
    if not _tempo_agrees(ta.get('native_bpm'), tb.get('native_bpm')):
        return None
    difference = mean_difference(heights_a, heights_b)
    return difference if difference is not None and difference <= MAX_MEAN_DIFFERENCE else None
