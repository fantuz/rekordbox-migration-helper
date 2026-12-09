"""Measured cloud work for the local progress dialog and plain-text job clients."""
import json
import math
import random
import time
import unicodedata


class CloudProgress(str):
    """Keep the two-argument progress callback, including its string message."""

    def __new__(cls, provider, phase, *, item='', unit=None, completed=0, total=None, pages=None):
        message = super().__new__(cls, f'{provider} · {phase}')
        # Only show the item name. Account paths, cursors and requests do not belong in job feedback.
        leaf = str(item or '').replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
        leaf = ''.join(char for char in leaf if char in '\u200c\u200d' or unicodedata.category(char) not in ('Cc', 'Cf', 'Cs'))[:180]
        message.detail = {'provider': provider, 'phase': phase, 'item': leaf}
        if unit is not None:
            message.detail.update(unit=unit, completed=completed, total=total)
        if pages is not None:
            message.detail['pages'] = pages
        return message


_METADATA_ATTEMPTS = 3
_MAX_RETRY_AFTER = 30.0
_RETRY_STEP = 0.5


def retry_metadata_read(call, expected_error, checkpoint, *, rate_limit_tags=()):
    """Retry one caller-supplied idempotent metadata read, never another operation.

    The caller makes the same request (including cursor) on each attempt, and its
    progress callback still checks cancellation and binding throughout the wait.
    If the provider requests more than our wait budget, stop rather than sending
    another request before the requested time. No reply content enters feedback.
    """
    for attempt in range(_METADATA_ATTEMPTS):
        try:
            return call()
        except expected_error as error:
            status, tag = error.status, error.tag
            transient = (status == 429 or 500 <= status <= 599 or
                         status == 0 and tag == 'network' or
                         status == 403 and tag in rate_limit_tags)
            if not transient or attempt + 1 >= _METADATA_ATTEMPTS:
                raise
            hint = error.retry_after
            if type(hint) in (float, int) and math.isfinite(hint) and hint >= 0:
                if hint > _MAX_RETRY_AFTER:
                    raise
                delay = float(hint)
            else:
                delay = 2 ** attempt + random.uniform(0, 0.25)
            checkpoint()
            while delay > 0:
                step = min(delay, _RETRY_STEP)
                time.sleep(step)
                delay -= step
                checkpoint()


def matching_tracks(tracks, provider, checkpoint, *, start=70, end=95, phase='Matching library paths'):
    total = len(tracks)
    for index, track in enumerate(tracks):
        if index % 100 == 0:
            item = track.get('current_path') or track.get('original_path') or track.get('title')
            checkpoint(start + (end - start) * index / total, CloudProgress(provider, phase, item=item,
                       unit='tracks', completed=index, total=total))
        yield track
    checkpoint(end, CloudProgress(provider, phase, unit='tracks', completed=total, total=total))


def evidence_records(rows, binding, source, provider, progress):
    """Report rows consumed by SQLite inside the existing atomic replacement."""
    total = len(rows)
    for done, row in enumerate(rows, 1):
        yield binding, source, row['track_id'], json.dumps(row)
        if done % 500 == 0 or done == total:
            progress(98, CloudProgress(provider, 'Saving file evidence', unit='tracks', completed=done, total=total))
