"""Keep library row IDs and catalog evidence distinct when searching."""
from pathlib import PureWindowsPath
import re


_AUDIO_EXTENSIONS = {'.aif', '.aiff', '.alac', '.flac', '.m4a', '.mp3', '.ogg', '.wav'}
_BEATPORT_FILENAME = re.compile(r'([1-9][0-9]{5,9})_(?=\S)[^_]+_.+')
# Every hint starts like this, so a reference without it anywhere needs no parsing.
_BEATPORT_NUMBER = re.compile(r'[1-9][0-9]{5,9}_')


def library_id_query(value):
    """Return the requested exact library row ID, or None for ordinary text."""
    prefix, separator, identity = str(value or '').strip().partition(':')
    return identity.strip() if separator and prefix.casefold() == 'library-id' else None


def beatport_id_query(value):
    """Recognize the optional provider-specific exact search form."""
    prefix, separator, identity = str(value or '').strip().partition(':')
    return identity.strip() if separator and prefix.casefold() == 'beatport' else None


def beatport_filename_hint(track):
    """Recognize a download filename pattern without asserting catalog identity."""
    value = track.get('filename') or track.get('current_path') or track.get('original_path')
    if not isinstance(value, str) or not value or not _BEATPORT_NUMBER.search(value):
        return None
    path = PureWindowsPath(value)
    if path.suffix.casefold() not in _AUDIO_EXTENSIONS:
        return None
    match = _BEATPORT_FILENAME.fullmatch(path.stem)
    return match[1] if match else None
